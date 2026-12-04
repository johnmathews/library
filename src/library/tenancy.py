"""The household that a request or job works in, and how it reaches Postgres.

Row-level security reads the household from the Postgres setting
``app.household_id``. It is set with ``set_config(..., true)``, so it lasts
only until the transaction ends: a commit clears it, and the same pooled
connection then reads it back as ``''``. Two things set it again:

* :func:`_set_household_for_transaction`, an ``after_begin`` listener on every
  ORM ``Session``. At the start of each transaction it uses the session's own
  household (``session.info["household_id"]``), else :data:`current_household`,
  else nothing. A session marked ``session.info["system"]`` is left alone.
* :func:`apply_household`, for a household that becomes known while a
  transaction is already open. The listener has run by then, so this sets
  the value in that transaction too. A request's session is in exactly this
  state: ``current_user`` has already queried through it.

A plain ``Connection`` used without a ``Session`` gets no listener and sees no
household.

:data:`current_household` is a context variable, so it follows the request
or job into every task it starts and every session it opens. It must be set
from ``async`` code: FastAPI runs a sync dependency in a worker thread with a
copy of the context, and whatever that copy is given is lost when the
dependency returns (``tests/test_tenancy_context.py``).

Every ``household_id`` column defaults, in the database, to the household the
transaction works in (``app_household_id()``, migration 0082), the Core link
tables included, because the ORM writes a link row with its two references and
nothing else. With no household set the default is ``NULL`` and the row is
refused: nothing is filed into household 1 for want of a household.
"""

import logging
from collections.abc import AsyncIterator, Iterable, Iterator, Sequence
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar

from sqlalchemy import Connection, event, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import (
    ORMExecuteState,
    Session,
    SessionTransaction,
    SessionTransactionOrigin,
    class_mapper,
)
from sqlalchemy.sql.base import ExecutableOption

from library.db import get_sessionmaker, get_system_engine, get_system_sessionmaker

#: The household the current request or job works in; ``None`` when there is none.
current_household: ContextVar[int | None] = ContextVar("current_household", default=None)

#: The Postgres setting the household travels in. ``CAST``, not ``::text``:
#: ``text()`` leaves a ``:param::type`` unbound.
_SET_HOUSEHOLD = text("SELECT set_config('app.household_id', CAST(:h AS text), true)")


class NoHouseholdError(RuntimeError):
    """Work that needs a household found none set."""


class HouseholdErasingError(RuntimeError):
    """Work asked for in a household that is being erased (``households.erasing_at`` is set).

    Raised before anything is written: by a job about to start in it, and by
    adding a member to it. Never on the transient allowlist: the household is
    not coming back.
    """

    def __init__(self, household_id: int) -> None:
        super().__init__(
            f"household {household_id} is being erased, so nothing new can be done in it"
        )
        self.household_id = household_id


#: ``session.info`` key: the household of the :func:`transaction_in_household`
#: block the session is in, if any. It outranks the session's own household,
#: so a savepoint begun inside the block (``after_begin`` fires for it too)
#: hands Postgres the block's household, not the session's.
_IN_BLOCK = "tenancy.transaction_household"


def _session_household(session: Session | AsyncSession) -> int | None:
    """The household ``session`` hands Postgres now.

    The :func:`transaction_in_household` block's, else the session's own, else
    the context's. A system session has no household of its own (row-level
    security does not bind it), so it takes the context's: inside
    :func:`household_context`, the rows it writes without a ``household_id``
    take that household through the column's database default.
    """
    block: int | None = session.info.get(_IN_BLOCK)
    if block is not None:
        return block
    household_id: int | None = session.info.get("household_id")
    return household_id if household_id is not None else current_household.get()


#: ``session.info`` key: the household setting this session last gave the open
#: transaction (``""`` for none). Dropped when the transaction or a savepoint
#: ends, because rolling either back undoes the setting. Kept when one of the
#: subtransactions SQLAlchemy opens inside every flush ends: those are no
#: savepoint, and leave the setting as it was.
_SET_IN_TRANSACTION = "tenancy.household_setting"


def _hand_household(session: Session, connection: Connection) -> None:
    """Give the open transaction the session's household, unless it has it already."""
    household_id = _session_household(session)
    wanted = "" if household_id is None else str(household_id)
    if session.info.get(_SET_IN_TRANSACTION) == wanted:
        return
    connection.execute(_SET_HOUSEHOLD, {"h": wanted})
    session.info[_SET_IN_TRANSACTION] = wanted


@event.listens_for(Session, "after_begin")
def _set_household_for_transaction(
    session: Session, transaction: SessionTransaction, connection: Connection
) -> None:
    """Hand the session's household to Postgres for the transaction just begun."""
    session.info.pop(_SET_IN_TRANSACTION, None)
    if _session_household(session) is not None:
        _hand_household(session, connection)


@event.listens_for(Session, "before_flush")
def _set_household_before_flush(session: Session, *_: object) -> None:
    """Follow the context in a session with no household of its own.

    The household the rows of this flush take, through the database default,
    is the one the context names now, as when the session began only if the
    context has not changed since: a system session inside
    :func:`household_context`, say. A session with its own household
    (``session.info["household_id"]``) keeps it.
    """
    if session.info.get("household_id") is None and session.in_transaction():
        _hand_household(session, session.connection())


@event.listens_for(Session, "do_orm_execute")
def _set_household_before_insert(state: ORMExecuteState) -> None:
    """As :func:`_set_household_before_flush`, for an ``INSERT`` run through the session."""
    session = state.session
    if state.is_insert and session.info.get("household_id") is None:
        _hand_household(session, session.connection())


@event.listens_for(Session, "after_transaction_end")
def _forget_household_setting(session: Session, transaction: SessionTransaction) -> None:
    if transaction.origin is not SessionTransactionOrigin.SUBTRANSACTION:
        session.info.pop(_SET_IN_TRANSACTION, None)


async def apply_household(session: AsyncSession, household_id: int) -> None:
    """Make ``session`` and the current context work in ``household_id``.

    Sets ``session.info`` (for this session's later transactions),
    :data:`current_household` (for other sessions opened from this context,
    and for new rows' ``household_id``), and, when ``session`` already has a
    transaction open, the Postgres setting inside it.

    The context variable is set and not reset: call this where the context
    ends with the work, as a request's own task does. For a block of work
    inside a longer one, use :func:`household_session`.
    """
    if session.info.get("system"):
        raise ValueError("a system session works across households and takes none")
    session.info["household_id"] = household_id
    current_household.set(household_id)
    if session.in_transaction():
        await session.execute(_SET_HOUSEHOLD, {"h": str(household_id)})


@contextmanager
def household_context(household_id: int | None) -> Iterator[None]:
    """Work in ``household_id`` for the block, without opening a session.

    Sets :data:`current_household` and restores it after, so every session
    opened inside takes the household, through the ``after_begin`` listener,
    and so does every row written there. A job wraps its whole body in this.
    """
    token = current_household.set(household_id)
    try:
        yield
    finally:
        current_household.reset(token)


#: The household the open transaction works in, as Postgres has it: ``''`` or
#: ``NULL`` for none.
_READ_HOUSEHOLD = text("SELECT current_setting('app.household_id', true)")


@asynccontextmanager
async def transaction_in_household(session: AsyncSession, household_id: int) -> AsyncIterator[None]:
    """For the block, ``session``'s open transaction works in ``household_id``; then as before.

    For the few writes that must land in a household the request is not
    working in, inside the request's own transaction so they commit or roll
    back with it: creating a household and seeding it, adding a member with
    their recipient, accepting an invite. Row-level security then checks every
    row against ``household_id``, as for any other write. Sets the Postgres
    setting (opening a transaction if none is open) and
    :data:`current_household`, flushes before leaving, and puts both back.
    ``session.info`` names the block's household while it runs, so a
    savepoint begun inside it keeps the block's household; afterwards the
    session's later transactions work where they did. A system session gets
    the setting too, for the block:
    row-level security does not apply to it, but the rows it writes there
    without a ``household_id`` take their household from the setting, through
    the column's database default.

    When the block raises, the setting is left as the block had it: the
    caller rolls the transaction back, which discards it (it was set with
    ``set_config(..., true)``), and a transaction that failed in the database
    could not run the statement that puts it back anyway.
    """
    info = session.sync_session.info
    await session.connection()
    previous = (await session.execute(_READ_HOUSEHOLD)).scalar_one_or_none()
    outer_block = info.get(_IN_BLOCK)
    info[_IN_BLOCK] = household_id
    try:
        await session.execute(_SET_HOUSEHOLD, {"h": str(household_id)})
        info.pop(_SET_IN_TRANSACTION, None)
        with household_context(household_id):
            yield
            await session.flush()
    finally:
        if outer_block is None:
            info.pop(_IN_BLOCK, None)
        else:
            info[_IN_BLOCK] = outer_block
    await session.execute(_SET_HOUSEHOLD, {"h": previous or ""})
    info.pop(_SET_IN_TRANSACTION, None)


@asynccontextmanager
async def household_session(household_id: int) -> AsyncIterator[AsyncSession]:
    """A session on the app role that works in ``household_id``.

    :data:`current_household` is ``household_id`` inside the block, so rows
    written there take it as their ``household_id``, and is restored after.
    """
    with household_context(household_id):
        async with get_sessionmaker()(info={"household_id": household_id}) as session:
            yield session


@asynccontextmanager
async def no_household_session() -> AsyncIterator[AsyncSession]:
    """A session on the app role that works in no household.

    For the tables row-level security does not cover: the account tables
    (``users``, the token, signup and membership tables, ``households``) and
    Procrastinate's. The api uses it where it once used a system session
    (docs/adr/0002). :data:`current_household` is ``None`` inside the block,
    so a household table shows it no rows and refuses its writes.
    """
    with household_context(None):
        async with get_sessionmaker()() as session:
            yield session


@asynccontextmanager
async def system_session() -> AsyncIterator[AsyncSession]:
    """A session on the system role, for work across every household.

    The worker's and the CLI's only: inside the api it raises
    :class:`library.db.SystemRoleRefusedError`. Marked
    ``session.info["system"]``: it has no household of its own.
    :data:`current_household` is ``None`` inside the block, so a row written
    there must name its ``household_id`` (or be written inside
    :func:`household_context` or :func:`transaction_in_household`, whose
    household the session then hands Postgres), and is restored after.
    """
    with household_context(None):
        async with get_system_sessionmaker()(info={"system": True}) as session:
            yield session


def system_sessionmaker() -> async_sessionmaker[AsyncSession]:
    """A factory of system sessions, for code that opens sessions of its own.

    Each session is on the system role and marked ``session.info["system"]``,
    as :func:`system_session`'s is. It does not clear
    :data:`current_household`: called inside :func:`household_context`, as the
    email poll does for each message, its sessions hand that household to
    Postgres, and the rows they write without a ``household_id`` take it.
    """
    return async_sessionmaker(get_system_engine(), expire_on_commit=False, info={"system": True})


def require_household() -> int:
    """The current household; raises :class:`NoHouseholdError` when none is set."""
    household_id = current_household.get()
    if household_id is None:
        raise NoHouseholdError(
            "no household is set for this work: run it inside a request, "
            "household_session() or apply_household()"
        )
    return household_id


def household_of(session: AsyncSession | Session) -> int:
    """The household ``session`` works in, for an app query's own household predicate.

    The :func:`transaction_in_household` block's, else the session's own
    (``session.info["household_id"]``, set by :func:`apply_household`), else
    :data:`current_household`: the same order :func:`_session_household` hands
    Postgres, so an app filter and row-level security agree. With none it
    raises :class:`NoHouseholdError` rather than let a query run unfiltered.
    """
    household_id = _session_household(session)
    return household_id if household_id is not None else require_household()


#: ``pg_advisory_xact_lock(key, household)``: the two-key form, so a lock is
#: per household. ``CAST``, not ``::integer``: ``text()`` leaves a
#: ``:param::type`` unbound.
_HOUSEHOLD_LOCK = text(
    "SELECT pg_advisory_xact_lock(CAST(:key AS integer), CAST(:household_id AS integer))"
)


async def lock_in_household(
    session: AsyncSession, key: int, *, household_id: int | None = None
) -> None:
    """Take the transaction-scoped advisory lock ``(key, household_id)``.

    Work that must not interleave within one household (two merges into one
    sender, two seeds of one household) takes it, and work in another
    household is not held up. Postgres keeps the two-key locks apart from the
    one-key ones, so ``(key, h)`` never waits on a one-key lock of the same
    ``key``. Released at commit or rollback.

    ``household_id`` defaults to the session's (:func:`household_of`). Both
    ``key`` and the household must fit Postgres's ``integer``.
    """
    household = household_of(session) if household_id is None else household_id
    await session.execute(_HOUSEHOLD_LOCK, {"key": key, "household_id": household})


async def get_in_household[T](
    session: AsyncSession,
    model: type[T],
    ident: int,
    *,
    options: Sequence[ExecutableOption] = (),
    with_for_update: bool = False,
) -> T | None:
    """The ``model`` row with primary key ``ident``, if it is in the household worked in.

    App code loads a household's row by id with this, never with
    ``session.get``, which has no household filter: row-level security is
    the floor, and this is the app's own filter on top of it. Another
    household's row comes back as ``None``, exactly like an id no row has,
    so a route's 404 does not tell the two apart.

    The household is :func:`household_of`'s: a :func:`transaction_in_household`
    block's, else the session's own, else :data:`current_household`. With
    none it raises :class:`NoHouseholdError` rather than load unfiltered.

    Unlike ``session.get`` it always queries, even when the row is already
    in the session's identity map. ``options`` (loader options such as
    ``selectinload``) and ``with_for_update`` work as they do for
    ``session.get``.

    Raises ``TypeError`` for a model with no ``household_id`` column or a
    primary key of more than one column: calling it on one is a mistake in
    the caller, not a row to miss.
    """
    mapper = class_mapper(model)
    household_column = mapper.columns.get("household_id")
    if household_column is None:
        raise TypeError(f"{model.__name__} has no household_id column")
    if len(mapper.primary_key) != 1:
        raise TypeError(f"{model.__name__} has a composite primary key; load it with a query")
    household_id = household_of(session)
    statement = (
        select(model)
        .where(mapper.primary_key[0] == ident, household_column == household_id)
        .options(*options)
    )
    if with_for_update:
        statement = statement.with_for_update()
    result = await session.execute(statement)
    return result.scalar_one_or_none()


class HouseholdLogFilter(logging.Filter):
    """Adds ``household_id`` to each log record: the current household, or ``-``."""

    def filter(self, record: logging.LogRecord) -> bool:
        if not hasattr(record, "household_id"):
            household_id = current_household.get()
            record.household_id = "-" if household_id is None else household_id
        return True


def install_household_log_filter(handlers: Iterable[logging.Handler]) -> None:
    """Add a :class:`HouseholdLogFilter` to each handler that has none yet.

    On the handler, not a logger: a logger's filters do not see records
    that propagate up from its children.
    """
    for handler in handlers:
        if not any(isinstance(existing, HouseholdLogFilter) for existing in handler.filters):
            handler.addFilter(HouseholdLogFilter())
