"""`library` — administration CLI (typer): accounts and imports.

There is deliberately no signup endpoint: users of this family-scale
archive are created from the host. Each command opens a fresh async
engine (NullPool) and disposes it, so repeated invocations never share a
loop-bound connection. The process-wide engines in ``library.db`` are never
used here: each command runs in an ``asyncio.run`` loop of its own.

Every command is one of two kinds (docs/architecture.md §1.5.2):

* **Operator commands** span every household: accounts, the whole-corpus
  backfills and sweeps, ``eval-extractions``. They run through
  :func:`_run_system`, on the system role with no household. A row one of
  them writes names its household, and a backfill queues each document's
  job with the document's household.
* **Household commands** act on one household's data: ``import paperless``,
  ``label-archive``, ``recipients``, ``eval-disclosure``, ``eval-recall``.
  They take ``--household`` and run through :func:`_run_household` or
  :func:`_run_rolled_back`, on the app role in that household.
"""

import asyncio
import hashlib
import json
import sys
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, NoReturn
from urllib.parse import urlsplit, urlunsplit

import typer
from sqlalchemy import BigInteger, Select, cast, exists, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from library import secret_box
from library.ask.disclosure_eval import DisclosureVerdict, score
from library.ask.disclosure_scenarios import SCENARIOS, Scenario
from library.ask.engine import _tool_result_payloads, run_ask
from library.ask.recall_eval import RecallVerdict, score_recall
from library.ask.recall_scenarios import CASES, CORPUS
from library.auth.password_policy import password_problem
from library.auth.passwords import hash_password
from library.auth.service import revoke_all_credentials
from library.config import Settings, get_settings
from library.db import DbRole, connected_role, system_role_problem
from library.demo.reset import DemoResetOutcome, reset_demo
from library.demo.seed import SeedReport
from library.demo.setup import (
    DemoSessions,
    DemoSetupRefusedError,
    RemoveReport,
    remove_demo,
    seed_demo,
    setup_demo,
)
from library.embedding.client import embed_query
from library.extraction.eval import (
    combine,
    flywheel_accuracy,
    judge_agreement,
    modal_version,
    version_distribution,
)
from library.extraction.extractor import PROMPT_VERSION
from library.extraction.judge import JudgeResult, judge
from library.extraction.validation import derive_review_status, findings_to_payload, validate
from library.households import email_in, pdf_passwords
from library.households.erase import ErasureRefused, ResetReport, reset_household
from library.households.service import AlreadyMemberError, add_member, create_household
from library.importer.client import PaperlessClient
from library.importer.runner import ImportReport, format_report, run_import
from library.ingest import OwnerNotMemberError, resolve_owner_id
from library.jobs import (
    classify_document_matters,
    defer_erasure,
    defer_for_document,
    embed_document,
    extract_document,
    job_app,
    markdown_document,
    process_document,
    run_embed,
)
from library.llm.metering import (
    HouseholdBudgetExhausted,
    Meter,
    MeteredClient,
    Surface,
    metered_client,
)
from library.models import (
    Document,
    DocumentChunk,
    DocumentPage,
    DocumentSource,
    DocumentStatus,
    EvalRun,
    Household,
    HouseholdMembership,
    HouseholdRole,
    IngestionEvent,
    Kind,
    Sender,
    User,
)
from library.pdf_unlock import PdfLockedError, unlock_pdf
from library.search import DocumentFilters, semantic_search
from library.secret_box import SecretKeyMissing
from library.storage import (
    CrossDeviceError,
    adopt_legacy,
    count_legacy,
    path_for,
    remove,
    store,
)
from library.tenancy import HouseholdErasingError, household_context

app: typer.Typer = typer.Typer(
    no_args_is_help=True, help="Library administration (accounts, imports)."
)
user_app: typer.Typer = typer.Typer(no_args_is_help=True, help="Manage user accounts.")
app.add_typer(user_app, name="user")
import_app: typer.Typer = typer.Typer(
    no_args_is_help=True, help="Import documents from external systems."
)
app.add_typer(import_app, name="import")
storage_app: typer.Typer = typer.Typer(
    no_args_is_help=True, help="Manage the file store under LIBRARY_DATA_DIR."
)
app.add_typer(storage_app, name="storage")
household_app: typer.Typer = typer.Typer(
    no_args_is_help=True, help="Manage households and their members."
)
app.add_typer(household_app, name="household")
demo_app: typer.Typer = typer.Typer(
    no_args_is_help=True, help="Set up, seed, reset and remove the public demo (docs/admin.md)."
)
app.add_typer(demo_app, name="demo")


#: The household a household command works in when ``--household`` is not
#: given. ``user add`` has no default: it is told which household.
DEFAULT_HOUSEHOLD_ID: int = 1

#: ``--household``'s help, the same on every household command.
HOUSEHOLD_HELP: str = "The household to work in, by id. Default 1, the instance's first household."

#: The roles ``--role`` takes, lowest first.
ROLE_CHOICES: str = "viewer, member, admin or owner"


def _engine(url: str) -> AsyncEngine:
    """An engine for one command: no pool, so nothing outlives the command's loop."""
    return create_async_engine(url, poolclass=NullPool)


def _run_system[T](operation: Callable[[AsyncSession], Awaitable[T]]) -> T:
    """Run an operator command's operation on a system session, then dispose the engine.

    The session is on the system role (``system_database_url``) and marked
    ``session.info["system"]``, so it carries no household, and no household is
    set in the context either: a row the operation writes must name its
    ``household_id``.
    """

    async def _execute() -> T:
        settings = get_settings()
        engine = _engine(settings.system_database_url)
        try:
            await _refuse_a_filtered_system_role(
                await connected_role(engine),
                one_url=settings.system_database_url == settings.database_url,
                skip=settings.unsafe_skip_db_role_check,
            )
            with household_context(None):
                async with AsyncSession(
                    engine, expire_on_commit=False, info={"system": True}
                ) as session:
                    return await operation(session)
        finally:
            await engine.dispose()

    return asyncio.run(_execute())


async def _refuse_a_filtered_system_role(role: DbRole, *, one_url: bool, skip: bool) -> None:
    """Stop an operator command whose system URL row-level security would filter.

    The same check the worker runs at startup (``db.system_role_problem``,
    docs/deployment.md §1.1.3): on a role without ``BYPASSRLS`` the command
    would see no household's rows and silently do nothing. With no system URL
    of its own (``one_url``), as in the api container, the refusal says to run
    the command in the worker container, which has one.
    ``LIBRARY_UNSAFE_SKIP_DB_ROLE_CHECK`` turns the refusal into a warning, as
    it does there.
    """
    problem = system_role_problem(role, one_url=one_url)
    if problem is None:
        return
    if skip:
        typer.echo(
            f"warning: LIBRARY_UNSAFE_SKIP_DB_ROLE_CHECK is set, so this runs anyway, though "
            f"{problem}",
            err=True,
        )
        return
    where = (
        "This command works across households, so it needs the system role, which only "
        "the worker container is given (the api never uses it, docs/adr/0002). Run it "
        "there: `docker compose exec worker library ...`. "
        if one_url
        else ""
    )
    typer.echo(f"error: Library cannot run this command: {where}{problem}", err=True)
    raise typer.Exit(code=1)


def _parse_role(value: str) -> HouseholdRole:
    """``--role``'s value as a role; stops the command, saying the choices, when it is none."""
    try:
        return HouseholdRole(value.strip().lower())
    except ValueError:
        typer.echo(f"error: --role must be {ROLE_CHOICES}, not {value!r}")
        raise typer.Exit(code=1) from None


async def _require_household(session: AsyncSession, household_id: int) -> None:
    """Stop the command, saying why, when ``household_id`` names no household."""
    if await session.get(Household, household_id) is None:
        typer.echo(
            f"error: there is no household {household_id}, so there is nothing to work in. "
            "Pass --household with the id of an existing household."
        )
        raise typer.Exit(code=1)


def _run_household[T](household_id: int, operation: Callable[[AsyncSession], Awaitable[T]]) -> T:
    """Run a household command's operation in ``household_id``, then dispose the engine.

    The session is on the app role (``database_url``) and bound to the
    household, which is also the context's, so every transaction hands it to
    Postgres and every row written takes it. A household that does not exist
    stops the command before the operation runs.
    """

    async def _execute() -> T:
        engine = _engine(get_settings().database_url)
        try:
            with household_context(household_id):
                async with AsyncSession(
                    engine, expire_on_commit=False, info={"household_id": household_id}
                ) as session:
                    await _require_household(session, household_id)
                    return await operation(session)
        finally:
            await engine.dispose()

    return asyncio.run(_execute())


def _echo_cap(refusal: HouseholdBudgetExhausted) -> None:
    """Print a household's monthly AI cap refusal: the cap, the spend and the reset date."""
    typer.echo(refusal.notice())


def _read_password(*, password_stdin: bool, confirm: bool = True) -> str:
    if password_stdin:
        password = sys.stdin.readline().rstrip("\n")
    else:
        password = typer.prompt("Password", hide_input=True, confirmation_prompt=confirm)
    if not password:
        typer.echo("error: empty password")
        raise typer.Exit(code=1)
    return password


def _warn_about_password(password: str) -> None:
    """Print the password policy's objection, if any, without refusing.

    The admin API refuses such a password; the CLI is run by the operator on
    the host, who has the last word (docs/admin.md §1.1.1).
    """
    problem = asyncio.run(password_problem(password))
    if problem is not None:
        typer.echo(
            f"warning: {problem} Saved anyway: the CLI lets the operator override the policy.",
            err=True,
        )


async def _get_user(session: AsyncSession, username: str) -> User:
    user = (
        await session.execute(select(User).where(User.username == username))
    ).scalar_one_or_none()
    if user is None:
        typer.echo(f"error: no such user: {username}")
        raise typer.Exit(code=1)
    return user


@user_app.command("add")
def user_add(
    username: str,
    display_name: str = typer.Option("", "--display-name", help="Human-readable name."),
    admin: bool = typer.Option(False, "--admin", help="Make the user the operator."),
    new_household: str | None = typer.Option(
        None, "--new-household", help="Create a household of this name; the user owns it."
    ),
    household_of: str | None = typer.Option(
        None, "--household-of", help="Join the one household this existing user belongs to."
    ),
    household: int | None = typer.Option(
        None,
        "--household",
        min=1,
        help="Join this existing household, by id.",
    ),
    role: str | None = typer.Option(
        None,
        "--role",
        help=f"The role in an existing household: {ROLE_CHOICES}. "
        "Default owner with --admin, else member.",
    ),
    password_stdin: bool = typer.Option(
        False, "--password-stdin", help="Read the password from stdin instead of prompting."
    ),
) -> None:
    """Create a user in one household (prompts for a password unless --password-stdin).

    The household is exactly one of, and one is required: a new one
    (--new-household NAME, which the user owns), the household of an existing
    user (--household-of USER), or an existing one by id (--household ID). On a
    new install, the instance's first household is --household 1.
    """
    chosen = [
        flag
        for flag, value in (
            ("--new-household", new_household),
            ("--household-of", household_of),
            ("--household", household),
        )
        if value is not None
    ]
    if len(chosen) > 1:
        typer.echo(f"error: give one of {', '.join(chosen)}, not several")
        raise typer.Exit(code=1)
    if not chosen:
        typer.echo(
            "error: say which household the user joins: --new-household NAME, "
            "--household-of USER or --household ID (the first household is 1)"
        )
        raise typer.Exit(code=1)
    if new_household is not None and not new_household.strip():
        typer.echo("error: --new-household needs a name")
        raise typer.Exit(code=1)
    parsed_role = None if role is None else _parse_role(role)
    if new_household is not None and parsed_role not in (None, HouseholdRole.OWNER):
        typer.echo("error: whoever founds a new household owns it; leave --role out")
        raise typer.Exit(code=1)

    async def operation(session: AsyncSession) -> str:
        existing = (
            await session.execute(select(User).where(User.username == username))
        ).scalar_one_or_none()
        if existing is not None:
            typer.echo(f"error: user already exists: {username}")
            raise typer.Exit(code=1)
        target = household
        if household_of is not None:
            target = await _only_household_of(session, household_of)
        elif household is not None:
            await _require_household(session, household)
        user = User(
            username=username,
            password_hash=hash_password(password),
            display_name=display_name,
            is_admin=admin,
        )
        session.add(user)
        await session.flush()
        # The membership and the user's recipient there, named by display name
        # (else username), so documents addressed to them resolve to it. A
        # system session: every row names its household.
        if new_household is not None:
            created = await create_household(session, user.id, new_household.strip())
            joined = f"the new household {created.id} ({created.name}) as its owner"
        else:
            assert target is not None
            member_role = parsed_role or (HouseholdRole.OWNER if admin else HouseholdRole.MEMBER)
            await add_member(session, target, user, member_role)
            joined = f"household {target} as {member_role}"
        await session.commit()
        return joined

    password = _read_password(password_stdin=password_stdin)
    joined = _run_system(operation)
    _warn_about_password(password)
    kind = "operator" if admin else "user"
    typer.echo(f"created {kind} {username} in {joined}")


async def _only_household_of(session: AsyncSession, username: str) -> int:
    """The one household ``username`` belongs to; stops the command unless there is exactly one."""
    user = await _get_user(session, username)
    households = list(
        (
            await session.execute(
                select(HouseholdMembership.household_id)
                .where(HouseholdMembership.user_id == user.id)
                .order_by(HouseholdMembership.household_id)
            )
        ).scalars()
    )
    if len(households) != 1:
        where = (
            "no household"
            if not households
            else f"several households ({', '.join(str(h) for h in households)})"
        )
        typer.echo(
            f"error: {username} belongs to {where}, so --household-of cannot tell which to "
            "join. Pass --household with the id instead."
        )
        raise typer.Exit(code=1)
    return households[0]


@user_app.command("set-admin")
def user_set_admin(
    username: str,
    revoke: bool = typer.Option(
        False, "--revoke", help="Remove admin privileges instead of granting them."
    ),
) -> None:
    """Grant (or, with --revoke, remove) admin privileges for a user."""

    async def operation(session: AsyncSession) -> None:
        user = await _get_user(session, username)
        user.is_admin = not revoke
        await session.commit()

    _run_system(operation)
    verb = "revoked admin from" if revoke else "granted admin to"
    typer.echo(f"{verb} {username}")


@user_app.command("passwd")
def user_passwd(
    username: str,
    password_stdin: bool = typer.Option(
        False, "--password-stdin", help="Read the password from stdin instead of prompting."
    ),
) -> None:
    """Set a new password for a user, and sign them out everywhere."""

    async def operation(session: AsyncSession) -> None:
        user = await _get_user(session, username)
        user.password_hash = hash_password(password)
        await revoke_all_credentials(session, user.id)

    password = _read_password(password_stdin=password_stdin)
    _run_system(operation)
    _warn_about_password(password)
    typer.echo(f"password updated for {username} (sessions, tokens and connected apps revoked)")


@user_app.command("disable")
def user_disable(username: str) -> None:
    """Deactivate a user and revoke all their sessions, API tokens and connected apps."""

    async def operation(session: AsyncSession) -> None:
        user = await _get_user(session, username)
        user.is_active = False
        await session.commit()
        await revoke_all_credentials(session, user.id)

    _run_system(operation)
    typer.echo(f"disabled user {username} (sessions, tokens and connected apps revoked)")


@user_app.command("list")
def user_list() -> None:
    """List all users."""

    async def operation(session: AsyncSession) -> list[User]:
        return list((await session.execute(select(User).order_by(User.id))).scalars().all())

    for user in _run_system(operation):
        state = "active" if user.is_active else "disabled"
        role = "admin" if user.is_admin else "user"
        display = f" ({user.display_name})" if user.display_name else ""
        typer.echo(
            f"{user.id}\t{user.username}{display}\t{role}\t{state}"
            f"\tcreated {user.created_at:%Y-%m-%d}"
        )


@household_app.command("add-member")
def household_add_member(
    username: str,
    household: int | None = typer.Option(
        None, "--household", min=1, help="The household to add them to, by id."
    ),
    household_of: str | None = typer.Option(
        None, "--household-of", help="The one household this existing user belongs to."
    ),
    role: str = typer.Option("member", "--role", help=f"Their role: {ROLE_CHOICES}."),
) -> None:
    """Add an existing user to a household (exactly one of --household, --household-of)."""
    if (household is None) == (household_of is None):
        typer.echo("error: give exactly one of --household and --household-of")
        raise typer.Exit(code=1)
    parsed_role = _parse_role(role)

    async def operation(session: AsyncSession) -> int:
        user = await _get_user(session, username)
        if household_of is not None:
            target = await _only_household_of(session, household_of)
        else:
            assert household is not None
            target = household
            await _require_household(session, target)
        try:
            await add_member(session, target, user, parsed_role)
        except AlreadyMemberError:
            typer.echo(f"error: {username} is already a member of household {target}")
            raise typer.Exit(code=1) from None
        except HouseholdErasingError:
            typer.echo(f"error: household {target} is being erased, so no one can join it")
            raise typer.Exit(code=1) from None
        await session.commit()
        return target

    target = _run_system(operation)
    typer.echo(f"added {username} to household {target} as {parsed_role}")


@household_app.command("list")
def household_list() -> None:
    """List every household: id, name, members and owners."""

    async def operation(session: AsyncSession) -> list[tuple[int, str, int, list[str]]]:
        households = (await session.execute(select(Household).order_by(Household.id))).scalars()
        rows: list[tuple[int, str, int, list[str]]] = []
        for found in households.all():
            members = (
                await session.execute(
                    select(User.username, HouseholdMembership.role)
                    .join(HouseholdMembership, HouseholdMembership.user_id == User.id)
                    .where(HouseholdMembership.household_id == found.id)
                    .order_by(User.username)
                )
            ).all()
            owners = [name for name, member_role in members if member_role == HouseholdRole.OWNER]
            rows.append((found.id, found.name, len(members), owners))
        return rows

    for household_id, name, members, owners in _run_system(operation):
        typer.echo(
            f"{household_id}\t{name}\t{members} member{'' if members == 1 else 's'}"
            f"\towners: {', '.join(owners) or '-'}"
        )


@household_app.command("reset")
def household_reset(
    household: int = typer.Option(..., "--household", min=1, help="The household to reset, by id."),
    confirm: str = typer.Option(
        ..., "--confirm", help="The household's exact name, to confirm which one."
    ),
) -> None:
    """Delete a household's content and seed it again; keep it and its members.

    Its documents, notes, stored files, vocabulary, charts, held mail, Ask
    conversations, saved views and exports go; the household, its members,
    their credentials, its invites and its settings stay. Then it gets the
    default kinds, the facet vocabulary and each member's recipient again
    (docs/admin.md §1.1.5). Refused while a job of the household runs.
    """

    async def operation(session: AsyncSession) -> ResetReport:
        await _require_household(session, household)
        try:
            return await reset_household(session, household, confirm=confirm)
        except ErasureRefused as error:
            await session.rollback()
            typer.echo(f"error: {error}")
            raise typer.Exit(code=1) from None

    report = _run_system(operation)
    typer.echo(
        f"reset household {household}: deleted {sum(report.rows.values())} rows, "
        f"{report.documents} documents' files; seeded it again for {report.members} "
        f"member{'' if report.members == 1 else 's'}"
    )


@household_app.command("subscription")
def household_subscription(
    household: int = typer.Option(..., "--household", min=1, help="The household, by id."),
    allow: bool = typer.Option(
        ..., "--allow/--deny", help="Let it run Ask on the subscription, or not."
    ),
) -> None:
    """Let one household run Ask on the operator's Claude subscription, or stop it.

    The subscription is the operator's own login, which Anthropic's terms do
    not let serve other people, so allow it only for the operator's own
    household. Every other household runs Ask on the API key
    (docs/llm-backends.md §2.1).
    """

    async def operation(session: AsyncSession) -> None:
        await _require_household(session, household)
        await session.execute(
            update(Household).where(Household.id == household).values(allow_subscription=allow)
        )
        await session.commit()

    _run_system(operation)
    typer.echo(f"household {household} {'may' if allow else 'may not'} run Ask on the subscription")


@household_app.command("import-pdf-passwords")
def household_import_pdf_passwords(
    household: int = typer.Option(..., "--household", min=1, help="The household, by id."),
) -> None:
    """Add LIBRARY_PDF_UNLOCK_PASSWORDS to one household's own PDF passwords.

    The env list was the whole instance's; it now counts only for household 1,
    and only until the next release. Run this once for household 1 (the
    household it was for), then unset the variable. Run again, it adds nothing.
    Needs LIBRARY_SECRET_KEY. The passwords are never printed.
    """
    settings = get_settings()

    async def operation(session: AsyncSession) -> tuple[int, int]:
        await _require_household(session, household)
        added, total = await pdf_passwords.import_env_passwords(session, household, settings)
        await session.commit()
        return added, total

    try:
        added, total = _run_system(operation)
    except (SecretKeyMissing, pdf_passwords.StoredPasswordUnreadable) as exc:
        typer.echo(f"error: {exc}")
        raise typer.Exit(code=1) from None
    offered = len(settings.pdf_unlock_passwords)
    typer.echo(f"added {added} of {offered} password(s) to household {household}; it has {total}")


@household_app.command("email-token")
def household_email_token(
    household: int = typer.Option(..., "--household", min=1, help="The household, by id."),
    rotate: bool = typer.Option(
        False, "--rotate", help="Give it a new address; the old one works 7 days more."
    ),
    adopt: str | None = typer.Option(
        None,
        "--adopt",
        help="Make this +tag its address: the one the dropbox's address had before households.",
    ),
) -> None:
    """Print a household's mail-in address, making one if it has none.

    The address is LIBRARY_EMAIL_ADDRESS with the household's token as its
    +tag. --rotate makes a new one; --adopt keeps an address already in use, so
    mail forwarded to it before households still arrives (the operator's
    household, once). Either way the old address keeps working for 7 days.
    Needs LIBRARY_EMAIL_ADDRESS and LIBRARY_SECRET_KEY.
    """
    settings = get_settings()
    if settings.email_address is None:
        typer.echo("error: LIBRARY_EMAIL_ADDRESS is not set, so there is no address to make")
        raise typer.Exit(code=1)

    async def operation(session: AsyncSession) -> tuple[str | None, datetime | None]:
        await _require_household(session, household)
        if rotate or adopt is not None:
            await email_in.rotate_token(session, household, settings, adopt=adopt)
        else:
            await email_in.ensure_token(session, household, settings)
        await session.commit()
        return (
            await email_in.address_of(session, household, settings),
            await email_in.previous_address_until(session, household),
        )

    try:
        address, previous_until = _run_system(operation)
    except (SecretKeyMissing, email_in.TagInUse, ValueError) as exc:
        typer.echo(f"error: {exc}")
        raise typer.Exit(code=1) from None
    typer.echo(f"household {household}: {address}")
    if previous_until is not None:
        typer.echo(f"its previous address works until {previous_until.isoformat()}")


@household_app.command("import-email-senders")
def household_import_email_senders(
    household: int = typer.Option(..., "--household", min=1, help="The household, by id."),
) -> None:
    """Add LIBRARY_EMAIL_ALLOWED_SENDERS to one household's allowed senders.

    The env list was the whole instance's; it now counts only for the
    operator's household (LIBRARY_EMAIL_HOUSEHOLD_ID), and only until the next
    release. Run this once for that household, then unset the variable. Run
    again, it adds nothing.
    """
    settings = get_settings()

    async def operation(session: AsyncSession) -> tuple[int, int]:
        await _require_household(session, household)
        added, total = await email_in.import_env_senders(session, household, settings)
        await session.commit()
        return added, total

    try:
        added, total = _run_system(operation)
    except email_in.TooManySenders as exc:
        typer.echo(f"error: {exc}")
        raise typer.Exit(code=1) from None
    offered = len(settings.email_allowed_senders)
    typer.echo(f"added {added} of {offered} sender(s) to household {household}; it has {total}")


# --------------------------------------------------------------- the demo


def _run_demo[T](operation: Callable[[DemoSessions], Awaitable[T]]) -> T:
    """Run a demo command's operation with both kinds of session, the job queue open.

    The demo's work spans the two kinds of command: the owner, the household
    and the accounts are on the system role (refused, as for any operator
    command, on a role row-level security would filter), and the seed is on
    the app role in the demo household. Both engines are the command's own,
    disposed after it.
    """

    async def _execute() -> T:
        settings = get_settings()
        system_engine = _engine(settings.system_database_url)
        app_engine = _engine(settings.database_url)
        try:
            await _refuse_a_filtered_system_role(
                await connected_role(system_engine),
                one_url=settings.system_database_url == settings.database_url,
                skip=settings.unsafe_skip_db_role_check,
            )

            @asynccontextmanager
            async def system() -> AsyncIterator[AsyncSession]:
                with household_context(None):
                    async with AsyncSession(
                        system_engine, expire_on_commit=False, info={"system": True}
                    ) as session:
                        yield session

            @asynccontextmanager
            async def in_household(household_id: int) -> AsyncIterator[AsyncSession]:
                with household_context(household_id):
                    async with AsyncSession(
                        app_engine, expire_on_commit=False, info={"household_id": household_id}
                    ) as session:
                        yield session

            async with job_app.open_async():
                return await operation(DemoSessions(system=system, household=in_household))
        finally:
            await system_engine.dispose()
            await app_engine.dispose()

    return asyncio.run(_execute())


def _seeded(report: SeedReport) -> str:
    return (
        f"household {report.household_id}, {report.documents} documents, {report.notes} notes, "
        f"{report.charts} charts. Thumbnails and embeddings are queued."
    )


def _demo_refusal(error: Exception) -> NoReturn:
    typer.echo(f"error: {error}")
    raise typer.Exit(code=1)


@demo_app.command("setup")
def demo_setup() -> None:
    """Make the demo household "Demo library" and seed it with the made-up archive.

    Its owner is an account named "Demo owner" that cannot sign in; you are
    not made a member. Ask there is capped at $2.00 a day. Refused when a
    demo household exists. Visitors reach it only once LIBRARY_DEMO_ENABLED
    is on (docs/admin.md).
    """
    try:
        report = _run_demo(setup_demo)
    except DemoSetupRefusedError as error:
        _demo_refusal(error)
    typer.echo(f"Demo library set up: {_seeded(report.seed)}")


@demo_app.command("seed")
def demo_seed() -> None:
    """Seed the demo household again with the made-up archive, once it is empty."""
    try:
        report = _run_demo(seed_demo)
    except DemoSetupRefusedError as error:
        _demo_refusal(error)
    typer.echo(f"Demo library seeded: {_seeded(report)}")


@demo_app.command("reset")
def demo_reset_command() -> None:
    """Reset the demo now, as the nightly task does: delete every visitor's account,
    empty the demo household and seed it again.

    Waits up to ten minutes for the demo household's running jobs first.
    Runs whether or not LIBRARY_DEMO_ENABLED is on.
    """
    report = _run_demo(reset_demo)
    if report.outcome is DemoResetOutcome.NO_DEMO:
        _demo_refusal(
            DemoSetupRefusedError(
                "there is no demo household, so nothing was reset. Run `library demo setup` to "
                "make one."
            )
        )
    accounts = (
        f"{report.demo_accounts_deleted} demo account"
        f"{'' if report.demo_accounts_deleted == 1 else 's'}"
    )
    if report.demo_accounts_refused:
        typer.echo(
            f"warning: kept {report.demo_accounts_refused} demo account(s) whose deletion was "
            "refused; the worker log names them (demo reset: kept demo account).",
            err=True,
        )
    if report.outcome is DemoResetOutcome.REFUSED or report.seed is None:
        _demo_refusal(
            DemoSetupRefusedError(
                f"{report.refusal} Deleted {accounts}; the documents were not reset."
            )
        )
    typer.echo(
        f"Demo library reset: deleted {accounts} and {report.documents_deleted} documents; "
        f"seeded {_seeded(report.seed)}"
    )


@demo_app.command("remove")
def demo_remove(
    confirm: str = typer.Option(
        ..., "--confirm", help="The demo household's exact name, to confirm it."
    ),
) -> None:
    """Remove the demo: delete its visitors' accounts and its owner, and erase its household.

    The erasure runs as a job in the worker, as any household's erasure
    does. Turn LIBRARY_DEMO_ENABLED off first, so no visitor arrives while
    it runs.
    """

    async def operation(sessions: DemoSessions) -> RemoveReport:
        report = await remove_demo(sessions, confirm=confirm)
        await defer_erasure(report.household_id)
        return report

    try:
        report = _run_demo(operation)
    except DemoSetupRefusedError as error:
        _demo_refusal(error)
    accounts = f"{report.demo_accounts} demo account{'' if report.demo_accounts == 1 else 's'}"
    typer.echo(
        f"Demo library (household {report.household_id}) is being erased: deleted {accounts} and "
        "the demo owner. The erasure job removes its documents and files."
    )


@app.command("secret-key")
def secret_key() -> None:
    """Print a new LIBRARY_SECRET_KEY, for the server's environment.

    It encrypts the secrets kept for each household (their PDF passwords and
    mail-in addresses).
    Set it once and keep it: with another key the stored secrets cannot be read.
    """
    typer.echo(secret_box.new_key())


@import_app.command("paperless")
def import_paperless(
    url: str | None = typer.Option(
        None, "--url", help="paperless-ngx base URL (default: $LIBRARY_PAPERLESS_URL)."
    ),
    token: str | None = typer.Option(
        None, "--token", help="paperless-ngx API token (default: $LIBRARY_PAPERLESS_TOKEN)."
    ),
    dry_run: bool = typer.Option(
        False, "--dry-run", help="Fetch and map everything; write nothing, print the summary."
    ),
    no_extract: bool = typer.Option(
        False, "--no-extract", help="Do not queue Claude extraction for imported documents."
    ),
    limit: int | None = typer.Option(
        None, "--limit", min=1, help="Only consider the first N documents."
    ),
    household: int = typer.Option(DEFAULT_HOUSEHOLD_ID, "--household", min=1, help=HOUSEHOLD_HELP),
) -> None:
    """Import every document from a paperless-ngx instance (see docs/migration.md).

    Idempotent: re-runs skip documents already imported (by paperless id or
    by content hash). Run with --dry-run first.
    """
    settings = get_settings()
    base_url = url or settings.paperless_url
    secret = token or (
        settings.paperless_token.get_secret_value() if settings.paperless_token else None
    )
    if not base_url or not secret:
        typer.echo(
            "error: paperless URL and token required "
            "(--url/--token or LIBRARY_PAPERLESS_URL/LIBRARY_PAPERLESS_TOKEN)"
        )
        raise typer.Exit(code=1)

    async def operation(session: AsyncSession) -> ImportReport:
        # Deferring follow-up jobs (extraction, thumbnails, pipeline) needs
        # the Procrastinate app open. Attribute imported docs to the configured
        # default owner so the owner-as-recipient fallback can fire.
        try:
            default_owner_id = await resolve_owner_id(session, settings.import_default_owner)
        except OwnerNotMemberError as error:
            typer.echo(f"error: LIBRARY_IMPORT_DEFAULT_OWNER: {error}")
            raise typer.Exit(code=1) from None
        async with job_app.open_async(), PaperlessClient(base_url, secret) as client:
            return await run_import(
                session,
                client,
                dry_run=dry_run,
                no_extract=no_extract,
                limit=limit,
                default_owner_id=default_owner_id,
            )

    report = _run_household(household, operation)
    typer.echo(format_report(report))
    if report.failed:
        raise typer.Exit(code=1)


# General document kinds (KIND_SLUGS subset) that carry free-form prose worth
# re-extracting under a new prompt. Restricting to these is the safe default so
# transactional kinds (invoices, receipts, ...) are never re-paid for.
GENERAL_KIND_SLUGS: frozenset[str] = frozenset({"manual", "reference", "research", "note"})


@app.command("backfill")
def backfill(
    limit: int | None = typer.Option(
        None, "--limit", min=1, help="Only enqueue the first N matching documents (by id)."
    ),
    general_only: bool = typer.Option(
        True,
        "--general-only/--all-kinds",
        help=(
            "Restrict to general kinds (manual, reference, research, note) so "
            "transactional documents like invoices are never re-extracted. "
            "Pass --all-kinds to consider every kind."
        ),
    ),
    kinds: str | None = typer.Option(
        None,
        "--kinds",
        help=(
            "Comma-separated kind slugs to restrict to (e.g. 'letter,invoice,"
            "receipt' to backfill recipient-bearing documents first). Overrides "
            "--general-only/--all-kinds."
        ),
    ),
    include_current: bool = typer.Option(
        False,
        "--include-current",
        help=(
            "Re-enqueue documents already at the current prompt version too "
            "(e.g. to pick up markdown-chunking changes)."
        ),
    ),
    dry_run: bool = typer.Option(
        False,
        "--dry-run",
        help="Print how many documents would be enqueued (with scope); enqueue nothing.",
    ),
) -> None:
    """Re-run extract -> markdown -> embed for documents on an old extraction prompt.

    Targets documents whose extraction ``prompt_version`` is missing or differs
    from the current ``PROMPT_VERSION`` so they pick up the latest prompt,
    long-doc sampling, ``topics``, and structure-preserving markdown chunking.
    By default only general kinds (manual, reference, research, note) are
    considered so invoices and receipts are never re-extracted; pass
    ``--all-kinds`` to include everything, or ``--include-current`` to re-enqueue
    regardless of prompt version.

    Re-runs the same path new uploads use (``extract_document`` then
    ``markdown_document``, which re-embeds), so it honours
    ``extra["user_edited_fields"]`` and respects the daily extraction budget —
    documents beyond the budget are skipped worker-side and can be re-queued the
    next day. Use ``--limit`` to throttle per run. The worker must be running to
    do the work; this command only enqueues the jobs.
    """

    async def operation(session: AsyncSession) -> int:
        statement = select(Document.id).where(Document.deleted_at.is_(None))
        if not include_current:
            prompt_version = Document.extra["extraction"]["prompt_version"].astext
            statement = statement.where(
                or_(prompt_version.is_(None), prompt_version != PROMPT_VERSION)
            )
        if kinds:
            slugs = [slug.strip() for slug in kinds.split(",") if slug.strip()]
            statement = statement.where(
                Document.kind_id.in_(select(Kind.id).where(Kind.slug.in_(slugs)))
            )
        elif general_only:
            statement = statement.where(
                Document.kind_id.in_(select(Kind.id).where(Kind.slug.in_(GENERAL_KIND_SLUGS)))
            )
        statement = statement.order_by(Document.id)
        if limit is not None:
            statement = statement.limit(limit)
        document_ids = list((await session.execute(statement)).scalars().all())
        if dry_run:
            return len(document_ids)
        async with job_app.open_async():
            for document_id in document_ids:
                for task in (extract_document, markdown_document):
                    await defer_for_document(task, document_id=document_id, session=session)
        return len(document_ids)

    count = _run_system(operation)
    if dry_run:
        if kinds:
            kinds_scope = f"kinds {kinds}"
        else:
            kinds_scope = "general kinds" if general_only else "all kinds"
        version_scope = (
            "all prompt versions" if include_current else f"prompt_version != {PROMPT_VERSION}"
        )
        typer.echo(f"would queue backfill for {count} document(s) ({kinds_scope}, {version_scope})")
    else:
        typer.echo(f"queued backfill for {count} document(s)")


@app.command("backfill-embeddings")
def backfill_embeddings(
    limit: int | None = typer.Option(
        None, "--limit", min=1, help="Only enqueue the first N documents."
    ),
    include_existing: bool = typer.Option(
        False, "--include-existing", help="Re-embed documents that already have chunks."
    ),
) -> None:
    """Queue embedding for documents that have OCR text but no chunks yet.

    Backfills the semantic index for documents ingested before the embedding
    stage existed. Idempotent — ``embed_document`` replaces a document's
    chunks — so re-running is safe. The worker must be running to compute the
    embeddings; this command only enqueues the jobs.
    """

    async def operation(session: AsyncSession) -> int:
        statement = select(Document.id).where(
            Document.deleted_at.is_(None), Document.ocr_text.isnot(None)
        )
        if not include_existing:
            statement = statement.where(~exists().where(DocumentChunk.document_id == Document.id))
        statement = statement.order_by(Document.id)
        if limit is not None:
            statement = statement.limit(limit)
        document_ids = list((await session.execute(statement)).scalars().all())
        async with job_app.open_async():
            for document_id in document_ids:
                await defer_for_document(embed_document, document_id=document_id, session=session)
        return len(document_ids)

    count = _run_system(operation)
    typer.echo(f"queued embedding for {count} document(s)")


@app.command("backfill-validation")
def backfill_validation(
    limit: int | None = typer.Option(
        None, "--limit", min=1, help="Only process the first N documents."
    ),
) -> None:
    """Recompute review_status + validation findings for existing documents.

    Idempotent: re-running recomputes from current field values. Use after
    deploying new validation rules or to seed the queue on an existing corpus.
    """
    floor = get_settings().extraction_validation_ocr_floor

    async def operation(session: AsyncSession) -> int:
        statement = select(Document).where(Document.deleted_at.is_(None)).order_by(Document.id)
        if limit is not None:
            statement = statement.limit(limit)
        documents = list((await session.execute(statement)).scalars().all())
        today = datetime.now(UTC).date()
        for document in documents:
            kind_slug = None
            if document.kind_id is not None:
                kind = await session.get(Kind, document.kind_id)
                kind_slug = kind.slug if kind is not None else None
            sender_name = None
            if document.sender_id is not None:
                sender = await session.get(Sender, document.sender_id)
                sender_name = sender.name if sender is not None else None
            findings = validate(
                document, kind_slug=kind_slug, sender_name=sender_name, ocr_floor=floor, today=today
            )
            document.review_status = derive_review_status(findings)
            document.extra = {
                **document.extra,
                "validation": {
                    "prompt_version": "backfill",
                    "findings": findings_to_payload(findings),
                    "validated_at": datetime.now(UTC).isoformat(),
                },
            }
        await session.commit()
        return len(documents)

    count = _run_system(operation)
    typer.echo(f"revalidated {count} document(s)")


@app.command("backfill-markdown")
def backfill_markdown(
    limit: int | None = typer.Option(
        None, "--limit", min=1, help="Only enqueue the first N documents."
    ),
    include_existing: bool = typer.Option(
        False, "--include-existing", help="Re-render documents that already have pages."
    ),
) -> None:
    """Queue markdown generation (and re-embed) for documents without pages.

    Backfills the markdown layer for documents ingested before the markdown
    stage existed. Idempotent — ``markdown_document`` replaces a document's
    pages and chunks — so re-running is safe. The worker must be running to do
    the work; this command only enqueues the jobs.
    """

    async def operation(session: AsyncSession) -> int:
        statement = select(Document.id).where(Document.deleted_at.is_(None))
        if not include_existing:
            statement = statement.where(~exists().where(DocumentPage.document_id == Document.id))
        statement = statement.order_by(Document.id)
        if limit is not None:
            statement = statement.limit(limit)
        document_ids = list((await session.execute(statement)).scalars().all())
        async with job_app.open_async():
            for document_id in document_ids:
                await defer_for_document(
                    markdown_document, document_id=document_id, session=session
                )
        return len(document_ids)

    count = _run_system(operation)
    typer.echo(f"queued markdown generation for {count} document(s)")


@app.command("backfill-summaries")
def backfill_summaries(
    limit: int | None = typer.Option(
        None, "--limit", min=1, help="Only enqueue the first N documents."
    ),
) -> None:
    """Queue metadata extraction for indexed documents that have no summary.

    Backfills summaries for documents ingested before the summary was
    generated. Re-runs the same extraction path new uploads use (via
    ``extract_document``), so it honours ``extra["user_edited_fields"]`` and
    respects the daily extraction budget — documents beyond the budget are
    skipped and can be re-queued the next day. The worker must be running to
    do the work; this command only enqueues the jobs.
    """

    async def operation(session: AsyncSession) -> int:
        statement = (
            select(Document.id)
            .where(
                Document.deleted_at.is_(None),
                Document.status == DocumentStatus.INDEXED,
                Document.summary.is_(None),
            )
            .order_by(Document.id)
        )
        if limit is not None:
            statement = statement.limit(limit)
        document_ids = list((await session.execute(statement)).scalars().all())
        async with job_app.open_async():
            for document_id in document_ids:
                await defer_for_document(extract_document, document_id=document_id, session=session)
        return len(document_ids)

    count = _run_system(operation)
    typer.echo(f"queued extraction for {count} document(s)")


@app.command("label-archive")
def label_archive(
    limit: int = typer.Option(0, "--limit", help="Stop after this many documents (0 = all)."),
    only: int = typer.Option(0, "--only", help="Label just this document id."),
    relabel: bool = typer.Option(
        False, "--relabel", help="Also re-label documents that already carry labels."
    ),
    household: int = typer.Option(DEFAULT_HOUSEHOLD_ID, "--household", min=1, help=HOUSEHOLD_HELP),
) -> None:
    """Seed the facet vocabulary if needed, then label documents that lack labels."""
    from library.facets.apply import label_and_apply
    from library.facets.backfill import run_backfill
    from library.facets.seed import seed_vocabulary

    settings = get_settings()

    async def _operation(session: AsyncSession) -> tuple[int, int, int]:
        created = await seed_vocabulary(session)
        await session.commit()
        if created:
            typer.echo(f"seeded {created} facet values")
        if only:
            try:
                outcome = await label_and_apply(session, settings, only)
            except HouseholdBudgetExhausted as exc:
                typer.echo(exc.notice())
                return 0, 0, 1
            if outcome is None:
                return 0, 0, 1
            await session.commit()
            typer.echo(f"document {only}: {outcome.applied}")
            if not outcome.applied:
                return 0, 1, 0
            return 1, 0, 0
        return await run_backfill(
            session, settings, relabel=relabel, limit=limit or None, on_capped=_echo_cap
        )

    labelled, empty, skipped = _run_household(household, _operation)
    typer.echo(f"labelled {labelled}, empty {empty}, skipped {skipped}")


@app.command("recipients")
def recipients_command(
    list_duplicates: bool = typer.Option(False, "--list", help="Show duplicate groups."),
    merge: str = typer.Option(
        "", "--merge", help="KEEP_ID:DROP_ID[,DROP_ID...] — repoint and delete."
    ),
    household: int = typer.Option(DEFAULT_HOUSEHOLD_ID, "--household", min=1, help=HOUSEHOLD_HELP),
) -> None:
    """Inspect and consolidate duplicate recipient rows."""
    from library.facets.recipients import duplicate_recipient_groups, merge_recipients

    async def _operation(session: AsyncSession) -> str | None:
        if merge:
            keep_raw, _, drops_raw = merge.partition(":")
            if not drops_raw:
                return "error: expected KEEP_ID:DROP_ID[,DROP_ID...]"
            try:
                keep_id = int(keep_raw)
                drop_ids = [int(part) for part in drops_raw.split(",")]
            except ValueError:
                return "error: KEEP_ID and DROP_ID must be integers"
            try:
                moved = await merge_recipients(session, keep_id, drop_ids)
            except ValueError as exc:
                return f"error: {exc}"
            await session.commit()
            return f"moved {moved} documents"
        if list_duplicates:
            groups = await duplicate_recipient_groups(session)
            if not groups:
                return "no duplicate recipients"
            lines = []
            for key, members in groups:
                rendered = ", ".join(f"{rid}={name!r} ({n} docs)" for rid, name, n in members)
                lines.append(f"{key}: {rendered}")
            return "\n".join(lines)
        return None

    result = _run_household(household, _operation)
    if result is None:
        typer.echo("(pass --list or --merge)")
        return
    typer.echo(result)
    if result.startswith("error:"):
        raise typer.Exit(code=1)


@app.command("backfill-amounts")
def backfill_amounts(
    limit: int = typer.Option(0, "--limit", help="Stop after this many documents (0 = all)."),
) -> None:
    """Decide amount_kind (and capture reference) for documents that lack it."""
    from library.money.backfill import run_amount_backfill

    settings = get_settings()

    async def _operation(session: AsyncSession) -> tuple[int, int, int]:
        return await run_amount_backfill(
            session, settings, limit=limit or None, on_capped=_echo_cap
        )

    classified, empty, skipped = _run_system(_operation)
    typer.echo(f"classified {classified}, empty {empty}, skipped {skipped}")


@app.command("repair-receipt-references")
def repair_receipt_references(
    apply: bool = typer.Option(
        False, "--apply", help="Write the repairs (default: dry run, list only)."
    ),
) -> None:
    """Give receipts the reference of the invoice they quote, so the pair counts once.

    A receipt extracted with its own receipt number, while its text quotes the
    number of exactly one invoice from the same sender for the same amount and
    currency, takes that invoice number (#296). Without it the two documents'
    references differ, which marks them as two payments and doubles totals.
    Runs across every household. The default is a dry run; ``--apply`` writes
    each repair and records a ``reference_repaired`` event on the receipt.
    """
    from library.money.receipt_reference import apply_repairs, find_repairs

    async def _operation(session: AsyncSession) -> tuple[list[str], int]:
        repairs = await find_repairs(session)
        lines = [
            f"{r.receipt_id}\t{r.old_reference} -> {r.new_reference}\t(invoice {r.invoice_id})"
            for r in repairs
        ]
        applied = 0
        if apply:
            applied = await apply_repairs(session, repairs)
            await session.commit()
        return lines, applied

    lines, applied = _run_system(_operation)
    for line in lines:
        typer.echo(line)
    if apply:
        typer.echo(f"repaired {applied} of {len(lines)} receipt(s)")
    else:
        typer.echo(f"{len(lines)} receipt(s) to repair — dry run, nothing written")
        if lines:
            typer.echo("apply with: library repair-receipt-references --apply")


@app.command("sweep-matters")
def sweep_matters(
    limit: int | None = typer.Option(
        None, "--limit", min=1, help="Only enqueue the first N documents."
    ),
    all_documents: bool = typer.Option(
        False,
        "--all",
        help="Re-classify every non-deleted document, not just unclassified ones.",
    ),
    reclassify: bool = typer.Option(
        False,
        "--reclassify",
        help=(
            "Re-file from scratch: REPLACE each document's auto-assigned matters "
            "with a fresh prediction (implies --all). Use after improving hints "
            "or categories to correct earlier mis-filing. Hand-edited documents "
            "are still skipped."
        ),
    ),
    dry_run: bool = typer.Option(
        False, "--dry-run", help="Report the candidate count without enqueuing anything."
    ),
) -> None:
    """Queue business-matter classification for documents.

    Run after the matter vocabulary changes (a matter added, renamed, or its
    hint edited) so existing documents are re-filed against the new list.

    Modes:

    - default: only never-classified documents (no ``extra['matter_classification']``
      provenance) are queued, in **merge** mode (add-only).
    - ``--all``: every non-deleted document, still merge mode.
    - ``--reclassify``: every non-deleted document in **replace** mode — each
      document's auto-assigned matters are cleared and re-predicted, correcting
      earlier mis-filing. This is the flag to use after sharpening hints.

    In every mode, documents whose matters were hand-edited
    (``extra['user_edited_fields']`` contains ``matters``) are skipped by the
    classifier, so manual curation is never overwritten. The worker must be
    running to do the work; this command only enqueues the jobs.
    """

    async def operation(session: AsyncSession) -> int:
        statement = select(Document.id).where(Document.deleted_at.is_(None))
        # --reclassify and --all both target the whole corpus; only the plain
        # default narrows to never-classified documents.
        if not all_documents and not reclassify:
            # Not yet classified: no provenance stamp from a prior pass.
            statement = statement.where(Document.extra["matter_classification"].is_(None))
        statement = statement.order_by(Document.id)
        if limit is not None:
            statement = statement.limit(limit)
        document_ids = list((await session.execute(statement)).scalars().all())
        if dry_run:
            return len(document_ids)
        async with job_app.open_async():
            for document_id in document_ids:
                await defer_for_document(
                    classify_document_matters,
                    document_id=document_id,
                    session=session,
                    replace=reclassify,
                )
        return len(document_ids)

    count = _run_system(operation)
    verb = "re-classify (replace)" if reclassify else "matter classification"
    if dry_run:
        typer.echo(f"{count} document(s) would be queued for {verb}")
    else:
        typer.echo(f"queued {verb} for {count} document(s)")


# Junk image documents (email logo/tracker PNGs) carry almost no OCR text and
# are tiny on disk. A real photographed/scanned page fails BOTH tests: dense
# OCR output and a file comfortably over 20 kB.
JUNK_OCR_CHARS_MAX: int = 100
JUNK_IMAGE_BYTES_MAX: int = 20_000


def _sweep_candidates_statement() -> Select[Any]:
    """Select (Document, ocr_chars, size_bytes) rows matching the junk-image heuristic.

    Size comes from the first ``received`` IngestionEvent's ``detail->>'size'``
    (documents have no size column); paperless-imported documents may lack it,
    in which case the size branch is NULL and only the OCR branch can match.
    """
    received_size = (
        select(cast(IngestionEvent.detail["size"].astext, BigInteger))
        .where(
            IngestionEvent.document_id == Document.id,
            IngestionEvent.event == "received",
        )
        .order_by(IngestionEvent.id)
        .limit(1)
        .scalar_subquery()
    )
    ocr_chars = func.length(func.coalesce(Document.ocr_text, ""))
    return (
        select(Document, ocr_chars.label("ocr_chars"), received_size.label("size_bytes"))
        .where(
            Document.deleted_at.is_(None),
            Document.mime_type.like("image/%"),
            or_(ocr_chars < JUNK_OCR_CHARS_MAX, received_size < JUNK_IMAGE_BYTES_MAX),
        )
        .order_by(Document.id)
    )


@app.command("sweep-junk")
def sweep_junk(
    apply: bool = typer.Option(
        False,
        "--apply",
        help="Soft-delete the documents named via --ids (default: dry run, list only).",
    ),
    ids: str | None = typer.Option(
        None,
        "--ids",
        help="Comma-separated document ids to soft-delete (required with --apply).",
    ),
) -> None:
    """Find (and with --apply, soft-delete) junk image documents.

    Candidates are non-deleted ``image/*`` documents whose OCR text is under
    100 characters OR whose original upload was under 20 kB (size read from the
    ``received`` ingestion event; absent for some paperless imports). The
    default is a DRY RUN that only lists candidates. ``--apply`` requires an
    explicit ``--ids`` list, refuses any id outside the candidate set, skips
    already-deleted ids, and never hard-deletes: it mirrors the API delete
    endpoint (sets ``deleted_at`` and records a ``deleted`` event with empty
    detail), so swept documents can be restored until the retention purge.
    """
    if apply and not ids:
        typer.echo(
            "error: --apply requires --ids with an explicit comma-separated list of "
            "document ids (run without --apply first to list candidates)"
        )
        raise typer.Exit(code=1)
    if ids and not apply:
        typer.echo("error: --ids only makes sense with --apply")
        raise typer.Exit(code=1)

    if not apply:

        async def list_operation(session: AsyncSession) -> list[tuple[Document, int, int | None]]:
            rows = (await session.execute(_sweep_candidates_statement())).all()
            return [(row[0], row[1], row[2]) for row in rows]

        candidates = _run_system(list_operation)
        for document, ocr_chars, size_bytes in candidates:
            size = "?" if size_bytes is None else str(size_bytes)
            typer.echo(
                f"{document.id}\t{document.original_filename or '-'}\t{document.mime_type}"
                f"\t{size} B\t{ocr_chars} OCR chars\t{document.source.value}"
            )
        typer.echo(f"{len(candidates)} junk image candidate(s) — dry run, nothing deleted")
        if candidates:
            id_list = ",".join(str(document.id) for document, _, _ in candidates)
            typer.echo(f"apply with: library sweep-junk --apply --ids {id_list}")
        return

    try:
        target_ids = sorted({int(part) for part in (ids or "").split(",") if part.strip()})
    except ValueError:
        typer.echo(f"error: --ids must be a comma-separated list of integers, got: {ids}")
        raise typer.Exit(code=1) from None
    if not target_ids:
        typer.echo("error: --ids is empty")
        raise typer.Exit(code=1)

    async def apply_operation(session: AsyncSession) -> tuple[list[int], list[int]]:
        candidate_ids = {
            row[0].id for row in (await session.execute(_sweep_candidates_statement())).all()
        }
        documents = {
            document.id: document
            for document in (
                await session.execute(select(Document).where(Document.id.in_(target_ids)))
            ).scalars()
        }
        missing = [i for i in target_ids if i not in documents]
        already = [i for i in target_ids if i in documents and documents[i].deleted_at is not None]
        refused = [
            i
            for i in target_ids
            if i in documents and documents[i].deleted_at is None and i not in candidate_ids
        ]
        if missing or refused:
            # Refuse the whole batch before touching anything: --ids must name
            # only current candidates (or already-deleted ids, which are skipped).
            for document_id in missing:
                typer.echo(f"error: {document_id} does not exist")
            for document_id in refused:
                typer.echo(
                    f"error: {document_id} is not a junk-image candidate — refusing to delete it"
                )
            typer.echo("nothing deleted")
            raise typer.Exit(code=1)

        deleted: list[int] = []
        for document_id in target_ids:
            if document_id in already:
                continue
            document = documents[document_id]
            # Mirror DELETE /api/documents/{id}: soft-delete + audit event, in
            # the document's household (a system session sets none).
            document.deleted_at = datetime.now(UTC)
            session.add(
                IngestionEvent(
                    household_id=document.household_id,
                    document_id=document.id,
                    event="deleted",
                    detail={},
                )
            )
            deleted.append(document_id)
        await session.commit()
        return deleted, already

    deleted, already = _run_system(apply_operation)
    for document_id in already:
        typer.echo(f"{document_id} already deleted — skipped")
    for document_id in deleted:
        typer.echo(f"soft-deleted {document_id}")
    typer.echo(f"soft-deleted {len(deleted)} document(s), skipped {len(already)} already deleted")


# Encrypted PDFs cannot be OCR'd (pypdfium2 cannot read them without the
# password), so a password-protected upload made before ingest-time unlocking
# existed always landed in `failed`. That is the candidate set this backfill
# re-examines with the configured `pdf_unlock_passwords`.
def _encrypted_candidates_statement() -> Select[Any]:
    return (
        select(Document)
        .where(
            Document.deleted_at.is_(None),
            Document.mime_type == "application/pdf",
            Document.status == DocumentStatus.FAILED,
        )
        .order_by(Document.id)
    )


def _classify_pdf(content: bytes, passwords: list[str]) -> tuple[str, bytes | None]:
    """Classify a stored PDF against the passwords via ``unlock_pdf``'s contract.

    - ``("skip", None)`` — not encrypted / unreadable (not a candidate).
    - ``("locked", None)`` — encrypted, no configured password unlocks it.
    - ``("unlockable", <bytes>)`` — encrypted; the bytes are the decrypted PDF.
    """
    try:
        unlocked = unlock_pdf(content, passwords)
    except PdfLockedError:
        return "locked", None
    if unlocked is content:
        return "skip", None
    return "unlockable", unlocked


class _HouseholdPasswords:
    """Each household's PDF passwords, read once per household for one sweep."""

    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self._session = session
        self._settings = settings
        self._by_household: dict[int, list[str]] = {}

    async def of(self, household_id: int) -> list[str]:
        if household_id not in self._by_household:
            self._by_household[household_id] = await pdf_passwords.passwords_for(
                self._session, household_id, self._settings
            )
        return self._by_household[household_id]


@app.command("sweep-encrypted")
def sweep_encrypted(
    apply: bool = typer.Option(
        False,
        "--apply",
        help="Unlock the documents named via --ids in place (default: dry run, list only).",
    ),
    ids: str | None = typer.Option(
        None,
        "--ids",
        help="Comma-separated document ids to unlock (required with --apply).",
    ),
) -> None:
    """Find (and with --apply, unlock in place) encrypted PDF documents.

    Candidates are non-deleted ``application/pdf`` documents stuck in ``failed``
    whose stored original is encrypted. Each is tested against its own
    household's PDF passwords, and for household 1 also against
    ``LIBRARY_PDF_UNLOCK_PASSWORDS`` (the empty password is always tried). The
    default is a DRY RUN that only lists the encrypted candidates and whether
    each is ``unlockable`` or ``locked`` — nothing is written, and passwords are
    never printed.

    ``--apply`` requires an explicit ``--ids`` list and refuses any id that is
    not a current *unlockable* candidate. For each accepted id it stores the
    decrypted PDF (the new source of truth), points the row at the new sha256,
    resets it to ``received`` (clearing the stale OCR fields), records a
    ``pdf_unlocked_backfill`` event, removes the old encrypted original, and
    re-queues ``process_document`` so the worker OCRs/extracts/embeds it. A
    document whose decrypted content already exists (sha256 collision) is skipped
    and reported. The worker must be running for the re-queued jobs to run.
    """
    settings = get_settings()

    if apply and not ids:
        typer.echo(
            "error: --apply requires --ids with an explicit comma-separated list of "
            "document ids (run without --apply first to list candidates)"
        )
        raise typer.Exit(code=1)
    if ids and not apply:
        typer.echo("error: --ids only makes sense with --apply")
        raise typer.Exit(code=1)

    if not apply:

        async def list_operation(session: AsyncSession) -> tuple[int, list[tuple[Document, str]]]:
            documents = (await session.execute(_encrypted_candidates_statement())).scalars().all()
            candidates: list[tuple[Document, str]] = []
            passwords = _HouseholdPasswords(session, settings)
            for document in documents:
                try:
                    content = path_for(
                        document.sha256, household_id=document.household_id
                    ).read_bytes()
                except FileNotFoundError:
                    candidates.append((document, "missing-file"))
                    continue
                label, _ = _classify_pdf(content, await passwords.of(document.household_id))
                if label != "skip":
                    candidates.append((document, label))
            return len(documents), candidates

        scanned, candidates = _run_system(list_operation)
        unlockable = [document for document, label in candidates if label == "unlockable"]
        for document, label in candidates:
            typer.echo(f"{document.id}\t{document.original_filename or '-'}\t{label}")
        typer.echo(
            f"{scanned} failed PDF(s) scanned, {len(candidates)} encrypted, "
            f"{len(unlockable)} unlockable with the known passwords — dry run, nothing changed"
        )
        if unlockable:
            id_list = ",".join(str(document.id) for document in unlockable)
            typer.echo(f"apply with: library sweep-encrypted --apply --ids {id_list}")
        return

    try:
        target_ids = sorted({int(part) for part in (ids or "").split(",") if part.strip()})
    except ValueError:
        typer.echo(f"error: --ids must be a comma-separated list of integers, got: {ids}")
        raise typer.Exit(code=1) from None
    if not target_ids:
        typer.echo("error: --ids is empty")
        raise typer.Exit(code=1)

    async def apply_operation(
        session: AsyncSession,
    ) -> tuple[list[int], list[tuple[int, int]]]:
        documents = {
            document.id: document
            for document in (
                await session.execute(select(Document).where(Document.id.in_(target_ids)))
            ).scalars()
        }
        # Recompute the unlockable decrypted bytes per target; refuse any id that
        # is not a current unlockable candidate (whole batch, before any write).
        decrypted: dict[int, bytes] = {}
        missing = [i for i in target_ids if i not in documents]
        refused: list[int] = []
        passwords = _HouseholdPasswords(session, settings)
        for document_id in target_ids:
            document = documents.get(document_id)
            if document is None:
                continue
            if (
                document.deleted_at is not None
                or document.mime_type != "application/pdf"
                or document.status is not DocumentStatus.FAILED
            ):
                refused.append(document_id)
                continue
            try:
                content = path_for(document.sha256, household_id=document.household_id).read_bytes()
            except FileNotFoundError:
                refused.append(document_id)
                continue
            label, unlocked = _classify_pdf(content, await passwords.of(document.household_id))
            if label != "unlockable" or unlocked is None:
                refused.append(document_id)
                continue
            decrypted[document_id] = unlocked
        if missing or refused:
            for document_id in missing:
                typer.echo(f"error: {document_id} does not exist")
            for document_id in refused:
                typer.echo(
                    f"error: {document_id} is not an unlockable encrypted PDF candidate — "
                    "refusing to touch it"
                )
            typer.echo("nothing changed")
            raise typer.Exit(code=1)

        unlocked_ids: list[int] = []
        collisions: list[tuple[int, int]] = []
        removed: list[tuple[str, int]] = []
        for document_id in target_ids:
            document = documents[document_id]
            new_content = decrypted[document_id]
            new_sha = hashlib.sha256(new_content).hexdigest()
            old_sha = document.sha256
            # sha256 is unique within a household: if the decrypted content
            # already exists there (as any document, including soft-deleted),
            # skip rather than raise. Another household's copy is no collision.
            existing_id = (
                await session.execute(
                    select(Document.id).where(
                        Document.household_id == document.household_id,
                        Document.sha256 == new_sha,
                        Document.id != document.id,
                    )
                )
            ).scalar_one_or_none()
            if existing_id is not None:
                collisions.append((document_id, existing_id))
                continue
            # Write the decrypted original before pointing the row at it.
            store(new_content, household_id=document.household_id)
            document.sha256 = new_sha
            document.status = DocumentStatus.RECEIVED
            document.ocr_text = None
            document.ocr_confidence = None
            document.page_count = None
            document.searchable_pdf = False
            session.add(
                IngestionEvent(
                    household_id=document.household_id,
                    document_id=document.id,
                    event="pdf_unlocked_backfill",
                    detail={"old_sha256": old_sha, "new_sha256": new_sha, "pdf_unlocked": True},
                )
            )
            removed.append((old_sha, document.household_id))
            unlocked_ids.append(document_id)
        await session.commit()
        # Post-commit (the row already points at the new file): drop the old
        # encrypted originals and re-queue the pipeline. A crash here only
        # orphans a harmless old file — never a row pointing at a missing file.
        for old_sha, household_id in removed:
            remove(old_sha, household_id=household_id)
        if unlocked_ids:
            async with job_app.open_async():
                for document_id in unlocked_ids:
                    await defer_for_document(
                        process_document, document_id=document_id, session=session
                    )
        return unlocked_ids, collisions

    unlocked_ids, collisions = _run_system(apply_operation)
    for document_id, existing_id in collisions:
        typer.echo(
            f"{document_id} skipped — decrypted content already exists as document {existing_id}"
        )
    for document_id in unlocked_ids:
        typer.echo(f"unlocked {document_id} (re-queued for processing)")
    typer.echo(f"unlocked {len(unlocked_ids)} document(s), skipped {len(collisions)} collision(s)")


@storage_app.command("adopt-legacy")
def storage_adopt_legacy(
    check: bool = typer.Option(
        False,
        "--check",
        help="Only count the files still to move; exit 1 while any remain. Moves nothing.",
    ),
    reverse: bool = typer.Option(
        False,
        "--reverse",
        help="Move household 1's files back into the legacy layout, for a rollback "
        "to an image that reads only that.",
    ),
) -> None:
    """Move the legacy layout's files into household 1's storage root.

    Files stored before households had their own roots sit under
    ``LIBRARY_DATA_DIR/originals`` and ``LIBRARY_DATA_DIR/derived``; all of them
    are household 1's. Each is renamed to the same path under
    ``households/1/``: a rename, never a copy, so the data directory and
    ``households/`` must be one filesystem, and the command refuses before
    moving anything when they are not. It never replaces a file: one already
    at the destination with the same bytes is kept and the legacy copy
    removed; one with other bytes is reported as a conflict and both stay
    (exit 1). Safe to interrupt and run again.

    Opens no database connection: it reads only ``LIBRARY_DATA_DIR``, so it
    runs with the database down. ``--reverse`` moves household 1's files back
    and leaves any other household's where they are.
    """
    settings = get_settings()
    data_dir = settings.data_dir
    if check:
        remaining = count_legacy(data_dir=data_dir, reverse=reverse)
        if reverse:
            typer.echo(f"{remaining} file(s) of household 1 remain under households/1")
        elif remaining:
            typer.echo(f"{remaining} legacy file(s) remain under originals/ and derived/")
        else:
            typer.echo("no legacy files remain")
        raise typer.Exit(code=1 if remaining else 0)

    try:
        report = adopt_legacy(data_dir=data_dir, reverse=reverse)
    except CrossDeviceError as error:
        typer.echo(f"error: {error}")
        typer.echo("nothing was moved")
        raise typer.Exit(code=1) from None

    for conflict in report.conflicts:
        typer.echo(f"conflict: {conflict.source} differs from {conflict.destination}; both kept")
    typer.echo(
        f"moved {report.moved}, {report.already_there} already in place (legacy copy "
        f"removed), {len(report.conflicts)} conflict(s), {report.remaining} file(s) remain"
    )
    if report.other_households:
        typer.echo(f"{report.other_households} file(s) of other households stay under households/")
    if report.conflicts:
        typer.echo(
            "a conflict means the app wrote that path since the upgrade, so the file under "
            "households/1/ is the current one: delete the legacy file under originals/ or "
            "derived/, then run the command again"
        )
        raise typer.Exit(code=1)


@storage_app.command("backfill-sizes")
def storage_backfill_sizes() -> None:
    """Record the size of each document filed before sizes were kept.

    Reads the original of every document whose ``size_bytes`` is unset and
    writes its size, which the household's storage quota counts
    (docs/admin.md §1.1.7). A document whose file is missing is reported and
    left unset, and counts as 0 bytes. Safe to run again: it reads only the
    documents still unset.
    """
    data_dir = get_settings().data_dir

    async def operation(session: AsyncSession) -> tuple[int, list[int]]:
        rows = (
            await session.execute(
                select(Document.id, Document.sha256, Document.household_id)
                .where(Document.size_bytes.is_(None))
                .order_by(Document.id)
            )
        ).all()
        sized = 0
        missing: list[int] = []
        for document_id, sha256, household_id in rows:
            try:
                size = path_for(sha256, household_id=household_id, data_dir=data_dir).stat().st_size
            except FileNotFoundError:
                missing.append(document_id)
                continue
            await session.execute(
                update(Document).where(Document.id == document_id).values(size_bytes=size)
            )
            sized += 1
        await session.commit()
        return sized, missing

    sized, missing = _run_system(operation)
    typer.echo(f"recorded the size of {sized} document(s)")
    if missing:
        typer.echo(
            f"{len(missing)} document(s) have no file and stay unsized: "
            + ", ".join(str(document_id) for document_id in missing)
        )


@app.command("eval-extractions")
def eval_extractions(
    sample: int | None = typer.Option(
        None, "--sample", min=1, help="Judge a head-slice of N documents."
    ),
    judge_all: bool = typer.Option(
        False, "--all", help="Judge every eligible document (ignores --sample)."
    ),
) -> None:
    """Score extraction quality (flywheel + LLM judge) and record an eval run.

    Flywheel accuracy is computed over every document carrying corrections.
    The judge runs over the sampled set (or all eligible documents with OCR
    text) for coverage. One eval_runs row is written, pinned to the modal
    prompt_version + model so runs are comparable over time.

    Sampling is a deterministic head-slice (``eligible[:N]``). Random sampling
    is a documented follow-up.
    """
    settings = get_settings()
    api_key = settings.anthropic_api_key
    if api_key is None:
        typer.echo("error: LIBRARY_ANTHROPIC_API_KEY is required to run the judge")
        raise typer.Exit(code=1)

    async def operation(session: AsyncSession) -> EvalRun:
        all_docs = list(
            (
                await session.execute(
                    select(Document).where(Document.deleted_at.is_(None)).order_by(Document.id)
                )
            )
            .scalars()
            .all()
        )
        flywheel = flywheel_accuracy(all_docs)

        eligible = [d for d in all_docs if (d.ocr_text or "").strip()]
        if not judge_all and sample is not None:
            eligible = eligible[:sample]

        results: list[JudgeResult] = []
        judge_meter = Meter(Surface.EVAL)
        async with metered_client(
            settings, judge_meter, api_key=api_key.get_secret_value()
        ) as client:
            for document in eligible:
                results.append(await judge(document, client=client, settings=settings))

        agreement = judge_agreement(results)
        per_field = combine(flywheel, agreement)
        distribution = version_distribution(eligible or all_docs)
        version, model = modal_version(distribution)
        overall = {
            "documents_total": len(all_docs),
            "reviewed_total": sum(1 for d in all_docs if (d.extra or {}).get("corrections")),
            "judged_total": len(results),
        }
        run = EvalRun(
            prompt_version=version,
            model=model,
            version_mix=distribution,
            sample_size=len(results),
            per_field=per_field,
            overall=overall,
        )
        session.add(run)
        await session.commit()
        await session.refresh(run)
        return run

    run = _run_system(operation)
    typer.echo(
        f"eval run #{run.id}"
        f"  prompt={run.prompt_version} model={run.model} judged={run.sample_size}"
    )
    typer.echo(f"{'field':<18}{'flywheel':>12}{'judge':>12}{'n':>6}")
    for field, scores in run.per_field.items():
        fw = "-" if scores["flywheel_accuracy"] is None else f"{scores['flywheel_accuracy']:.0%}"
        jg = "-" if scores["judge_agreement"] is None else f"{scores['judge_agreement']:.0%}"
        typer.echo(f"{field:<18}{fw:>12}{jg:>12}{scores['n']:>6}")


def _redact_database_url(url: str) -> str:
    """``url`` with any embedded password blanked, safe to print to a terminal.

    Deliberately NOT ``sqlalchemy.engine.make_url(url).render_as_string(
    hide_password=True)``, despite that being the obvious "use the tested
    library" fix for the regex this replaced. Verified by executing both
    against ``postgresql+asyncpg://lib:p@ss@db/library`` (a password
    containing an unencoded ``@``): SQLAlchemy's own URL parser
    (``sqlalchemy.engine.url._parse_url``) uses a ``[^@]*`` password group in
    its regex, which — exactly like the hand-rolled regex this function used
    to use — stops at the FIRST unescaped ``@``, parsing password ``"p"`` and
    host ``"ss@db"``. ``render_as_string(hide_password=True)`` then still
    renders ``...lib:***@ss@db/library``, leaking the password's tail ``ss``
    as part of what it thinks is the host — the exact bug this function
    exists to fix, reproduced through the "fix".

    ``urllib.parse.urlsplit`` does not have this problem: per RFC 3986 it
    splits an authority's userinfo from its host at the LAST ``@``, so
    ``rpartition("@")`` on the netloc always finds the real host boundary
    regardless of how many literal ``@`` characters the password contains.
    """
    parts = urlsplit(url)
    userinfo, sep, hostport = parts.netloc.rpartition("@")
    if sep and ":" in userinfo:
        user, _, _password = userinfo.partition(":")
        userinfo = f"{user}:***"
    return urlunsplit(parts._replace(netloc=f"{userinfo}{sep}{hostport}"))


async def _seed_scenario(session: AsyncSession, scenario: Scenario) -> None:
    """Seed one scenario's documents into ``session`` and flush — never commit.

    Looks up each sender by name / each kind by slug rather than blindly
    inserting, so a scenario re-run against the same (rolled-back-to) database
    reuses rows instead of tripping ``Sender.name``'s unique constraint. Kinds
    are never created here: they are seeded by migration, and a typo'd slug
    should fail loudly (``scalar_one``) rather than silently invent a new kind.
    """
    senders: dict[str, Sender] = {}
    kinds: dict[str, Kind] = {}
    for index, seed_doc in enumerate(scenario.docs):
        sender = senders.get(seed_doc.sender_name)
        if sender is None:
            sender = (
                await session.execute(select(Sender).where(Sender.name == seed_doc.sender_name))
            ).scalar_one_or_none()
            if sender is None:
                sender = Sender(name=seed_doc.sender_name)
                session.add(sender)
                await session.flush()
            senders[seed_doc.sender_name] = sender

        kind = kinds.get(seed_doc.kind_slug)
        if kind is None:
            kind = (
                await session.execute(select(Kind).where(Kind.slug == seed_doc.kind_slug))
            ).scalar_one()
            kinds[seed_doc.kind_slug] = kind

        marker = f"disclosure-eval:{scenario.name}:{index}"
        session.add(
            Document(
                sha256=hashlib.sha256(marker.encode()).hexdigest(),
                mime_type="application/pdf",
                source=DocumentSource.UPLOAD,
                title=seed_doc.title,
                sender=sender,
                kind=kind,
                document_date=seed_doc.document_date,
                amount_total=Decimal(seed_doc.amount) if seed_doc.amount is not None else None,
                # Only meaningful alongside an amount; harmless without one.
                amount_kind=seed_doc.amount_kind if seed_doc.amount is not None else None,
                currency=seed_doc.currency,
                review_status=seed_doc.review_status,
            )
        )
    await session.flush()


async def _seed_corpus(session: AsyncSession) -> dict[str, int]:
    """Seed the recall corpus and embed it; return marker -> document id.

    Embeds through ``jobs.run_embed`` rather than inserting chunks directly, so
    the eval measures the pipeline that actually runs in production — chunking
    rules, comment handling, and (once Plan B Task 7 lands) the contextual
    header. A hand-rolled insert here would quietly stop measuring #6 the moment
    it shipped, which is the one thing this eval exists to measure.

    Flushes but never commits: the caller runs inside ``_run_rolled_back``.
    ``run_embed`` calls ``session.commit()`` internally to record its ingestion
    event; under that binding a commit can only release a SAVEPOINT.
    """
    senders: dict[str, Sender] = {}
    kinds: dict[str, Kind] = {}
    ids_by_marker: dict[str, int] = {}

    for doc in CORPUS:
        sender = senders.get(doc.sender_name)
        if sender is None:
            sender = (
                await session.execute(select(Sender).where(Sender.name == doc.sender_name))
            ).scalar_one_or_none()
            if sender is None:
                sender = Sender(name=doc.sender_name)
                session.add(sender)
                await session.flush()
            senders[doc.sender_name] = sender

        kind = kinds.get(doc.kind_slug)
        if kind is None:
            kind = (
                await session.execute(select(Kind).where(Kind.slug == doc.kind_slug))
            ).scalar_one()
            kinds[doc.kind_slug] = kind

        marker = f"recall-eval:{doc.marker}"
        document = Document(
            sha256=hashlib.sha256(marker.encode()).hexdigest(),
            mime_type="application/pdf",
            source=DocumentSource.UPLOAD,
            title=doc.title,
            sender=sender,
            kind=kind,
            document_date=doc.document_date,
            ocr_text=doc.body,
        )
        session.add(document)
        await session.flush()
        ids_by_marker[doc.marker] = document.id

    await session.flush()
    for doc in CORPUS:
        seeded_document = await session.get(Document, ids_by_marker[doc.marker])
        if seeded_document is None:  # pragma: no cover - just flushed it
            raise RuntimeError(f"seeded document for {doc.marker} vanished")
        await run_embed(session, seeded_document)

    # Post-condition: ``run_embed`` is fail-open by design (a disabled or
    # unreachable embedder is recorded as an ``IngestionEvent`` and swallowed,
    # never raised — see its docstring). Left unchecked, a seed that embedded
    # nothing still "succeeds": every case's ``semantic_search`` call then
    # falls back to the FTS leg of RRF alone and prints plausible-looking
    # per-case numbers that are not measuring retrieval recall at all. The
    # corpus no longer guarantees one chunk per document (crowders are five),
    # so this is the floor and the declared-count check below is the real
    # assertion; ">= 1" still catches the dead-embedder case it was written for.
    seeded_ids = list(ids_by_marker.values())
    chunk_count_rows = (
        await session.execute(
            select(DocumentChunk.document_id, func.count())
            .where(DocumentChunk.document_id.in_(seeded_ids))
            .group_by(DocumentChunk.document_id)
        )
    ).all()
    # NOT `dict(result.tuples())`: `Result` (and its `.tuples()`, which just
    # returns `self`) exposes a `.keys()` method, so the plain `dict()`
    # builtin takes that as a signal to use the MAPPING protocol — calling
    # `result[key]` for each column name — rather than iterating (key, value)
    # pairs, and raises exactly this `TypeError`. `.all()` first materialises
    # plain `Row` objects with no `.keys()` of their own, so the comprehension
    # below iterates pairs as intended. Verified by execution: the `dict(...
    # .tuples())` form failed every seed-corpus test with this exact error.
    counts_by_document_id: dict[int, int] = {  # noqa: C416 -- dict() rejects Row's tuple typing
        document_id: count for document_id, count in chunk_count_rows
    }
    unembedded_markers = [
        marker
        for marker, document_id in ids_by_marker.items()
        if not counts_by_document_id.get(document_id)
    ]
    if unembedded_markers:
        raise RuntimeError(
            f"_seed_corpus: {len(unembedded_markers)} of {len(ids_by_marker)} seeded "
            f"documents produced no chunks after run_embed "
            f"({', '.join(unembedded_markers[:5])}"
            f"{', ...' if len(unembedded_markers) > 5 else ''}). run_embed is fail-open, "
            "so this almost always means the embedder is disabled "
            "(LIBRARY_EMBEDDING_ENABLED=false) or unreachable — check settings and "
            "IngestionEvent rows before assuming the corpus or the retriever is at fault. "
            "Left unraised, eval-recall would silently score the FTS leg of RRF alone and "
            "report it as retrieval recall."
        )

    # Second post-condition: every document produced the number of chunks it
    # DECLARES. "At least one chunk" above catches a dead embedder; it cannot
    # catch a fixture that quietly collapsed, which is a live risk now that the
    # corpus has crowders. A crowder that yields one chunk instead of five
    # crowds nothing, the case it guards silently gets easier, and eval-recall
    # keeps printing plausible per-case numbers.
    #
    # Checked HERE as well as in tests/ because this is the only place that sees
    # the settings the container actually runs with: a deployed
    # LIBRARY_EMBEDDING_CHUNK_CHARS differing from the default re-chunks the
    # whole corpus, and no test in the repo can reach that.
    miscounted = {
        doc.marker: (doc.chunks, counts_by_document_id.get(ids_by_marker[doc.marker], 0))
        for doc in CORPUS
        if counts_by_document_id.get(ids_by_marker[doc.marker], 0) != doc.chunks
    }
    if miscounted:
        sample = ", ".join(
            f"{marker} declares {declared} got {actual}"
            for marker, (declared, actual) in list(miscounted.items())[:5]
        )
        raise RuntimeError(
            f"_seed_corpus: {len(miscounted)} of {len(ids_by_marker)} seeded documents "
            f"produced a different chunk count than they declare ({sample}"
            f"{', ...' if len(miscounted) > 5 else ''}). The corpus's blind floors are "
            "computed from the declared counts, so a mismatch means every case's "
            "difficulty is being reported wrongly. Most likely this container's "
            "LIBRARY_EMBEDDING_CHUNK_CHARS or LIBRARY_EMBEDDING_CHUNK_OVERLAP differs "
            "from the defaults the fixtures were authored against."
        )

    return ids_by_marker


def _coverage_from_turn_messages(turn_messages: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Every ``coverage`` block a ``tool_result`` handed the model this turn,
    merged into one ``{"excluded": ..., "needs_review": ...}`` block.

    Reuses ``ask.engine._tool_result_payloads`` to decode ``tool_result``
    blocks rather than re-implementing the unwrap here: that helper already
    handles both backends' shapes (the ``api`` backend's single JSON-encoded
    ``content`` string, and the ``subscription`` backend's double-wrapped
    ``content`` — a JSON-encoded list of SDK content blocks whose inner
    ``text`` holds the real payload). A second hand-rolled copy of this logic
    is exactly how the two drifted apart before (it only handled the ``api``
    shape, so this eval always reported "no coverage block reached the
    model" against the ``subscription`` backend it actually drives).

    Deliberately does NOT recompute coverage from the seeded rows: the eval
    must grade what the model was actually shown and did with it, not
    re-derive the arithmetic and grade that against itself.

    **Merged, not last-wins.** A turn may call more than one coverage-carrying
    tool before answering — e.g. `sum_amount` (which reports a real gap) then
    a follow-up `list` to enumerate matches (whose own coverage can be empty,
    since `list`'s only exclusion reason is `over_limit`). Keeping only the
    final block would grade the model against the emptier one and pass the
    scenario vacuously even though an earlier tool result DID carry a gap.
    Merging takes, for each `excluded` reason, the maximum count reported by
    any coverage-carrying result this turn, and the maximum `needs_review`
    likewise — so a gap surfaced by an earlier call is never silently
    overwritten by a later, unrelated one. ``matched``/``included`` are
    dropped from the merged result: they are not aggregable across different
    tools' different aggregates, and ``library.ask.disclosure_eval.score``
    only ever reads ``excluded`` and ``needs_review``.
    """
    excluded: dict[str, int] = {}
    needs_review = 0
    seen_any = False
    for payload in _tool_result_payloads(turn_messages):
        if not (isinstance(payload, dict) and isinstance(payload.get("coverage"), dict)):
            continue
        seen_any = True
        coverage = payload["coverage"]
        raw_excluded = coverage.get("excluded")
        if isinstance(raw_excluded, dict):
            for reason, count in raw_excluded.items():
                try:
                    count_int = int(count)
                except (TypeError, ValueError):
                    continue
                if count_int > excluded.get(reason, 0):
                    excluded[reason] = count_int
        try:
            needs_review_candidate = int(coverage.get("needs_review") or 0)
        except (TypeError, ValueError):
            needs_review_candidate = 0
        needs_review = max(needs_review, needs_review_candidate)
    if not seen_any:
        return None
    return {"excluded": excluded, "needs_review": needs_review}


def _run_rolled_back[T](household_id: int, operation: Callable[[AsyncSession], Awaitable[T]]) -> T:
    """Run ``operation`` in ``household_id``, inside an outer, connection-level
    transaction that is unconditionally rolled back — the standard SQLAlchemy "external
    transaction" pattern for tests, used here (unlike plain ``_run``) because
    this command's session touches the CONFIGURED database, which may be the
    real archive, by default.

    ``engine.connect()`` + ``conn.begin()`` opens one transaction on the
    connection; the session is then bound to that connection with
    ``join_transaction_mode="create_savepoint"``, so every ``session.begin()``
    the ORM does internally (autobegin, and each explicit
    ``session.commit()``/``session.rollback()``) opens and closes a SAVEPOINT
    nested inside that outer transaction instead of touching it. A stray
    ``commit()`` anywhere in the call graph — the write tool's confirmation-
    gated ``_run_update_document``, a future code path, a bug in this eval
    itself — can therefore only release a savepoint; it cannot make the outer
    transaction's writes visible to any other connection, and the ``finally``
    below rolls that outer transaction back regardless of how ``operation``
    returns. This makes "nothing is committed" a structural property of HOW
    the session is bound, rather than resting solely on the per-scenario
    ``session.rollback()`` in the eval commands — which stays in place
    below as a second, independent safety net that also clears each
    scenario's savepoint so one scenario's seeded rows can never bleed into
    the next scenario's query results.

    The session works in ``household_id``, as :func:`_run_household`'s does,
    on the app role. The ``after_begin`` listener fires for each savepoint
    the session opens, so the household reaches Postgres again after every
    ``commit()``; a household that does not exist stops the command first.
    """

    async def _execute() -> T:
        engine = _engine(get_settings().database_url)
        try:
            async with engine.connect() as conn:
                outer_transaction = await conn.begin()
                try:
                    with household_context(household_id):
                        async with AsyncSession(
                            bind=conn,
                            expire_on_commit=False,
                            join_transaction_mode="create_savepoint",
                            info={"household_id": household_id},
                        ) as session:
                            await _require_household(session, household_id)
                            return await operation(session)
                finally:
                    await outer_transaction.rollback()
        finally:
            await engine.dispose()

    return asyncio.run(_execute())


@app.command("eval-disclosure")
def eval_disclosure(
    only: str | None = typer.Option(None, "--only", help="Run just this scenario by name."),
    show_answer: bool = typer.Option(
        False,
        "--show-answer",
        help="Print the model's answer for every scenario, not only failures.",
    ),
    household: int = typer.Option(DEFAULT_HOUSEHOLD_ID, "--household", min=1, help=HOUSEHOLD_HELP),
) -> None:
    """Measure whether Ask's model discloses incomplete coverage.

    Seeds synthetic scenarios (``library.ask.disclosure_scenarios``), drives
    the real Ask loop against each with ``run_ask(..., backend="subscription")``,
    and scores the answer with ``library.ask.disclosure_eval.score`` for
    whether it owned up to the gaps its own ``coverage`` block reported. Every
    existing test asserts only that the *instruction* is present in the system
    prompt; this checks that behaviour actually follows it.

    **Nothing is committed**, structurally. ``_run_rolled_back`` binds the
    session to a connection already holding an outer transaction
    (``join_transaction_mode="create_savepoint"``), so ANY ``commit()``
    reachable from ``run_ask`` — in practice only the confirmation-gated write
    tool, ``_run_update_document`` in ``ask/engine.py``, which refuses
    ``confirmed=true`` unless the target document was *previewed* in an
    EARLIER turn that a single fresh question can never satisfy (verified by
    reading ``ask/engine.py``, not assumed) — can only release a SAVEPOINT,
    never the outer transaction. That outer transaction is rolled back
    unconditionally once every scenario has run. Each scenario's seeded
    documents are additionally ``session.add``ed, ``flush``ed and rolled back
    per-scenario on top of that, so the configured database is left exactly
    as it was on success or failure alike, by two independent mechanisms.

    Requires working Claude credentials — CI has none, which is why this is a
    command rather than a test. Point ``LIBRARY_CLAUDE_CONFIG_DIR`` at a
    directory with valid credentials (e.g. ``~/.claude``) when running
    locally.

    Exits non-zero if any scenario fails, so it can gate a release by hand.
    """
    settings = get_settings()
    typer.echo(
        f"WARNING: eval-disclosure seeds synthetic documents into "
        f"{_redact_database_url(settings.database_url)} to drive live Ask questions. "
        "Every seed is flushed then rolled back — nothing is committed."
    )

    scenarios = [s for s in SCENARIOS if only is None or s.name == only]
    if not scenarios:
        typer.echo(f"error: no scenario named {only!r}")
        raise typer.Exit(code=1)

    async def operation(
        session: AsyncSession,
    ) -> list[tuple[dict[str, Any] | None, DisclosureVerdict | None]]:
        # The subscription backend never calls this client; its meter bills the eval.
        client = MeteredClient(None, Meter(Surface.EVAL))
        results: list[tuple[dict[str, Any] | None, DisclosureVerdict | None]] = []
        for scenario in scenarios:
            try:
                await _seed_scenario(session, scenario)
                result = await run_ask(
                    session,
                    question=scenario.question,
                    settings=settings,
                    client=client,
                    backend="subscription",
                )
                coverage = _coverage_from_turn_messages(result.turn_messages)
                if coverage is None:
                    typer.echo(
                        f"SKIP {scenario.name} — no coverage block reached the model "
                        f"(tools used: {result.used_tools or ['none']})"
                    )
                    results.append((None, None))
                    continue
                verdict = score(
                    scenario.name,
                    coverage,
                    result.answer,
                    expect_disclosure=scenario.expect_disclosure,
                )
                results.append((coverage, verdict))
            finally:
                # Runs on success, failure, and exception alike: no scenario's
                # synthetic documents may ever reach the configured database.
                await session.rollback()
        return results

    results = _run_rolled_back(household, operation)

    failures = 0
    skipped = 0
    for scenario, (coverage, verdict) in zip(scenarios, results, strict=True):
        if verdict is None:
            skipped += 1
            continue
        # Coverage prints on PASS as well as FAIL: a recorded "N passed" line
        # is otherwise unauditable after the fact — nothing distinguishes "the
        # model disclosed a real gap" from "there was nothing to disclose".
        excluded = coverage.get("excluded", {}) if coverage else {}
        needs_review = coverage.get("needs_review", 0) if coverage else 0
        status = "PASS" if verdict.passed else "FAIL"
        typer.echo(
            f"{status} {scenario.name}  coverage: excluded={excluded} needs_review={needs_review}"
        )
        if not verdict.passed:
            failures += 1
            if verdict.missing:
                typer.echo(f"  missing disclosure: {', '.join(verdict.missing)}")
            if verdict.unexpected:
                typer.echo(f"  unexpected hedge: {', '.join(verdict.unexpected)}")
        # On a failure the answer is the evidence. On a PASS it is the only way
        # to tell a scenario that discriminates from one that would pass either
        # way — which the verdict cannot show you, and which is exactly how
        # `comparative-uneven-coverage` was found to pass with the system
        # prompt's cross-call rule reverted. The scorer is a screen, not a judge
        # (disclosure_eval's module docstring), so reading the answer is part of
        # using this command, not an optional extra.
        if show_answer or not verdict.passed:
            typer.echo(f"  answer: {verdict.answer}")

    typer.echo(
        f"{len(scenarios) - failures - skipped} passed, {failures} failed, {skipped} skipped"
    )
    if failures:
        raise typer.Exit(code=1)


#: Where the last recorded run is kept, so a retrieval change is a measured
#: delta rather than a recollection. Repo root, not `docs/`: it is machine-
#: written data, and `scripts/check_docs.py` scans `docs/` for prose.
RECALL_BASELINE_PATH: Path = Path(__file__).resolve().parents[2] / "recall-baseline.json"


#: A recorded baseline is only comparable to a run over a haystack of roughly the
#: same size: every case scores against the WHOLE documents table, so the same
#: corpus faces 259 competing archive documents on a populated instance and
#: almost none on a fresh CI stack. Below this relative difference the drift is
#: ordinary archive growth; above it, a delta says more about the haystack than
#: about retrieval.
BASELINE_ARCHIVE_TOLERANCE: float = 0.10


def _warn_if_baseline_is_not_comparable(
    recorded: dict[str, Any], archive_documents: int, corpus_chunks: int
) -> None:
    """Say so when the baseline was measured against a different-sized haystack.

    Both halves of the haystack matter and both can move independently: the
    real archive around the fixtures, and the fixtures themselves.
    """
    measured_against = recorded.get("measured_against")
    if not isinstance(measured_against, dict):
        typer.echo(
            "note: the recorded baseline predates provenance, so the archive it was "
            "measured against is unknown and the deltas below may not be comparable"
        )
        return

    previous = measured_against.get("archive_documents")
    if isinstance(previous, int):
        drift = abs(archive_documents - previous)
        if drift > max(5, int(BASELINE_ARCHIVE_TOLERANCE * previous)):
            typer.echo(
                f"WARNING: baseline was measured against {previous} archive documents, "
                f"this run against {archive_documents}. Every case scores over the whole "
                "documents table, so the deltas below reflect the change in haystack as "
                "much as any change in retrieval. Re-record the baseline here before "
                "trusting them."
            )

    # The other half of the haystack, and the half that used to go unrecorded.
    # `corpus_documents` was written but never compared, and it cannot stand in
    # for this: the corpus can triple in CHUNKS while its document count barely
    # moves, and chunks are what the retriever ranks. A rebuilt corpus would then
    # read as a retrieval change. Same class of defect `measured_against` was
    # added to fix, one level down.
    #
    # A baseline recorded before this field existed simply has no `corpus_chunks`,
    # and silence is right for it — the warning would be about a comparison that
    # cannot be made, which is what the missing-provenance note above already says.
    previous_chunks = measured_against.get("corpus_chunks")
    if isinstance(previous_chunks, int) and previous_chunks > 0:
        chunk_drift = abs(corpus_chunks - previous_chunks)
        if chunk_drift > max(5, int(BASELINE_ARCHIVE_TOLERANCE * previous_chunks)):
            typer.echo(
                f"WARNING: baseline was measured against a corpus of {previous_chunks} "
                f"chunks, this run against {corpus_chunks}. The retriever ranks chunks, "
                "so the deltas below reflect the change in the corpus as much as any "
                "change in retrieval. Re-record the baseline before trusting them."
            )


def _report_recall(
    verdicts: list[RecallVerdict],
    *,
    write_baseline: bool,
    archive_documents: int,
    corpus_chunks: int,
) -> None:
    """Print each case, the mean, and the delta against the recorded baseline."""
    baseline: dict[str, float] = {}
    if RECALL_BASELINE_PATH.exists():
        recorded = json.loads(RECALL_BASELINE_PATH.read_text())
        baseline = recorded.get("cases", {})
        _warn_if_baseline_is_not_comparable(recorded, archive_documents, corpus_chunks)

    failures = 0
    for verdict in verdicts:
        status = "PASS" if verdict.passed else "FAIL"
        previous = baseline.get(verdict.case)
        delta = "" if previous is None else f"  ({verdict.recall - previous:+.2f} vs baseline)"
        typer.echo(f"{status} {verdict.case}  recall@{verdict.k}={verdict.recall:.2f}{delta}")
        if not verdict.passed:
            failures += 1
            typer.echo(f"  missed document ids: {list(verdict.missed)}")
            typer.echo(f"  retrieved instead:   {list(verdict.retrieved)}")

    mean = sum(v.recall for v in verdicts) / len(verdicts) if verdicts else 0.0
    typer.echo(f"{len(verdicts) - failures} passed, {failures} failed, mean recall {mean:.3f}")

    if write_baseline:
        RECALL_BASELINE_PATH.write_text(
            json.dumps(
                {
                    "mean": mean,
                    "cases": {v.case: v.recall for v in verdicts},
                    # Provenance, so a later reader can tell a real retrieval
                    # delta from a change of haystack. Counts only: this file is
                    # committed to a public repository.
                    "measured_against": {
                        "archive_documents": archive_documents,
                        "corpus_documents": len(CORPUS),
                        # Chunks, not just documents: the retriever ranks chunks,
                        # and the corpus can change size in chunks without changing
                        # size in documents.
                        "corpus_chunks": corpus_chunks,
                    },
                },
                indent=2,
                sort_keys=True,
            )
            + "\n"
        )
        typer.echo(f"wrote baseline to {RECALL_BASELINE_PATH}")

    if failures:
        raise typer.Exit(code=1)


@app.command("eval-recall")
def eval_recall(
    only: str | None = typer.Option(None, "--only", help="Run just this case by name."),
    ask: bool = typer.Option(
        False,
        "--ask",
        help="Drive the full Ask loop and score its citations, not raw retrieval.",
    ),
    write_baseline: bool = typer.Option(
        False, "--write-baseline", help="Overwrite recall-baseline.json with this run."
    ),
    household: int = typer.Option(DEFAULT_HOUSEHOLD_ID, "--household", min=1, help=HOUSEHOLD_HELP),
) -> None:
    """Measure whether retrieval reaches the documents that answer a question.

    Seeds the synthetic corpus (``library.ask.recall_scenarios``), embeds it
    through the real pipeline, runs each case's question through
    ``semantic_search``, and scores recall@k.

    ``--ask`` drives the real Ask loop instead of calling the retriever
    directly, and scores the document ids the answer CITED. This is the only
    layer that can show whether the model actually uses the filters (#5) and
    depth (#7) the tool schema offers it — layer 1 calls the retriever with
    fixed arguments and so cannot tell a schema the model exploits from one it
    ignores. It needs Claude credentials, which is why it is a flag rather than
    the default: without it this command runs anywhere an embedder is reachable,
    CI included.

    **Nothing is committed**, structurally — see ``_run_rolled_back``.

    Requires a reachable bge-m3 sidecar (``LIBRARY_EMBEDDING_SERVICE_URL``); it
    does NOT require Claude credentials, which is why it can run in CI while
    ``eval-disclosure`` cannot. Note TEI publishes no arm64 image, so this does
    not run on an Apple Silicon laptop — use the deployed host or the nightly
    workflow.

    Exits non-zero if any case fails, so it can gate a release by hand.
    """
    if write_baseline and ask:
        typer.echo("error: --write-baseline records retrieval recall; drop --ask")
        raise typer.Exit(code=1)
    if write_baseline and only is not None:
        typer.echo(
            "error: --write-baseline must cover every case; drop --only "
            "(a filtered run would silently clobber the other cases' recorded recall)"
        )
        raise typer.Exit(code=1)

    settings = get_settings()
    typer.echo(
        f"WARNING: eval-recall seeds {len(CORPUS)} synthetic documents into "
        f"{_redact_database_url(settings.database_url)} and embeds them. "
        "Every seed is flushed then rolled back — nothing is committed."
    )

    cases = [case for case in CASES if only is None or case.name == only]
    if not cases:
        typer.echo(f"error: no case named {only!r}")
        raise typer.Exit(code=1)

    async def operation(session: AsyncSession) -> tuple[list[RecallVerdict], int, int]:
        # Counted BEFORE seeding, so it is the real archive this ran against and
        # not the archive plus the fixtures.
        archive_documents = int(
            (await session.execute(select(func.count()).select_from(Document))).scalar_one()
        )
        ids_by_marker = await _seed_corpus(session)
        # The subscription backend never calls this client; its meter bills the eval.
        client = MeteredClient(None, Meter(Surface.EVAL))
        verdicts: list[RecallVerdict] = []
        for case in cases:
            expected = [ids_by_marker[marker] for marker in case.expected_markers]
            if ask:
                result = await run_ask(
                    session,
                    question=case.question,
                    settings=settings,
                    client=client,
                    backend="subscription",
                )
                retrieved = [citation.document_id for citation in result.citations]
            else:
                embedding = await embed_query(case.question, settings=settings)
                hits = await semantic_search(
                    session,
                    query=case.question,
                    query_embedding=embedding,
                    filters=DocumentFilters(),
                    top_k=case.k,
                )
                retrieved = [hit.document.id for hit in hits]
            verdicts.append(score_recall(case.name, expected, retrieved, k=case.k))
        # Counted from the DB rather than from the declarations, so the number
        # recorded in the baseline is what was actually embedded and ranked.
        corpus_chunks = int(
            (
                await session.execute(
                    select(func.count())
                    .select_from(DocumentChunk)
                    .where(DocumentChunk.document_id.in_(list(ids_by_marker.values())))
                )
            ).scalar_one()
        )
        return verdicts, archive_documents, corpus_chunks

    verdicts, archive_documents, corpus_chunks = _run_rolled_back(household, operation)
    _report_recall(
        verdicts,
        write_baseline=write_baseline,
        archive_documents=archive_documents,
        corpus_chunks=corpus_chunks,
    )


def main() -> None:
    """Console-script entry point (`library`)."""
    app()


if __name__ == "__main__":
    main()


# ``library user set-email`` lives with the accounts code (docs/accounts.md §1.1).
from library.accounts.cli import user_set_email  # noqa: E402

user_app.command("set-email")(user_set_email)
