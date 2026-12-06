"""Natural-language /ask endpoint: answer questions about the archive.

Runs the agentic tool-use loop in ``library.ask`` (Claude orchestrating
semantic + structured retrieval) and records each ask's cost in ``ask_turns``.
Authentication is enforced at include level in app.py.
"""

import logging
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import delete, func, literal, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from library import telemetry
from library.ask import run_ask
from library.ask.context import load_archive_context, render_archive_context
from library.ask.engine import _NO_ANSWER, generate_thread_title
from library.auth.deps import HouseholdAccess, current_household_access, current_user
from library.auth.usage_limits import UsageAction, limit_per_user_and_household
from library.config import get_settings
from library.db import get_session
from library.llm.backends import resolve_backend
from library.llm.metering import (
    HouseholdBudgetExhausted,
    Meter,
    Surface,
    llm_user_id,
    metered_client,
)
from library.llm.subscription import SubscriptionBackendError
from library.models import AskThread, AskTurn, HouseholdRole, User
from library.tenancy import get_in_household, household_of

logger = logging.getLogger(__name__)

router: APIRouter = APIRouter(tags=["ask"])

# Cap attachments per question — bounds the request body and the multimodal
# token cost. The media types are the ones the Anthropic vision API accepts.
MAX_ASK_IMAGES = 5
# Per-image base64 ceiling: the Claude API's own limit, 10 MB base64-encoded
# (platform.claude.com/docs/en/build-with-claude/vision, "Request limits"), so a
# larger image is refused here rather than read, parsed and refused by the model.
MAX_ASK_IMAGE_BASE64 = 10_000_000
#: The largest ``POST /api/ask`` body read at all: five of the largest images
#: plus room for the question and the rest of the JSON. ``app.AskBodyCap``
#: answers ``413`` to a larger one before it is parsed, so no body of any size
#: reaches the JSON parser (on a stack, a 110 MB body cost the api ~200 MiB).
ASK_BODY_CAP_BYTES: int = MAX_ASK_IMAGES * MAX_ASK_IMAGE_BASE64 + 1024 * 1024
#: Routes whose ``422`` leaves out what was sent (``app``'s validation handler):
#: an image refused for its size would otherwise be sent back whole.
INPUT_HIDDEN_ON_422: frozenset[str] = frozenset({"ask"})
AskImageMediaType = Literal["image/png", "image/jpeg", "image/gif", "image/webp"]


class AskImage(BaseModel):
    """A base64 image attached to a question (no ``data:`` prefix)."""

    media_type: AskImageMediaType
    data: str = Field(
        min_length=1, max_length=MAX_ASK_IMAGE_BASE64, description="Base64-encoded image bytes."
    )


class AskRequest(BaseModel):
    """Body of POST /api/ask."""

    # Unknown fields are refused, not ignored. Ignoring them meant a client that
    # misspelt `replace_from_turn_id` got a normal answer appended to the thread
    # — a plausible 200 for a request that asked for something else.
    model_config = ConfigDict(extra="forbid")

    question: str = Field(min_length=1, max_length=1000, description="The question to answer.")
    thread_id: int | None = Field(default=None, description="Continue an existing conversation.")
    images: list[AskImage] = Field(
        default_factory=list,
        max_length=MAX_ASK_IMAGES,
        description="Optional image attachments for the multimodal model.",
    )
    replace_from_turn_id: int | None = Field(
        default=None,
        description=(
            "Retry or edit: answer `question` in place of this turn, dropping it and every "
            "later turn of the thread. The dropped turns are deleted only once the new answer "
            "succeeds. Requires `thread_id`."
        ),
    )

    @model_validator(mode="after")
    def _replacement_needs_a_thread(self) -> "AskRequest":
        if self.replace_from_turn_id is not None and self.thread_id is None:
            raise ValueError("replace_from_turn_id requires thread_id")
        return self


class Citation(BaseModel):
    """A document the answer relies on."""

    document_id: int
    title: str | None
    page_number: int | None = None


class AskResponse(BaseModel):
    """The answer, its citations, the tools used, and the answer cost."""

    answer: str
    citations: list[Citation]
    used_tools: list[str]
    cost_usd: float
    thread_id: int
    turn_id: int
    # `api` or `subscription`. On `subscription` the cost is what the turn would
    # have cost on the API, not money spent.
    backend: str


class ThreadSummary(BaseModel):
    id: int
    title: str
    created_at: datetime
    updated_at: datetime
    turn_count: int
    total_cost_usd: float


class TurnView(BaseModel):
    id: int
    query: str
    answer: str
    citations: list[Citation]
    used_tools: list[str]
    cost_usd: float
    created_at: datetime
    # Null for turns from before migration 0043 whose backend is not provable.
    backend: str | None = None


class ThreadDetail(BaseModel):
    id: int
    title: str
    turns: list[TurnView]


class ThreadRenameRequest(BaseModel):
    """Body of PATCH /api/ask/threads/{id} — a user-supplied conversation title."""

    title: str = Field(min_length=1, max_length=120, description="New conversation title.")


def _thread_title(question: str) -> str:
    return question.strip()[:120]


# A turn's position in its thread: turns are ordered by (created_at, id), and
# "this turn and every later one" is everything at or after that pair.
_TurnKey = tuple[datetime, int]


def _turn_order() -> Any:
    return tuple_(AskTurn.created_at, AskTurn.id)


def _position(key: _TurnKey) -> Any:
    return tuple_(literal(key[0]), literal(key[1]))


async def _history_messages(
    session: AsyncSession, thread_id: int, turns: int, before: _TurnKey | None = None
) -> list[dict[str, Any]]:
    """The last ``turns`` turns' message blocks, chronological, flattened.

    ``before`` limits history to turns earlier than that position, so a turn
    being replaced never appears in the context of its own replacement. Only
    turns of the household worked in: a thread's history is never replayed in
    another household."""
    if turns <= 0:
        return []
    query = select(AskTurn.messages).where(
        AskTurn.household_id == household_of(session), AskTurn.thread_id == thread_id
    )
    if before is not None:
        query = query.where(_turn_order() < _position(before))
    rows = (
        (
            await session.execute(
                query.order_by(AskTurn.created_at.desc(), AskTurn.id.desc()).limit(turns)
            )
        )
        .scalars()
        .all()
    )
    history: list[dict[str, Any]] = []
    for turn_messages in reversed(rows):
        history.extend(turn_messages)
    return history


@router.post(
    "/ask",
    response_model=AskResponse,
    summary="Ask a question about your documents",
    dependencies=[Depends(limit_per_user_and_household(UsageAction.AI))],
)
async def ask(
    request: AskRequest,
    user: Annotated[User, Depends(current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
    access: Annotated[HouseholdAccess, Depends(current_household_access)],
) -> AskResponse:
    """Answer a natural-language question from the document archive.

    Returns a prose answer grounded in retrieved documents plus the citations
    it used. Requires an Anthropic API key on the ``api`` backend (503
    otherwise); the ``subscription`` backend authenticates through the Claude
    CLI instead. Each model call is metered against the household's monthly
    AI cap, and its daily cap when it has one, on either backend
    (docs/llm-backends.md §9). A turn refused before
    its first model call answers ``429`` (``household_ai_budget_exhausted``)
    and saves nothing. A turn the cap stops part-way is saved: the engine ends
    it with an answer that says why (``budget_stopped``), and only the
    thread-title call is skipped.

    A viewer may ask, but their Ask is not given the tool that edits
    documents (docs/ask.md §1.8).
    """
    settings = get_settings()
    household_id = access.household_id
    # The subscription only where the operator allowed it (llm/backends.py);
    # everywhere else the API key, so no key means no Ask.
    ask_backend = await resolve_backend(session, "ask", settings, household_id=household_id)
    if ask_backend == "api" and settings.anthropic_api_key is None:
        raise HTTPException(
            status_code=503, detail="Ask is unavailable: no Anthropic API key configured."
        )

    # A thread belongs to its user in one household: the one worked in when it
    # was started. Another household's thread reads as one that does not exist,
    # even the user's own.
    if request.thread_id is None:
        thread = AskThread(
            household_id=household_id, user_id=user.id, title=_thread_title(request.question)
        )
        session.add(thread)
        await session.flush()
    else:
        # Bound through a separate name so the `is None` check narrows: assigning
        # the Optional straight back into `thread` widens the branch above.
        existing = await get_in_household(session, AskThread, request.thread_id)
        if existing is None or existing.user_id != user.id:
            raise HTTPException(status_code=404, detail="Conversation not found.")
        thread = existing

    # Held as a plain int for the rest of the request. The write tool can roll
    # the session back — an allocated document's `amount_total` edit is refused
    # at COMMIT (`ask/engine.py`, docs/charts.md §10.1) — and a rollback expires
    # every ORM object this request holds, `thread` included. Reading
    # `thread.id` after that is a sync attribute load outside the greenlet
    # context, which raises MissingGreenlet: it would turn a refusal the model
    # has already explained to the user back into the 500 the guard exists to
    # remove.
    thread_id = thread.id

    # `thread` above is flushed, not committed, on the new-thread branch. That is
    # safe only because a confirmed write requires a previewed id (`ask/engine.py`
    # `_previewed_ids_from_history`), and previewed ids come solely from replayed
    # thread history — a brand-new thread has none, so no rollback can happen on
    # the turn that creates it.
    replace_from: _TurnKey | None = None
    if request.replace_from_turn_id is not None:
        target = await get_in_household(session, AskTurn, request.replace_from_turn_id)
        if target is None or target.thread_id != thread_id:
            raise HTTPException(status_code=404, detail="Turn not found in this conversation.")
        # Plain values, for the same reason as `thread_id` above: a rollback
        # inside the answer would expire `target`.
        replace_from = (target.created_at, target.id)
    history = await _history_messages(
        session, thread_id, settings.ask_history_turns, before=replace_from
    )
    # Who is asking and what the archive calls things — see library.ask.context.
    archive_context = render_archive_context(await load_archive_context(session, user))

    images = [{"media_type": image.media_type, "data": image.data} for image in request.images]
    turn_cost = 0.0
    # The subscription backend authenticates through the Claude CLI and never
    # touches this client, but ``run_ask`` and ``generate_thread_title`` still
    # take one. The placeholder cannot reach the wire: the guard above proves a
    # real key exists whenever the backend is "api", and the subscription path
    # issues no request through it.
    api_key = (
        settings.anthropic_api_key.get_secret_value()
        if settings.anthropic_api_key is not None
        else "unused-by-subscription-backend"
    )
    # Instrumented HERE rather than inside `run_ask` because this is where the
    # two backends converge: whatever `ask_backend` is, the result has the same
    # shape by this line, so one call site covers both and they stay comparable.
    meter = Meter(
        Surface.ASK,
        household_id=household_id,
        user_id=user.id,
        llm_user=llm_user_id(user.id, is_demo=user.is_demo),
    )
    async with metered_client(settings, meter, api_key=api_key) as client:
        with telemetry.timed() as clock:
            try:
                result = await run_ask(
                    session,
                    question=request.question,
                    settings=settings,
                    client=client,
                    history_messages=history,
                    images=images,
                    backend=ask_backend,
                    archive_context=archive_context,
                    user_id=user.id,
                    can_edit=access.role.at_least(HouseholdRole.MEMBER),
                )
            except SubscriptionBackendError as exc:
                # 503, not 500: this is a configuration/credential problem an
                # operator can fix, not a bug. Without this the caller gets a bare
                # "Internal Server Error" and the actual reason — which names the
                # command to run — stays buried in the container log.
                telemetry.record_error(backend=ask_backend, kind="subscription_auth")
                logger.warning("Ask failed on the subscription backend: %s", exc)
                raise HTTPException(status_code=503, detail=f"Ask is unavailable: {exc}") from exc
            except HouseholdBudgetExhausted:
                # Not a fault: the household's month (or day) is used up, and the app
                # answers 429 (app.py). Only a turn refused before its first
                # model call gets here, so nothing was spent and no ask_turns
                # row is saved. A turn stopped part-way never raises: the
                # engine catches it, sets `budget_stopped` and returns the
                # turn, which is saved below like any other.
                raise
            except Exception:
                # Anything else is a real fault. Recorded before re-raising so a
                # spike in 500s is visible as a metric and not only in the logs.
                telemetry.record_error(backend=ask_backend, kind="upstream")
                raise

        telemetry.record_tokens(
            backend=ask_backend,
            model=result.model,
            fresh=result.fresh_input_tokens,
            cache_read=result.cache_read_tokens,
            cache_write=result.cache_write_tokens,
            output=result.output_tokens,
        )
        telemetry.record_turn(
            backend=ask_backend,
            model=result.model,
            duration_s=clock["elapsed"],
            tool_calls=len(result.used_tools),
            citations=len(result.citations),
            # The engine substitutes a fixed apology when the tool loop runs out
            # of turns without an answer. Distinguishing that from a real answer
            # is the whole point of raising the ceiling from 4 to 8 — without it
            # the metric cannot show whether the new headroom is enough.
            outcome=(
                "budget_stopped"
                if result.budget_stopped
                else "no_answer"
                if result.answer == _NO_ANSWER
                else "ok"
            ),
        )
        telemetry.record_call_size(
            backend=ask_backend,
            model=result.model,
            input_tokens=result.input_tokens,
            model_calls=result.model_calls,
        )
        turn_cost = result.cost_usd
        # A brand-new thread was seeded with the truncated question as a
        # placeholder title. Upgrade it to a concise generated title from the
        # first exchange. This must never fail or block the answer, which is
        # already rendered: on any error we keep the placeholder and move on.
        # Not after a turn the cap stopped: the title call would be refused too.
        if request.thread_id is None and not result.budget_stopped:
            try:
                title = await generate_thread_title(
                    client,
                    model=settings.ask_title_model,
                    question=request.question,
                    answer=result.answer,
                    settings=settings,
                    backend=ask_backend,
                )
                if title.title:
                    thread.title = title.title
                turn_cost += title.cost_usd
            except HouseholdBudgetExhausted as exc:
                # The answer used up the month (or the day): no title call was made.
                logger.warning(
                    "Ask thread title skipped, keeping placeholder title: %s", exc.notice()
                )
            except Exception:
                logger.warning(
                    "Ask thread title generation failed; keeping placeholder title",
                    exc_info=True,
                )

    # After the title call, so the recorded cost matches `ask_turns.cost_usd`
    # exactly. Two numbers that are supposed to be the same thing but are
    # computed at different points is how they drift.
    telemetry.record_cost(backend=ask_backend, model=result.model, usd=turn_cost)

    # Retry/edit: drop the replaced turn and everything after it now, and only
    # now — after the answer exists — so a failed retry costs nothing. The
    # delete and the new turn commit together.
    if replace_from is not None:
        await session.execute(
            delete(AskTurn).where(
                AskTurn.household_id == household_id,
                AskTurn.thread_id == thread_id,
                _turn_order() >= _position(replace_from),
            )
        )
    new_turn = AskTurn(
        household_id=household_id,
        thread_id=thread_id,
        query=request.question,
        answer=result.answer,
        model=result.model,
        input_tokens=result.input_tokens,
        output_tokens=result.output_tokens,
        cost_usd=turn_cost,
        used_tools={"tools": result.used_tools},
        citations=[
            {"document_id": c.document_id, "title": c.title, "page_number": c.page_number}
            for c in result.citations
        ],
        messages=result.turn_messages,
        backend=result.backend,
        fresh_input_tokens=result.fresh_input_tokens,
        cache_read_tokens=result.cache_read_tokens,
        cache_write_tokens=result.cache_write_tokens,
        model_calls=result.model_calls,
    )
    session.add(new_turn)
    thread.updated_at = func.now()
    # Flushed and read before the commit: the commit expires attributes, and a
    # post-commit read of `id` would be a lazy load outside the greenlet.
    await session.flush()
    turn_id = new_turn.id
    await session.commit()

    return AskResponse(
        answer=result.answer,
        citations=[
            Citation(document_id=c.document_id, title=c.title, page_number=c.page_number)
            for c in result.citations
        ],
        used_tools=result.used_tools,
        cost_usd=turn_cost,
        thread_id=thread_id,
        turn_id=turn_id,
        backend=result.backend,
    )


@router.get("/ask/threads", response_model=list[ThreadSummary], summary="List Ask conversations")
async def list_threads(
    user: Annotated[User, Depends(current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> list[ThreadSummary]:
    rows = (
        await session.execute(
            select(
                AskThread.id,
                AskThread.title,
                AskThread.created_at,
                AskThread.updated_at,
                func.count(AskTurn.id),
                func.coalesce(func.sum(AskTurn.cost_usd), 0.0),
            )
            .outerjoin(
                AskTurn,
                (AskTurn.thread_id == AskThread.id)
                & (AskTurn.household_id == AskThread.household_id),
            )
            .where(AskThread.household_id == household_of(session), AskThread.user_id == user.id)
            .group_by(AskThread.id)
            .order_by(AskThread.updated_at.desc())
        )
    ).all()
    return [
        ThreadSummary(
            id=tid,
            title=title,
            created_at=created,
            updated_at=updated,
            turn_count=count,
            total_cost_usd=float(cost),
        )
        for tid, title, created, updated, count, cost in rows
    ]


async def _owned_thread(session: AsyncSession, thread_id: int, user: User) -> AskThread:
    """The user's thread in the household worked in; 404 for any other, alike."""
    thread: AskThread | None = await get_in_household(session, AskThread, thread_id)
    if thread is None or thread.user_id != user.id:
        raise HTTPException(status_code=404, detail="Conversation not found.")
    return thread


@router.get("/ask/threads/{thread_id}", response_model=ThreadDetail, summary="Get one conversation")
async def get_thread(
    thread_id: int,
    user: Annotated[User, Depends(current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> ThreadDetail:
    thread: AskThread = await _owned_thread(session, thread_id, user)
    turns = (
        (
            await session.execute(
                select(AskTurn)
                .where(AskTurn.household_id == thread.household_id, AskTurn.thread_id == thread_id)
                .order_by(AskTurn.created_at, AskTurn.id)
            )
        )
        .scalars()
        .all()
    )
    return ThreadDetail(
        id=thread.id,
        title=thread.title,
        turns=[
            TurnView(
                id=t.id,
                query=t.query,
                answer=t.answer,
                citations=[Citation(**c) for c in t.citations],
                used_tools=list(t.used_tools.get("tools", [])),
                cost_usd=t.cost_usd,
                created_at=t.created_at,
                backend=t.backend,
            )
            for t in turns
        ],
    )


@router.patch(
    "/ask/threads/{thread_id}", response_model=ThreadSummary, summary="Rename a conversation"
)
async def rename_thread(
    thread_id: int,
    request: ThreadRenameRequest,
    user: Annotated[User, Depends(current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> ThreadSummary:
    """Set a user-chosen title on an owned conversation, overriding the
    auto-generated one. Rejects a blank (whitespace-only) title."""
    title = request.title.strip()
    if not title:
        raise HTTPException(status_code=422, detail="Title cannot be blank.")
    thread: AskThread = await _owned_thread(session, thread_id, user)
    thread.title = title
    await session.commit()

    # Build the summary from a fresh query rather than the just-committed ORM
    # object. The aggregates (turn_count / total_cost_usd) need a query anyway,
    # and it sidesteps the onupdate trap: the sessionmaker keeps attributes on
    # commit (expire_on_commit=False), but `updated_at` (server-side
    # onupdate=func.now()) is still expired to fetch its new value, so reading it
    # off the ORM object would fault with a lazy reload in a sync context
    # (MissingGreenlet).
    tid, new_title, created, updated, count, cost = (
        await session.execute(
            select(
                AskThread.id,
                AskThread.title,
                AskThread.created_at,
                AskThread.updated_at,
                func.count(AskTurn.id),
                func.coalesce(func.sum(AskTurn.cost_usd), 0.0),
            )
            .outerjoin(
                AskTurn,
                (AskTurn.thread_id == AskThread.id)
                & (AskTurn.household_id == AskThread.household_id),
            )
            .where(AskThread.household_id == household_of(session), AskThread.id == thread_id)
            .group_by(AskThread.id)
        )
    ).one()
    return ThreadSummary(
        id=tid,
        title=new_title,
        created_at=created,
        updated_at=updated,
        turn_count=count,
        total_cost_usd=float(cost),
    )


@router.delete("/ask/threads/{thread_id}", status_code=204, summary="Delete a conversation")
async def delete_thread(
    thread_id: int,
    user: Annotated[User, Depends(current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> None:
    thread: AskThread = await _owned_thread(session, thread_id, user)
    await session.delete(thread)
    await session.commit()
