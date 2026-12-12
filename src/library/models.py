"""SQLAlchemy 2.0 declarative models for the Library backend.

Design notes
------------
- Lifecycle/source/language fields use ``sa.Enum(..., native_enum=False)``:
  plain ``VARCHAR`` columns with a CHECK constraint instead of Postgres enum
  types. Adding a value is then an ordinary migration (drop/recreate the
  check) rather than ``ALTER TYPE``, and values stay readable in psql.
- Full-text search uses two STORED generated tsvector columns (Dutch and
  English configs) over title + summary + coalesce(pages_markdown, ocr_text)
  + topics, each with a GIN index. Stemming differs per language, so one
  column cannot serve both. The body term prefers the vision "understood
  layer" (``pages_markdown``, the concatenated per-page markdown) and falls
  back to raw ``ocr_text`` — mirroring the embed/Ask retrieval paths — so
  image PDFs are findable by body text OCR never captured.
- ``documents.deleted_at`` implements soft delete; ``ingestion_events`` is an
  append-only audit trail.
"""

import enum
from collections.abc import Mapping
from datetime import date, datetime
from decimal import Decimal
from types import MappingProxyType
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    CHAR,
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    Computed,
    Date,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    Index,
    Integer,
    MetaData,
    Numeric,
    String,
    Table,
    Text,
    UniqueConstraint,
    column,
    func,
    table,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

# Dimensionality of the bge-m3 embeddings stored in ``document_chunks``.
EMBEDDING_DIM: int = 1024

NAMING_CONVENTION: dict[str, str] = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

# Expression shared by both generated FTS columns, parameterised on the
# Postgres text-search config ('dutch' / 'english').
# Accent-folded: `public.immutable_unaccent` wraps the concatenated source so
# `Škoda` and `Skoda` produce the SAME lexeme. `library.search` folds the query
# side identically — index-side folding alone would just move the mismatch.
#
# The function is defined by migration 0039 (`unaccent()` itself is STABLE, not
# IMMUTABLE, so it cannot appear in a generated column). It is fully
# schema-qualified so `search_path` cannot change what this expression means.
#
# This string must stay in step with the expression the migrations actually
# applied — they are two copies by necessity, since a migration must be frozen
# at the schema it shipped and so cannot import this constant. The drift is
# caught by `test_fts_expression_matches_the_generated_columns`, which reads the
# definition back out of the live database rather than comparing code to code.
FTS_EXPRESSION: str = (
    "to_tsvector('{config}', public.immutable_unaccent(coalesce(title, '') || ' ' "
    "|| coalesce(summary, '') || ' ' || coalesce(pages_markdown, ocr_text, '') || ' ' "
    "|| coalesce(topics::text, '')))"
)


class DocumentStatus(enum.StrEnum):
    """Processing lifecycle of a document."""

    RECEIVED = "received"
    OCR = "ocr"
    EXTRACT = "extract"
    MARKDOWN = "markdown"
    EMBED = "embed"
    INDEXED = "indexed"
    FAILED = "failed"


class DocumentSource(enum.StrEnum):
    """Channel through which a document entered the system."""

    UPLOAD = "upload"
    CONSUME = "consume"
    EMAIL = "email"
    API = "api"
    MCP = "mcp"
    IMPORT = "import"
    NOTE = "note"


class DocumentLanguage(enum.StrEnum):
    """Detected language of a document's text."""

    NLD = "nld"
    ENG = "eng"
    MIXED = "mixed"
    UNKNOWN = "unknown"


class ReviewStatus(enum.StrEnum):
    """Trust state of a document's extracted metadata."""

    VERIFIED = "verified"
    NEEDS_REVIEW = "needs_review"
    UNREVIEWED = "unreviewed"


class AmountKind(enum.StrEnum):
    """What a document's ``amount_total`` actually is.

    ``amount_total`` is always a magnitude. The sign of a document's
    contribution to a spending total is a property of what the number
    *means*, so it is carried here and nowhere else — see ``AMOUNT_SIGN``.
    The non-contributing values exist so that a coverage ceiling, an opening
    balance, a quote or a nil-return confirmation can be recorded faithfully
    without contaminating a total.
    """

    PAYMENT_DUE = "payment_due"
    PAYMENT_MADE = "payment_made"
    ASSESSMENT = "assessment"
    REFUND = "refund"
    COVERAGE_LIMIT = "coverage_limit"
    BALANCE = "balance"
    ESTIMATE = "estimate"
    NONE = "none"


#: How each contributing kind enters a spending total. A kind absent from this
#: map never enters one, so "summable" and "signed" are the same predicate and
#: cannot drift apart. A refund is the only negative: money returned, or an
#: amount owed cancelled.
AMOUNT_SIGN: Mapping[AmountKind, int] = MappingProxyType(
    {
        AmountKind.PAYMENT_DUE: 1,
        AmountKind.PAYMENT_MADE: 1,
        AmountKind.ASSESSMENT: 1,
        AmountKind.REFUND: -1,
    }
)

SUMMABLE_AMOUNT_KINDS: frozenset[AmountKind] = frozenset(AMOUNT_SIGN)


#: The ``spend_facts`` view (migration 0035, recreated by 0041, 0042 and 0051) as a
#: composable selectable.
#:
#: A lightweight ``table()`` rather than a ``Table`` on ``Base.metadata``,
#: deliberately: this is a **view**, and putting it in the metadata would offer
#: it to ``create_all``/``drop_all`` and to Alembic's autogenerate as though it
#: were a table the ORM owns. The latest migration that creates it (0051) is the
#: one definition of its shape.
#:
#: The view's other readers — ``library.charts.query``, ``library.charts.footer``
#: and ``library.api.facets`` — reach it through ``text()`` SQL, which is right
#: for them: they build whole statements and need none of SQLAlchemy's
#: composition. ``structured_query.sum_amount`` is the opposite case: it has to
#: AND the view against ``search.filter_conditions``, a list of ORM expressions
#: over ``Document`` covering every field of ``DocumentFilters``. A text query
#: cannot compose with those, so the alternative is a second, hand-written copy
#: of the whole filter vocabulary in SQL — the kind of second copy this repo
#: deletes rather than tests.
#:
#: Only the columns a caller actually reads are declared; a ``table()`` need not
#: be exhaustive, and an undeclared column is a clear ``AttributeError`` rather
#: than a wrong result.
spend_facts = table(
    "spend_facts",
    column("document_id", BigInteger),
    column("line_id", BigInteger),
    column("payment_id", BigInteger),
    column("is_canonical", Boolean),
    column("sender_id", Integer),
    column("date", Date),
    column("amount", Numeric(14, 2)),
    column("currency", String),
    # Written by 0033 as `sa.Enum(..., native_enum=False)`, i.e. a VARCHAR with
    # a CHECK — so it compares against `AmountKind`'s *values*, not the enum.
    column("amount_kind", String),
    # The row's merged facet labels: a line's own over its document's, and on
    # the canonical row over its twins' document labels (0041).
    column("labels", JSONB),
    # The document's place in its payment's twin order (0042): line-bearing
    # first, then `payment_made`, then the lowest id. The same on every row of
    # a document, and 1 exactly where `is_canonical`.
    column("twin_rank", BigInteger),
)


class SpendLineOrigin(enum.StrEnum):
    """Where a line came from. Only ``MANUAL`` is produced today; extraction
    proposing lines is deferred (spec §14, open question 3)."""

    EXTRACTED = "extracted"
    MANUAL = "manual"


class EmailTokenState(enum.StrEnum):
    """A household's mail-in token (``HouseholdEmailToken``): its address now, or the old one.

    ``grace`` is a rotated-out token that still routes mail until its
    ``grace_until``.
    """

    ACTIVE = "active"
    GRACE = "grace"


class HeldEmailStatus(enum.StrEnum):
    """Lifecycle of a held email (see ``HeldEmail``).

    An email the poller declined to auto-file lands as ``held``; the owner
    either ingests it (``ingested``) or dismisses it (``dismissed``). Resolved
    rows are kept as an audit trail rather than deleted.
    """

    HELD = "held"
    INGESTED = "ingested"
    DISMISSED = "dismissed"


class Grain(enum.StrEnum):
    """The time bucket a chart's x-axis uses (spec §9.2)."""

    WEEK = "week"
    MONTH = "month"
    QUARTER = "quarter"
    YEAR = "year"


class Base(DeclarativeBase):
    """Declarative base with deterministic constraint names for Alembic."""

    metadata = MetaData(naming_convention=NAMING_CONVENTION)


# ----------------------------------------------------------------- Households
#
# A household owns its documents and everything hung off them (migration 0046).
# Each table in ``TENANT_TABLES`` carries ``household_id``. A row written
# without one takes the household of the transaction, through the database
# default (:data:`HOUSEHOLD_DEFAULT`), and with none set it is refused.
#
# None of these columns has an ORM relationship to ``Household``, on purpose.
# A relationship would let the ORM write ``household_id`` itself (and null it
# when the related object is cleared). The plain foreign key to ``households``
# here adds no path between two mapped tables that already have a
# relationship, so no existing relationship becomes ambiguous.
#
# References between two household tables are composite (migration 0047, see
# ``_household_key``), so ``household_id`` is part of every such foreign key.
# Each relationship over one is pinned: ``foreign_keys`` names the reference
# column alone and ``primaryjoin`` adds household equality. The ORM then
# writes only the reference column, so clearing ``Document.sender`` sets
# ``sender_id`` to NULL and leaves ``household_id``; unpinned, it would null
# ``household_id`` too. A link row the ORM inserts for ``Document.tags``,
# ``projects`` or ``matters`` carries the two references and takes
# ``household_id`` from the database default, the transaction's household,
# which is the document's: row-level security lets a session write only in
# the household it works in. ``tests/test_tenancy_schema.py`` checks every
# such relationship.

#: The database default of every ``household_id`` (migration 0082): the
#: household the transaction works in, as ``library.tenancy`` hands it to
#: Postgres, or ``NULL``, which ``NOT NULL`` refuses. Never household 1.
HOUSEHOLD_DEFAULT = text("app_household_id()")

#: Every table that holds a household's data: each has ``household_id NOT NULL``
#: referencing ``households``. These are the tables row-level security is to cover.
#: ``tests/test_migrations.py`` checks this set against the database both ways.
#: ``household_memberships``, ``api_tokens.household_id`` and
#: ``oauth_grants.household_id`` are deliberately not in it: they say which
#: household a user or a credential belongs to, and are read across households.
TENANT_TABLES: frozenset[str] = frozenset(
    {
        "documents",
        "document_chunks",
        "document_pages",
        "document_comments",
        "ingestion_events",
        "note_versions",
        "document_tags",
        "document_projects",
        "document_matters",
        "document_labels",
        "spend_lines",
        "line_labels",
        "payment_overrides",
        "facet_value_suggestions",
        "senders",
        "recipients",
        "kinds",
        "tags",
        "projects",
        "matters",
        "facets",
        "facet_values",
        "facet_value_aliases",
        "charts",
        "held_emails",
        "email_selection_traces",
        "ask_threads",
        "ask_turns",
        "saved_views",
        "household_settings",
        "household_invites",
        "household_exports",
        "household_pdf_passwords",
        "household_email_tokens",
        "household_email_senders",
    }
)


class HouseholdRole(enum.StrEnum):
    """A member's role in one household (``household_memberships.role``).

    Ordered viewer < member < admin < owner: each role can do everything the
    ones below it can (``library.auth.route_policy``).
    """

    OWNER = "owner"
    ADMIN = "admin"
    MEMBER = "member"
    VIEWER = "viewer"

    @property
    def rank(self) -> int:
        """The role's place in the order: 0 for a viewer, 3 for an owner."""
        return _HOUSEHOLD_ROLE_ORDER.index(self)

    def at_least(self, minimum: "HouseholdRole") -> bool:
        """Whether this role is ``minimum`` or above it."""
        return self.rank >= minimum.rank


#: Lowest first.
_HOUSEHOLD_ROLE_ORDER: tuple[HouseholdRole, ...] = (
    HouseholdRole.VIEWER,
    HouseholdRole.MEMBER,
    HouseholdRole.ADMIN,
    HouseholdRole.OWNER,
)


def _household_id() -> Mapped[int]:
    """``household_id`` on a tenant model: ``NOT NULL DEFAULT app_household_id()``.

    ``ON DELETE RESTRICT``. The foreign key's name comes from the naming
    convention (``fk_<table>_household_id_households``), which is the name
    0046 gives it. An insert that leaves it out gets the transaction's
    household from the database default (:data:`HOUSEHOLD_DEFAULT`), or fails
    with none set. The ORM reads the value back in the same ``INSERT``.
    """
    return mapped_column(
        BigInteger,
        ForeignKey("households.id", ondelete="RESTRICT"),
        server_default=HOUSEHOLD_DEFAULT,
    )


def _household_id_column() -> Column[int]:
    """``household_id`` on a Core link table, as ``_household_id`` on a model."""
    return Column(
        "household_id",
        BigInteger,
        ForeignKey("households.id", ondelete="RESTRICT"),
        nullable=False,
        server_default=HOUSEHOLD_DEFAULT,
    )


def _household_parent_key(table: str) -> UniqueConstraint:
    """``UNIQUE (household_id, id)``, which composite foreign keys reference by name."""
    return UniqueConstraint("household_id", "id", name=f"uq_{table}_household_id_id")


def _household_key(table: str, column: str, referred: str, ondelete: str) -> ForeignKeyConstraint:
    """``(household_id, <column>) REFERENCES <referred> (household_id, id)`` (migration 0047).

    A row can only point at a parent in its own household. ``SET NULL`` becomes
    ``SET NULL (<column>)``: a plain one would null ``household_id`` too, which
    is ``NOT NULL``. Named explicitly, as 0047 names it: the naming convention
    takes the first column, ``household_id``, so two keys from one table to
    the same parent (``payment_overrides.doc_a``/``doc_b``) would collide.

    The single-column key each one replaced is gone (migration 0082).
    """
    return ForeignKeyConstraint(
        ["household_id", column],
        [f"{referred}.household_id", f"{referred}.id"],
        name=f"fk_{table}_household_id_{column}_{referred}",
        ondelete=f"SET NULL ({column})" if ondelete == "SET NULL" else ondelete,
    )


def _household_unique(table: str, column: str) -> UniqueConstraint:
    """``UNIQUE (household_id, <column>)`` (migration 0047).

    It replaced an instance-wide unique on ``<column>``, which a later
    migration dropped: 0050 for ``documents.sha256`` and
    ``documents.paperless_id``, 0051 for ``charts.name``, and 0052 for the
    sender and recipient names, the tag, kind, project and matter slugs and
    the facet key.
    """
    return UniqueConstraint("household_id", column, name=f"uq_{table}_household_id_{column}")


class Household(Base):
    """One household: the unit that owns documents and taxonomy."""

    __tablename__ = "households"
    __table_args__ = (
        # At most one demo household (migration 0093).
        Index("uq_households_one_demo", "is_demo", unique=True, postgresql_where=text("is_demo")),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    name: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    #: When an owner asked for it to be erased (migration 0056). From then on
    #: no one works in it, and the erasure job deletes it
    #: (``library.households.erase``).
    erasing_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    #: The household's AI spend cap per calendar month, in USD (migration
    #: 0057). ``None``: ``Settings.household_monthly_ai_cap_usd``. Set by the
    #: operator (docs/llm-backends.md §9.3).
    monthly_ai_cap_usd: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    #: The household's storage quota (migration 0063): bytes of originals and
    #: documents. ``None``: ``Settings.household_storage_quota_bytes`` and
    #: ``household_document_quota``; ``0``: no limit. Set by the operator
    #: (docs/admin.md §1.1.7).
    storage_quota_bytes: Mapped[int | None] = mapped_column(BigInteger)
    document_quota: Mapped[int | None] = mapped_column(Integer)
    #: Whether Ask may run on the operator's Claude subscription here
    #: (migration 0058). Only household 1 starts with it; every other household
    #: uses the API key (``library.llm.backends.resolve_backend``). Set by the
    #: operator with ``library household subscription``.
    allow_subscription: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false")
    )
    #: The public demo's household (migration 0093): strangers' throwaway
    #: accounts are its viewers. It gets no mail-in address
    #: (``households.email_in.ensure_token``), and at most one household is it.
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    #: The household's AI spend cap per Amsterdam day, in USD (migration
    #: 0093), beside the monthly one. ``None``: no daily cap.
    daily_ai_cap_usd: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))


class HouseholdMembership(Base):
    """A user's membership of a household, with the role they hold in it."""

    __tablename__ = "household_memberships"
    __table_args__ = (
        CheckConstraint(
            "role IN ({})".format(", ".join(f"'{role.value}'" for role in HouseholdRole)),
            name="role",
        ),
    )

    household_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("households.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    role: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class HouseholdSetting(Base):
    """A household's settings. No setting columns yet; a missing row means the defaults."""

    __tablename__ = "household_settings"

    household_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("households.id", ondelete="CASCADE"), primary_key=True
    )


#: The roles an invite may carry: an owner is made by an owner, after joining.
INVITE_ROLES: tuple[HouseholdRole, ...] = (
    HouseholdRole.ADMIN,
    HouseholdRole.MEMBER,
    HouseholdRole.VIEWER,
)


class HouseholdInvite(Base):
    """An invitation to join one household with one role (migration 0055).

    The invitee holds a 256-bit random token; only its SHA-256 hex digest is
    stored. Pending while neither accepted nor revoked and before
    ``expires_at``. Row-level security hides it from every other household,
    so whoever accepts it, not yet a member, finds it through the narrow
    lookup ``household_invite_by_token`` (``library.households.invites``).
    """

    __tablename__ = "household_invites"
    __table_args__ = (
        CheckConstraint(
            "role IN ({})".format(", ".join(f"'{role.value}'" for role in INVITE_ROLES)),
            name="role",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    household_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("households.id", ondelete="RESTRICT"),
        server_default=HOUSEHOLD_DEFAULT,
        index=True,
    )
    #: Who the invite is for, lowercased. Accepting will need a verified
    #: account email equal to it once accounts have emails.
    email: Mapped[str] = mapped_column(Text)
    role: Mapped[str] = mapped_column(Text)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    invited_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    accepted_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ExportStatus(enum.StrEnum):
    """Where a household export is (``household_exports.status``)."""

    PENDING = "pending"
    RUNNING = "running"
    READY = "ready"
    FAILED = "failed"


class HouseholdPdfPassword(Base):
    """One of a household's PDF passwords, encrypted (migration 0059).

    ``ciphertext`` is the password encrypted with ``LIBRARY_SECRET_KEY``
    (``library.secret_box``); ingest tries the household's passwords in
    ``position`` order (``library.households.pdf_passwords``).
    """

    __tablename__ = "household_pdf_passwords"
    __table_args__ = (
        UniqueConstraint(
            "household_id", "position", name="uq_household_pdf_passwords_household_id"
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    household_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("households.id", ondelete="RESTRICT"),
        server_default=HOUSEHOLD_DEFAULT,
    )
    ciphertext: Mapped[str] = mapped_column(Text)
    position: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class HouseholdEmailToken(Base):
    """A household's mail-in token: the ``+tag`` of its address (migration 0061).

    ``token_hash`` is what an incoming message's tag is looked up by
    (``library.email_routing.token_hash``); ``ciphertext`` is the token
    encrypted with ``LIBRARY_SECRET_KEY``, so members can be shown their
    address again. One ``active`` token per household, and any number in
    ``grace`` until their ``grace_until`` (``library.households.email_in``).
    """

    __tablename__ = "household_email_tokens"
    __table_args__ = (
        UniqueConstraint("token_hash", name="uq_household_email_tokens_token_hash"),
        Index(
            "uq_household_email_tokens_active",
            "household_id",
            unique=True,
            postgresql_where=text("state = 'active'"),
        ),
        CheckConstraint("state IN ('active', 'grace')", name="ck_household_email_tokens_state"),
        CheckConstraint(
            "(state = 'grace') = (grace_until IS NOT NULL)",
            name="ck_household_email_tokens_grace_until",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    household_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("households.id", ondelete="RESTRICT"),
        server_default=HOUSEHOLD_DEFAULT,
    )
    token_hash: Mapped[str] = mapped_column(String(64))
    ciphertext: Mapped[str] = mapped_column(Text)
    state: Mapped[EmailTokenState] = mapped_column(
        Enum(
            EmailTokenState,
            name="email_token_state",
            native_enum=False,
            length=8,
            values_callable=lambda obj: [member.value for member in obj],
        ),
        default=EmailTokenState.ACTIVE,
    )
    grace_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class HouseholdEmailSender(Base):
    """An address a household takes mail from (migration 0061): its allowlist.

    Stored lowercased. Mail from an address not listed is held for review in
    the household as ``sender_unknown`` (``library.households.email_in``).
    """

    __tablename__ = "household_email_senders"
    __table_args__ = (
        UniqueConstraint("household_id", "address", name="uq_household_email_senders_household_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    household_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("households.id", ondelete="RESTRICT"),
        server_default=HOUSEHOLD_DEFAULT,
    )
    address: Mapped[str] = mapped_column(String(254))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class HouseholdExport(Base):
    """One export of a household into a zip file, by one of its owners (migration 0056).

    The file is under the household's own storage root
    (``storage.exports_dir``). Only the owner who asked may read or download
    it, until ``expires_at`` (``library.households.export``).
    """

    __tablename__ = "household_exports"
    __table_args__ = (
        CheckConstraint(
            "status IN ({})".format(", ".join(f"'{status.value}'" for status in ExportStatus)),
            name="status",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    household_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("households.id", ondelete="RESTRICT"),
        server_default=HOUSEHOLD_DEFAULT,
        index=True,
    )
    requested_by_user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    status: Mapped[str] = mapped_column(
        Text, default=ExportStatus.PENDING.value, server_default=text("'pending'")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    #: The kind of failure (an exception's class name): never the data.
    error: Mapped[str | None] = mapped_column(Text)


class SpendStatus(enum.StrEnum):
    """Where one model call is in the AI spend ledger (``llm_spend.status``)."""

    #: Reserved before the call: counts its estimate against the cap.
    RESERVED = "reserved"
    #: The call answered: counts its cost.
    SETTLED = "settled"
    #: The call failed before any answer, or its reservation went stale: counts nothing.
    RELEASED = "released"


class LlmBackendName(enum.StrEnum):
    """Which backend made a model call (``llm_spend.backend``)."""

    API = "api"
    SUBSCRIPTION = "subscription"


class LlmSpend(Base):
    """One model call in the AI spend ledger (migration 0057, docs/llm-backends.md §9.1).

    Written only by ``library.llm.metering``. Holds no content: no prompt,
    question, answer, title or filename. ``household_id`` has no foreign key,
    so a household's rows outlive its erasure (``households.erase``
    ``SURVIVES_ERASURE``); it is ``None`` only for the ``eval`` surface. Under
    the household policy like every household table, but not in
    ``TENANT_TABLES``, whose tables reference ``households``.
    """

    __tablename__ = "llm_spend"
    __table_args__ = (
        CheckConstraint(
            "status IN ({})".format(", ".join(f"'{status.value}'" for status in SpendStatus)),
            name="status",
        ),
        CheckConstraint(
            "backend IN ({})".format(", ".join(f"'{name.value}'" for name in LlmBackendName)),
            name="backend",
        ),
        CheckConstraint("household_id IS NOT NULL OR surface = 'eval'", name="household"),
        Index("ix_llm_spend_household_id_created_at", "household_id", "created_at"),
        Index("ix_llm_spend_surface_created_at", "surface", "created_at"),
        Index(
            "ix_llm_spend_reserved_created_at",
            "created_at",
            postgresql_where=text("status = 'reserved'"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    household_id: Mapped[int | None] = mapped_column(BigInteger)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    document_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("documents.id", ondelete="SET NULL")
    )
    surface: Mapped[str] = mapped_column(Text)
    model: Mapped[str] = mapped_column(Text)
    backend: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(
        Text, default=SpendStatus.RESERVED.value, server_default=text("'reserved'")
    )
    input_tokens: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    output_tokens: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    cache_read_tokens: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    cache_write_tokens: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    reserved_usd: Mapped[Decimal] = mapped_column(
        Numeric(12, 6), default=Decimal(0), server_default=text("0")
    )
    cost_usd: Mapped[Decimal] = mapped_column(
        Numeric(12, 6), default=Decimal(0), server_default=text("0")
    )
    #: Copied by migration 0057 from the records kept before the ledger.
    backfilled: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    #: ``cost_usd`` is the reservation's estimate, not an answer's usage: the
    #: sweep charged a reservation nobody settled, or the answer had no usage.
    estimated: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(150), unique=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    display_name: Mapped[str] = mapped_column(String(255), default="")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"))
    #: The operator flag: whoever runs the instance. Named ``is_operator`` in
    #: the code and the API; the column keeps its old name (docs/admin.md §1.1).
    is_admin: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    preferences: Mapped[dict[str, Any]] = mapped_column(
        JSONB, server_default=text("'{}'::jsonb"), default=dict
    )
    #: The account's email, stored lowercased; unique on ``lower(email)``
    #: (migration 0080, docs/accounts.md). ``NULL`` for an account made
    #: before accounts had one.
    email: Mapped[str | None] = mapped_column(String(254))
    #: When the account proved it receives mail at ``email``; ``NULL`` until then.
    email_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    terms_version: Mapped[str | None] = mapped_column(String(32))
    terms_accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    #: When the account signed itself up (migration 0081). Such an account
    #: signs in only once its email is verified, and is deleted unverified
    #: after 7 days. ``NULL`` for an account the operator made.
    signed_up_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    #: A throwaway account of the public demo, made for one visit (migration
    #: 0093). The route gate refuses it ``auth.route_policy.DEMO_DENIED``, it
    #: gets no recipient in a household it joins, and the nightly reset
    #: deletes it.
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))

    @property
    def is_operator(self) -> bool:
        """Whether this user runs the instance (``users.is_admin``).

        Not a household role, and it gives none: an operator reaches a
        household's data only through a membership, with that membership's role.
        """
        return self.is_admin

    sessions: Mapped[list["Session"]] = relationship(
        back_populates="user", cascade="all, delete-orphan", lazy="selectin"
    )
    api_tokens: Mapped[list["ApiToken"]] = relationship(
        back_populates="user", cascade="all, delete-orphan", lazy="selectin"
    )


class Session(Base):
    """A browser session; the client holds the raw token, we store its hash."""

    __tablename__ = "sessions"

    id: Mapped[int] = mapped_column(primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    #: The household this browser session is working in. Cleared, not
    #: deleted, with the household: the session is still a valid sign-in.
    active_household_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("households.id", ondelete="SET NULL")
    )

    user: Mapped[User] = relationship(back_populates="sessions")


class ApiToken(Base):
    __tablename__ = "api_tokens"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(255))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    #: The household this token was issued for. Deleted with the household:
    #: a token whose household is gone must not fall back to another one.
    household_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("households.id", ondelete="CASCADE")
    )

    user: Mapped[User] = relationship(back_populates="api_tokens")


class UserDevice(Base):
    """A browser a user has signed in on: a "known device" for login lockout.

    The browser holds the raw token in the HttpOnly ``library_device`` cookie;
    only its SHA-256 hex digest is stored. It is not a credential: it never
    signs anyone in. It only lets failed logins from that browser count in
    their own bucket, so strangers cannot lock the owner out
    (``library.auth.ratelimit``). Rows go with the user (``ON DELETE CASCADE``)
    and with ``revoke_all_credentials``.
    """

    __tablename__ = "user_devices"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    user: Mapped[User] = relationship()


# ---------------------------------------------------------------------- OAuth
#
# Library is its own OAuth 2.1 authorization server for MCP clients that cannot
# take a static bearer token (claude.ai, ChatGPT; Claude Code prefers it too).
# ``library.auth.oauth_provider`` is the only writer. Every secret a client
# holds (authorization request id, code, access/refresh token) is stored as its
# SHA-256 hex digest, exactly like ``api_tokens.token_hash``. The one exception
# is ``oauth_clients.client_secret``: the MCP SDK's client authenticator compares
# it in plaintext, so it has to be retrievable. It authenticates the client
# application only — never a user — and is useless without a user's consent.


class OAuthClient(Base):
    """A dynamically registered OAuth client (RFC 7591), e.g. one connector."""

    __tablename__ = "oauth_clients"

    client_id: Mapped[str] = mapped_column(String(255), primary_key=True)
    client_secret: Mapped[str | None] = mapped_column(String(255), nullable=True)
    client_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    # The full RFC 7591 registration (``OAuthClientInformationFull`` minus the
    # secret), so the SDK model round-trips without a column per field.
    client_info: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class OAuthGrant(Base):
    """A user's consent for one client: the thing "Connected apps" lists.

    Codes and tokens hang off the grant, so revoking it (``revoked_at``) kills
    every credential the client holds for that user in one place.
    """

    __tablename__ = "oauth_grants"
    __table_args__ = (UniqueConstraint("user_id", "client_id", name="uq_oauth_grants_user_client"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    client_id: Mapped[str] = mapped_column(
        ForeignKey("oauth_clients.client_id", ondelete="CASCADE"), index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    #: The household the user consented for, as ``api_tokens.household_id``.
    household_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("households.id", ondelete="CASCADE")
    )

    user: Mapped[User] = relationship()
    client: Mapped[OAuthClient] = relationship()


class OAuthAuthorizationRequest(Base):
    """A pending ``/authorize`` call waiting for the user on the consent page.

    ``params`` holds the SDK's ``AuthorizationParams`` (state, scopes, PKCE
    challenge, redirect_uri, resource) as JSON. ``binding_hash`` is the
    SHA-256 of the cookie ``/mcp/authorize`` set on the browser that started
    the flow; only a request carrying that cookie can read or answer this
    one. Lives 10 minutes.
    """

    __tablename__ = "oauth_authorization_requests"

    id: Mapped[int] = mapped_column(primary_key=True)
    id_hash: Mapped[str] = mapped_column(String(64), unique=True)
    binding_hash: Mapped[str] = mapped_column(String(64))
    client_id: Mapped[str] = mapped_column(
        ForeignKey("oauth_clients.client_id", ondelete="CASCADE"), index=True
    )
    params: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class OAuthAuthorizationCode(Base):
    """A single-use authorization code minted on approval. Lives 5 minutes."""

    __tablename__ = "oauth_authorization_codes"

    id: Mapped[int] = mapped_column(primary_key=True)
    code_hash: Mapped[str] = mapped_column(String(64), unique=True)
    grant_id: Mapped[int] = mapped_column(
        ForeignKey("oauth_grants.id", ondelete="CASCADE"), index=True
    )
    code_challenge: Mapped[str] = mapped_column(Text)
    redirect_uri: Mapped[str] = mapped_column(Text)
    redirect_uri_provided_explicitly: Mapped[bool] = mapped_column(Boolean)
    resource: Mapped[str | None] = mapped_column(Text, nullable=True)
    scopes: Mapped[list[str]] = mapped_column(JSONB, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class OAuthToken(Base):
    """An issued access or refresh token (hash only).

    ``family_id`` ties every token descended from one authorization code: a
    refresh rotates within the family, and presenting an already-rotated refresh
    token revokes the whole family (OAuth 2.1 §4.3.1 replay detection).
    """

    __tablename__ = "oauth_tokens"
    __table_args__ = (CheckConstraint("kind IN ('access','refresh')", name="kind"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    grant_id: Mapped[int] = mapped_column(
        ForeignKey("oauth_grants.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[str] = mapped_column(String(16))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    family_id: Mapped[str] = mapped_column(String(64), index=True)
    resource: Mapped[str | None] = mapped_column(Text, nullable=True)
    scopes: Mapped[list[str]] = mapped_column(JSONB, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    grant: Mapped[OAuthGrant] = relationship()


class SavedView(Base):
    """A named, per-user snapshot of the document-list filter/search state.

    ``filter_state`` stores the frontend's canonical URL query (the
    ``buildDocumentQuery`` output) verbatim, so applying a view is just pushing
    that query at the homepage. ``pinned`` surfaces the view as a custom
    dashboard in the sidebar; ``sort_order`` orders a user's views (and their
    pinned subset). Scoped to one user — cascade-deleted with the account.
    """

    __tablename__ = "saved_views"

    household_id: Mapped[int] = _household_id()

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(255))
    filter_state: Mapped[dict[str, Any]] = mapped_column(
        JSONB, server_default=text("'{}'::jsonb"), default=dict
    )
    pinned: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    sort_order: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    # Composite index serves both the FK lookup (user_id prefix) and the
    # per-user ordered listing.
    __table_args__ = (Index("ix_saved_views_user_id_sort_order", "user_id", "sort_order"),)


class Kind(Base):
    """Document kind (invoice, receipt, ...); seeded per household (``households.seed``)."""

    __tablename__ = "kinds"
    __table_args__ = (_household_parent_key("kinds"), _household_unique("kinds", "slug"))

    household_id: Mapped[int] = _household_id()

    id: Mapped[int] = mapped_column(primary_key=True)
    # Unique within the household (`__table_args__`), not across the instance (0052).
    slug: Mapped[str] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(String(255))
    # What the household says belongs under this kind, read by extraction when
    # it picks a kind for a document (`extraction.kinds`). Null means no hint.
    # The API caps it at `extraction.kinds.MAX_HINT_CHARS` (0097).
    hint: Mapped[str | None] = mapped_column(Text, nullable=True)


class Sender(Base):
    __tablename__ = "senders"

    household_id: Mapped[int] = _household_id()

    id: Mapped[int] = mapped_column(primary_key=True)
    # Unique within the household (`__table_args__`), not across the instance (0052).
    name: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    #: A stored colour for this sender as a chart split value (spec §10.3).
    #: NULL means "derive a palette slot from the id" — the normal state.
    colour: Mapped[str | None] = mapped_column(String(32), nullable=True)

    __table_args__ = (
        CheckConstraint("colour ~ '^#[0-9a-fA-F]{6}$'", name="colour_hex"),
        _household_parent_key("senders"),
        _household_unique("senders", "name"),
    )


class Recipient(Base):
    """Document recipient (who a document was addressed to); lookup table mirroring ``Sender``.

    Optionally linked to a :class:`User` via ``user_id`` (nullable FK, migration
    0020): creating a user auto-links a recipient named by their display name,
    and ingestion resolves a document to that recipient when the extracted name
    matches the user's username *or* display name. ``ON DELETE SET NULL`` keeps
    the recipient (and the documents addressed to it) when its user is deleted.
    A user has at most one recipient per household (migration 0053), so a user
    in two households has one in each.
    """

    __tablename__ = "recipients"
    __table_args__ = (
        _household_parent_key("recipients"),
        _household_unique("recipients", "name"),
        UniqueConstraint("household_id", "user_id", name="uq_recipients_household_id_user_id"),
    )

    household_id: Mapped[int] = _household_id()

    id: Mapped[int] = mapped_column(primary_key=True)
    # Unique within the household (`__table_args__`), not across the instance (0052).
    name: Mapped[str] = mapped_column(String(255))
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    user: Mapped["User | None"] = relationship(lazy="selectin")


class Tag(Base):
    __tablename__ = "tags"
    __table_args__ = (_household_parent_key("tags"), _household_unique("tags", "slug"))

    household_id: Mapped[int] = _household_id()

    id: Mapped[int] = mapped_column(primary_key=True)
    # Unique within the household (`__table_args__`), not across the instance (0052).
    slug: Mapped[str] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


document_tags: Table = Table(
    "document_tags",
    Base.metadata,
    _household_id_column(),
    Column("document_id", BigInteger, primary_key=True),
    Column("tag_id", Integer, primary_key=True),
    _household_key("document_tags", "document_id", "documents", "CASCADE"),
    _household_key("document_tags", "tag_id", "tags", "CASCADE"),
)


class Facet(Base):
    """A named label dimension. A document carries at most one value per facet."""

    __tablename__ = "facets"
    __table_args__ = (_household_parent_key("facets"), _household_unique("facets", "key"))

    household_id: Mapped[int] = _household_id()

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # Unique within the household (`__table_args__`), not across the instance (0052).
    key: Mapped[str] = mapped_column(String(64))
    label: Mapped[str] = mapped_column(String(255))
    ordinal: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))


class FacetValue(Base):
    """One allowed value of a facet.

    ``parent_id`` is unused at ship; it exists so a flat facet can gain a second
    level as a data change rather than a migration. The redundant
    ``UNIQUE (id, facet_id)`` is what lets label tables hold a composite foreign
    key and so cannot point at another facet's value.
    """

    __tablename__ = "facet_values"

    __table_args__ = (
        UniqueConstraint("facet_id", "key", name="facet_values_facet_key"),
        UniqueConstraint("id", "facet_id", name="facet_values_id_facet"),
        _household_parent_key("facet_values"),
        CheckConstraint("colour ~ '^#[0-9a-fA-F]{6}$'", name="colour_hex"),
        _household_key("facet_values", "facet_id", "facets", "RESTRICT"),
        _household_key("facet_values", "parent_id", "facet_values", "RESTRICT"),
    )

    household_id: Mapped[int] = _household_id()

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    facet_id: Mapped[int] = mapped_column(Integer)
    key: Mapped[str] = mapped_column(String(64))
    label: Mapped[str] = mapped_column(String(255))
    parent_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    ordinal: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    #: A stored colour for this value as a chart split value (spec §10.3).
    #: NULL means "derive a palette slot from the key" — the normal state.
    colour: Mapped[str | None] = mapped_column(String(32), nullable=True)


class FacetValueAlias(Base):
    """A surface form that resolves to a value: a plate, a marque, a misspelling."""

    __tablename__ = "facet_value_aliases"
    __table_args__ = (
        _household_key("facet_value_aliases", "facet_value_id", "facet_values", "CASCADE"),
    )

    household_id: Mapped[int] = _household_id()

    facet_value_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    alias: Mapped[str] = mapped_column(String(255), primary_key=True)


class DocumentLabel(Base):
    """One document's value for one facet. The PK enforces at-most-one."""

    __tablename__ = "document_labels"

    __table_args__ = (
        ForeignKeyConstraint(
            ["facet_value_id", "facet_id"],
            ["facet_values.id", "facet_values.facet_id"],
            name="document_labels_value_facet",
        ),
        _household_key("document_labels", "document_id", "documents", "CASCADE"),
        _household_key("document_labels", "facet_id", "facets", "RESTRICT"),
    )

    household_id: Mapped[int] = _household_id()

    document_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    facet_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    facet_value_id: Mapped[int] = mapped_column(Integer)


class SpendLine(Base):
    """One part of a document's amount, when the money divides.

    A document has either no lines at all — the common case, and the one
    ``spend_facts`` synthesises a row for — or a complete set summing to
    ``amount_total``. There is no partial state; the sum is enforced by a pair
    of deferred constraint triggers (migration 0035) rather than by application
    code, and from both sides: editing ``documents.amount_total`` out from under
    an allocation is refused just as an unbalanced line set is.
    """

    __tablename__ = "spend_lines"
    __table_args__ = (
        _household_parent_key("spend_lines"),
        _household_key("spend_lines", "document_id", "documents", "CASCADE"),
    )

    household_id: Mapped[int] = _household_id()

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    document_id: Mapped[int] = mapped_column(BigInteger, index=True)
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    origin: Mapped[SpendLineOrigin] = mapped_column(
        Enum(
            SpendLineOrigin,
            name="spend_line_origin",
            native_enum=False,
            length=16,
            # Without this SQLAlchemy persists the member *name* ("MANUAL"),
            # which the migration's `origin IN ('extracted','manual')` CHECK
            # rejects. Same treatment as every other enum column here.
            values_callable=lambda obj: [member.value for member in obj],
        ),
        default=SpendLineOrigin.MANUAL,
        server_default=SpendLineOrigin.MANUAL.value,
    )


class LineLabel(Base):
    """One line's value for one facet. Overrides the document's, if any."""

    __tablename__ = "line_labels"

    __table_args__ = (
        ForeignKeyConstraint(
            ["facet_value_id", "facet_id"],
            ["facet_values.id", "facet_values.facet_id"],
            name="line_labels_value_facet",
        ),
        _household_key("line_labels", "line_id", "spend_lines", "CASCADE"),
        _household_key("line_labels", "facet_id", "facets", "RESTRICT"),
    )

    household_id: Mapped[int] = _household_id()

    line_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    facet_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    facet_value_id: Mapped[int] = mapped_column(Integer)


class FacetValueSuggestion(Base):
    """A value the labeller wanted but the closed vocabulary does not contain.

    Queued for approval rather than created. This is the mechanism that keeps
    the vocabulary closed while still letting it grow deliberately.
    """

    __tablename__ = "facet_value_suggestions"

    __table_args__ = (
        UniqueConstraint(
            "facet_id", "document_id", "suggested_label", name="facet_value_suggestions_unique"
        ),
        _household_key("facet_value_suggestions", "facet_id", "facets", "CASCADE"),
        _household_key("facet_value_suggestions", "document_id", "documents", "CASCADE"),
    )

    household_id: Mapped[int] = _household_id()

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    facet_id: Mapped[int] = mapped_column(Integer)
    document_id: Mapped[int] = mapped_column(BigInteger)
    suggested_label: Mapped[str] = mapped_column(String(255))
    reason: Mapped[str] = mapped_column(Text)
    state: Mapped[str] = mapped_column(String(16), default="pending", server_default="pending")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Project(Base):
    """A first-class project/collection grouping documents (M2M, soft-archive)."""

    __tablename__ = "projects"
    __table_args__ = (_household_parent_key("projects"), _household_unique("projects", "slug"))

    household_id: Mapped[int] = _household_id()

    id: Mapped[int] = mapped_column(primary_key=True)
    # Unique within the household (`__table_args__`), not across the instance (0052).
    slug: Mapped[str] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(String(255))
    description: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


document_projects: Table = Table(
    "document_projects",
    Base.metadata,
    _household_id_column(),
    Column("document_id", BigInteger, primary_key=True),
    Column("project_id", Integer, primary_key=True),
    _household_key("document_projects", "document_id", "documents", "CASCADE"),
    _household_key("document_projects", "project_id", "projects", "CASCADE"),
)

Index("ix_document_projects_project_id", document_projects.c.project_id)


class Matter(Base):
    """A first-class "business matter" grouping documents by subject (M2M).

    Unlike :class:`Project` (a time-bound endeavor that is archived when it
    concludes), a matter is an evergreen life/business category — "car
    insurance", "health insurance", "subscriptions" — that a document can
    belong to any number of. Matters are user-curated (name + a short ``hint``
    that guides the LLM classifier) and auto-assigned at ingest, but stay
    hand-correctable. ``archived_at`` soft-disables a matter without deleting
    its history.
    """

    __tablename__ = "matters"
    __table_args__ = (_household_parent_key("matters"), _household_unique("matters", "slug"))

    household_id: Mapped[int] = _household_id()

    id: Mapped[int] = mapped_column(primary_key=True)
    # Unique within the household (`__table_args__`), not across the instance (0052).
    slug: Mapped[str] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(String(255))
    # Short human-written description of what belongs in this matter; fed to the
    # LLM classifier as the disambiguation hint. NULL = no hint provided.
    hint: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


document_matters: Table = Table(
    "document_matters",
    Base.metadata,
    _household_id_column(),
    Column("document_id", BigInteger, primary_key=True),
    Column("matter_id", Integer, primary_key=True),
    _household_key("document_matters", "document_id", "documents", "CASCADE"),
    _household_key("document_matters", "matter_id", "matters", "CASCADE"),
)

Index("ix_document_matters_matter_id", document_matters.c.matter_id)


def _document_child_join(child: str) -> str:
    """A pinned one-to-many join from ``Document`` to a child holding ``document_id``.

    Both sides of each pair use the same string, so they cannot drift apart.
    """
    return (
        f"and_(Document.household_id == {child}.household_id, Document.id == {child}.document_id)"
    )


_DOCUMENT_EVENTS_JOIN: str = _document_child_join("IngestionEvent")
_DOCUMENT_CHUNKS_JOIN: str = _document_child_join("DocumentChunk")
_DOCUMENT_COMMENTS_JOIN: str = _document_child_join("DocumentComment")
_DOCUMENT_PAGES_JOIN: str = _document_child_join("DocumentPage")


class Document(Base):
    __tablename__ = "documents"

    household_id: Mapped[int] = _household_id()

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    # Unique per household (``__table_args__``): two households may hold the
    # same file, each under its own storage root (migration 0050).
    sha256: Mapped[str] = mapped_column(String(64))
    mime_type: Mapped[str] = mapped_column(String(255))
    #: Bytes of the stored original (migration 0063), set when it is filed;
    #: ``None`` until ``library storage backfill-sizes`` for older documents.
    size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    status: Mapped[DocumentStatus] = mapped_column(
        Enum(
            DocumentStatus,
            name="document_status",
            native_enum=False,
            length=16,
            values_callable=lambda obj: [member.value for member in obj],
        ),
        default=DocumentStatus.RECEIVED,
        server_default=DocumentStatus.RECEIVED.value,
        index=True,
    )
    source: Mapped[DocumentSource] = mapped_column(
        Enum(
            DocumentSource,
            name="document_source",
            native_enum=False,
            length=16,
            values_callable=lambda obj: [member.value for member in obj],
        ),
    )

    title: Mapped[str | None] = mapped_column(Text)
    summary: Mapped[str | None] = mapped_column(Text)
    topics: Mapped[list[str] | None] = mapped_column(JSONB, nullable=True)
    document_date: Mapped[date | None] = mapped_column(Date, index=True)
    language: Mapped[DocumentLanguage] = mapped_column(
        Enum(
            DocumentLanguage,
            name="document_language",
            native_enum=False,
            length=8,
            values_callable=lambda obj: [member.value for member in obj],
        ),
        default=DocumentLanguage.UNKNOWN,
        server_default=DocumentLanguage.UNKNOWN.value,
    )
    amount_total: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    # What amount_total means. NULL = not yet decided; consumers treat NULL as
    # not summable, so an un-backfilled archive under-reports rather than over-.
    amount_kind: Mapped[AmountKind | None] = mapped_column(
        Enum(
            AmountKind,
            name="amount_kind",
            native_enum=False,
            length=16,
            values_callable=lambda obj: [member.value for member in obj],
        ),
        nullable=True,
    )
    # The document's own invoice / order / booking number; on a receipt, the
    # number of the invoice it settles (#296). The only evidence
    # that pairs an invoice with its receipt across an arbitrary date gap.
    reference: Mapped[str | None] = mapped_column(String(128), nullable=True)
    currency: Mapped[str | None] = mapped_column(CHAR(3))
    due_date: Mapped[date | None] = mapped_column(Date)
    expiry_date: Mapped[date | None] = mapped_column(Date)
    extra: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    review_status: Mapped[ReviewStatus] = mapped_column(
        Enum(
            ReviewStatus,
            name="review_status",
            native_enum=False,
            length=16,
            values_callable=lambda obj: [member.value for member in obj],
        ),
        default=ReviewStatus.UNREVIEWED,
        server_default=ReviewStatus.UNREVIEWED.value,
        index=True,
    )

    ocr_text: Mapped[str | None] = mapped_column(Text)
    # Concatenated ``DocumentPage.markdown`` (the vision "understood layer"),
    # denormalized onto the document so the same-row generated FTS columns can
    # index it — a generated column cannot read the child ``document_pages``
    # table. Kept in sync by the app wherever page rows are (re)written
    # (markdown/apply.py, notes_service.py); NULL when the document has no pages, in
    # which case FTS falls back to ``ocr_text``. Not the source of truth for
    # page content — ``document_pages`` is; this is a search-only mirror.
    pages_markdown: Mapped[str | None] = mapped_column(Text)
    ocr_confidence: Mapped[float | None] = mapped_column(Float)
    searchable_pdf: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false")
    )
    original_filename: Mapped[str | None] = mapped_column(String(1024))
    page_count: Mapped[int | None] = mapped_column(Integer)
    # Unique per household (``__table_args__``, migration 0050).
    paperless_id: Mapped[int | None] = mapped_column(Integer)

    uploader_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    # Composite keys with the household (``__table_args__``).
    sender_id: Mapped[int | None] = mapped_column(Integer, index=True)
    recipient_id: Mapped[int | None] = mapped_column(Integer, index=True)
    kind_id: Mapped[int | None] = mapped_column(Integer, index=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)

    search_vector_nl: Mapped[str | None] = mapped_column(
        TSVECTOR,
        Computed(FTS_EXPRESSION.format(config="dutch"), persisted=True),
    )
    search_vector_en: Mapped[str | None] = mapped_column(
        TSVECTOR,
        Computed(FTS_EXPRESSION.format(config="english"), persisted=True),
    )

    # Every relationship below except ``uploader`` crosses a composite key and
    # is pinned (see the households note at the top of the module).
    uploader: Mapped[User | None] = relationship(lazy="selectin")
    sender: Mapped[Sender | None] = relationship(
        lazy="selectin",
        primaryjoin="and_(Document.household_id == Sender.household_id, "
        "Document.sender_id == Sender.id)",
        foreign_keys="[Document.sender_id]",
    )
    recipient: Mapped[Recipient | None] = relationship(
        lazy="selectin",
        primaryjoin="and_(Document.household_id == Recipient.household_id, "
        "Document.recipient_id == Recipient.id)",
        foreign_keys="[Document.recipient_id]",
    )
    kind: Mapped[Kind | None] = relationship(
        lazy="selectin",
        primaryjoin="and_(Document.household_id == Kind.household_id, Document.kind_id == Kind.id)",
        foreign_keys="[Document.kind_id]",
    )
    tags: Mapped[list[Tag]] = relationship(
        secondary=document_tags,
        lazy="selectin",
        primaryjoin="and_(Document.household_id == document_tags.c.household_id, "
        "Document.id == document_tags.c.document_id)",
        secondaryjoin="and_(Tag.household_id == document_tags.c.household_id, "
        "Tag.id == document_tags.c.tag_id)",
        foreign_keys="[document_tags.c.document_id, document_tags.c.tag_id]",
    )
    projects: Mapped[list[Project]] = relationship(
        secondary=document_projects,
        lazy="selectin",
        primaryjoin="and_(Document.household_id == document_projects.c.household_id, "
        "Document.id == document_projects.c.document_id)",
        secondaryjoin="and_(Project.household_id == document_projects.c.household_id, "
        "Project.id == document_projects.c.project_id)",
        foreign_keys="[document_projects.c.document_id, document_projects.c.project_id]",
    )
    matters: Mapped[list[Matter]] = relationship(
        secondary=document_matters,
        lazy="selectin",
        primaryjoin="and_(Document.household_id == document_matters.c.household_id, "
        "Document.id == document_matters.c.document_id)",
        secondaryjoin="and_(Matter.household_id == document_matters.c.household_id, "
        "Matter.id == document_matters.c.matter_id)",
        foreign_keys="[document_matters.c.document_id, document_matters.c.matter_id]",
    )
    events: Mapped[list["IngestionEvent"]] = relationship(
        back_populates="document",
        cascade="all, delete-orphan",
        lazy="selectin",
        primaryjoin=_DOCUMENT_EVENTS_JOIN,
        foreign_keys="[IngestionEvent.document_id]",
    )
    # Chunks carry large embedding vectors and are never wanted on a normal
    # document load: rely on the DB-level ON DELETE CASCADE (passive_deletes)
    # and query them explicitly. ``lazy="raise"`` turns any accidental implicit
    # load into a loud error rather than a silent N+1 over embeddings.
    chunks: Mapped[list["DocumentChunk"]] = relationship(
        back_populates="document",
        cascade="all, delete-orphan",
        passive_deletes=True,
        lazy="raise",
        primaryjoin=_DOCUMENT_CHUNKS_JOIN,
        foreign_keys="[DocumentChunk.document_id]",
    )
    comments: Mapped[list["DocumentComment"]] = relationship(
        back_populates="document",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="DocumentComment.created_at",
        lazy="raise",
        primaryjoin=_DOCUMENT_COMMENTS_JOIN,
        foreign_keys="[DocumentComment.document_id]",
    )
    pages: Mapped[list["DocumentPage"]] = relationship(
        back_populates="document",
        cascade="all, delete-orphan",
        passive_deletes=True,
        lazy="raise",
        order_by="DocumentPage.page_number",
        primaryjoin=_DOCUMENT_PAGES_JOIN,
        foreign_keys="[DocumentPage.document_id]",
    )

    __table_args__ = (
        Index("ix_documents_search_vector_nl", "search_vector_nl", postgresql_using="gin"),
        Index("ix_documents_search_vector_en", "search_vector_en", postgresql_using="gin"),
        _household_parent_key("documents"),
        _household_unique("documents", "sha256"),
        _household_unique("documents", "paperless_id"),
        _household_key("documents", "sender_id", "senders", "SET NULL"),
        _household_key("documents", "recipient_id", "recipients", "SET NULL"),
        _household_key("documents", "kind_id", "kinds", "SET NULL"),
    )


class DocumentChunk(Base):
    """A page-sized slice of a document's text plus its embedding vector.

    One row per chunk (see ``embedding.chunker``); ``chunk_index`` is the
    1-based ordinal of the chunk within the document. ``page_number`` (when
    non-NULL) carries the true page provenance from the markdown layer; NULL
    when the chunk came from the ocr_text fallback. The embedding is a bge-m3
    1024-dim vector used for semantic retrieval; an HNSW index over
    ``embedding`` (cosine ops) backs nearest-neighbour search.
    """

    __tablename__ = "document_chunks"

    household_id: Mapped[int] = _household_id()

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    document_id: Mapped[int] = mapped_column(BigInteger, index=True)
    chunk_index: Mapped[int] = mapped_column(Integer)
    page_number: Mapped[int | None] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text)
    #: The document-identity line prepended to ``text`` before embedding, so a
    #: chunk retrieves on its sender/date/kind/title as well as its content.
    #: Stored separately rather than baked into ``text`` because ``text`` is
    #: also what Ask reads back as an excerpt: with three passages per document
    #: and ten documents per search, a baked-in header would repeat the same
    #: metadata up to thirty times per tool result, duplicating fields the
    #: result rows already carry. NULL for chunks written before this column
    #: existed, and for documents with no metadata at all.
    context_header: Mapped[str | None] = mapped_column(Text)
    embedding: Mapped[list[float]] = mapped_column(Vector(EMBEDDING_DIM))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    comment_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True, index=True)

    document: Mapped[Document] = relationship(
        back_populates="chunks",
        primaryjoin=_DOCUMENT_CHUNKS_JOIN,
        foreign_keys="[DocumentChunk.document_id]",
    )

    __table_args__ = (
        Index(
            "ix_document_chunks_embedding",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
            postgresql_with={"m": 16, "ef_construction": 200},
        ),
        # The household predicate inside the vector prefetch reads this.
        Index("ix_document_chunks_household_id_document_id", "household_id", "document_id"),
        _household_key("document_chunks", "document_id", "documents", "CASCADE"),
        _household_key("document_chunks", "comment_id", "document_comments", "CASCADE"),
    )


class DocumentPage(Base):
    """Per-page markdown rendering of a document — the canonical "understood" layer.

    Generated by Claude vision grounded on the OCR text. One row per page;
    the full-document markdown is these rows ordered by ``page_number``. This
    is the source for page-aware chunking (``DocumentChunk.page_number``) and
    the detail-view markdown tab. Like ``chunks``, never wanted on a normal
    document load (``lazy="raise"`` on the relationship).
    """

    __tablename__ = "document_pages"
    __table_args__ = (_household_key("document_pages", "document_id", "documents", "CASCADE"),)

    household_id: Mapped[int] = _household_id()

    document_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    page_number: Mapped[int] = mapped_column(Integer, primary_key=True)
    markdown: Mapped[str] = mapped_column(Text)
    char_count: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    document: Mapped[Document] = relationship(
        back_populates="pages",
        primaryjoin=_DOCUMENT_PAGES_JOIN,
        foreign_keys="[DocumentPage.document_id]",
    )


class IngestionEvent(Base):
    """Append-only audit trail of pipeline events for a document."""

    __tablename__ = "ingestion_events"
    __table_args__ = (_household_key("ingestion_events", "document_id", "documents", "CASCADE"),)

    household_id: Mapped[int] = _household_id()

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    document_id: Mapped[int] = mapped_column(BigInteger, index=True)
    event: Mapped[str] = mapped_column(Text)
    detail: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    document: Mapped[Document] = relationship(
        back_populates="events",
        primaryjoin=_DOCUMENT_EVENTS_JOIN,
        foreign_keys="[IngestionEvent.document_id]",
    )


class NoteVersion(Base):
    """Append-only version history for in-app notes (source ``note``).

    Each edit (or restore) of a note snapshots the note's *previous* title and
    markdown body here before overwriting them, so the full edit history can be
    listed and any prior version restored. ``version_no`` is monotonic per
    document starting at 1; the table mirrors ``IngestionEvent`` in being
    append-only (rows are never updated or deleted except via the document's
    ON DELETE CASCADE).
    """

    __tablename__ = "note_versions"
    __table_args__ = (_household_key("note_versions", "document_id", "documents", "CASCADE"),)

    household_id: Mapped[int] = _household_id()

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    document_id: Mapped[int] = mapped_column(BigInteger, index=True)
    version_no: Mapped[int] = mapped_column(Integer)
    title: Mapped[str | None] = mapped_column(Text)
    body: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class DocumentComment(Base):
    """User-authored, dated free-text attached to an existing document.

    Distinct from a note (a source='note' Document): a comment annotates
    another document and is embedded as an extra chunk so /ask can find the
    document through it. `created_at` is the recorded date shown in the UI.
    """

    __tablename__ = "document_comments"
    __table_args__ = (
        _household_parent_key("document_comments"),
        _household_key("document_comments", "document_id", "documents", "CASCADE"),
    )

    household_id: Mapped[int] = _household_id()

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    document_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    author_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    body: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )

    document: Mapped["Document"] = relationship(
        back_populates="comments",
        primaryjoin=_DOCUMENT_COMMENTS_JOIN,
        foreign_keys="[DocumentComment.document_id]",
    )


#: The pinned join between a thread and its turns, shared by both sides.
_ASK_THREAD_TURNS_JOIN: str = (
    "and_(AskThread.household_id == AskTurn.household_id, AskThread.id == AskTurn.thread_id)"
)


class AskThread(Base):
    """One Ask conversation: an ordered series of question/answer turns."""

    __tablename__ = "ask_threads"
    __table_args__ = (_household_parent_key("ask_threads"),)

    household_id: Mapped[int] = _household_id()

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    # CASCADE since 0056: a user's conversations go with their account.
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    title: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    turns: Mapped[list["AskTurn"]] = relationship(
        back_populates="thread",
        cascade="all, delete-orphan",
        order_by="AskTurn.created_at",
        primaryjoin=_ASK_THREAD_TURNS_JOIN,
        foreign_keys="[AskTurn.thread_id]",
    )


class AskTurn(Base):
    """One question/answer turn within a thread (cost + provenance + replay).

    Subsumes the former ``ask_logs`` audit row. ``messages`` holds the
    serialized Anthropic message blocks this turn produced (the user question
    plus assistant ``tool_use`` / ``tool_result`` / final-answer blocks) so a
    follow-up can replay prior tool results without re-querying.
    """

    __tablename__ = "ask_turns"
    __table_args__ = (_household_key("ask_turns", "thread_id", "ask_threads", "CASCADE"),)

    household_id: Mapped[int] = _household_id()

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    thread_id: Mapped[int] = mapped_column(BigInteger, index=True)
    query: Mapped[str] = mapped_column(Text)
    answer: Mapped[str] = mapped_column(Text)
    model: Mapped[str] = mapped_column(String(64))
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    used_tools: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    citations: Mapped[list[Any]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    messages: Mapped[list[Any]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    # How the turn was answered, so its cost can be explained later (0043).
    # Null on turns from before 0043 unless the backfill could prove `backend`.
    backend: Mapped[str | None] = mapped_column(String(16))
    # `input_tokens` split by how it bills; the three sum to `input_tokens`.
    fresh_input_tokens: Mapped[int | None] = mapped_column(Integer)
    cache_read_tokens: Mapped[int | None] = mapped_column(Integer)
    cache_write_tokens: Mapped[int | None] = mapped_column(Integer)
    # Model requests the tool loop made; the title call is not counted.
    model_calls: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    thread: Mapped[AskThread] = relationship(
        back_populates="turns",
        primaryjoin=_ASK_THREAD_TURNS_JOIN,
        foreign_keys="[AskTurn.thread_id]",
    )


class EvalRun(Base):
    """One extraction-quality evaluation run, comparable across versions.

    ``prompt_version``/``model`` hold the modal (most common) pair across the
    evaluated documents for easy filtering; ``version_mix`` records the full
    distribution so a sample spanning versions is never silently misattributed.
    """

    __tablename__ = "eval_runs"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    prompt_version: Mapped[str] = mapped_column(String(64))
    model: Mapped[str] = mapped_column(String(64))
    version_mix: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    sample_size: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    per_field: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    overall: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))


class HeldEmail(Base):
    """An email the mailbox poller held for human review instead of auto-filing.

    Rather than silently filing (or dropping) a message the pipeline is unsure
    about, ``poll_mailbox`` records it here and leaves the original in the IMAP
    folder. ``verdict`` names the hold trigger (``llm_hold`` /
    ``below_substance`` / ``nothing_ingested`` / ``sender_unknown``) and
    ``trace`` snapshots the full selection trace (the
    ``_selection_event_detail`` shape) so the review UI can show what the
    pipeline saw. ``imap_folder``/``imap_uid`` locate the original message for
    a later ingest (the UID is a hint only — UIDs are not stable across
    mailbox UIDVALIDITY changes). Resolution stamps ``status``,
    ``resolved_by_id``/``resolved_at`` and, on ingest, the created
    ``document_ids``; ``last_error`` keeps the most recent failed-resolution
    error. The partial unique index permits only one *open* (``held``) row per
    ``message_id`` in a household, so re-polling an unresolved message is
    idempotent while resolved rows keep their history, and two households can
    each hold the same message.
    """

    __tablename__ = "held_emails"

    household_id: Mapped[int] = _household_id()

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    message_id: Mapped[str | None] = mapped_column(Text)
    sender: Mapped[str | None] = mapped_column(Text)
    subject: Mapped[str | None] = mapped_column(Text)
    received_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    verdict: Mapped[str] = mapped_column(String(32))
    reason: Mapped[str | None] = mapped_column(Text)
    trace: Mapped[dict[str, Any]] = mapped_column(
        JSONB, server_default=text("'{}'::jsonb"), default=dict
    )
    imap_folder: Mapped[str] = mapped_column(String(255))
    imap_uid: Mapped[str | None] = mapped_column(String(64))
    status: Mapped[HeldEmailStatus] = mapped_column(
        Enum(
            HeldEmailStatus,
            name="held_email_status",
            native_enum=False,
            length=16,
            values_callable=lambda obj: [member.value for member in obj],
        ),
        default=HeldEmailStatus.HELD,
        server_default=HeldEmailStatus.HELD.value,
        index=True,
    )
    owner_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    resolved_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    document_ids: Mapped[list[Any]] = mapped_column(
        JSONB, server_default=text("'[]'::jsonb"), default=list
    )
    last_error: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (
        # Poll idempotency: at most one open (held) row per message_id in a
        # household; resolved rows and messages without a Message-ID are
        # exempt. Migration 0047 added it; 0050 dropped the instance-wide one
        # it replaces.
        Index(
            "ix_held_emails_household_id_message_id_held",
            "household_id",
            "message_id",
            unique=True,
            postgresql_where=text("status = 'held' AND message_id IS NOT NULL"),
        ),
    )


class EmailSelectionTrace(Base):
    """A durable per-email audit of skipped items from the mailbox poller.

    Written by ``poll_mailbox`` (and the held-email ingest-anyway override)
    whenever an email's selection filtered or dropped at least one item —
    quiet noise skips such as ``decoration_image`` and
    ``llm_noise_corroborated`` included. ``decisions`` snapshots the FULL
    decision list (``SelectionDecision.as_detail()`` dicts, the same shape as
    the ``email_selection`` event's ``items``), so the row reads as a whole
    email even though only the skips triggered it. This complements the
    per-document ``email_selection`` event: an email whose items were ALL
    skipped produces no document to hang that event on, and this row is then
    the only durable audit of the skip. Best-effort append-only data — a
    failed write never fails a poll.
    """

    __tablename__ = "email_selection_traces"

    household_id: Mapped[int] = _household_id()

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    message_id: Mapped[str | None] = mapped_column(Text)
    subject: Mapped[str | None] = mapped_column(Text)
    from_address: Mapped[str | None] = mapped_column(Text)
    decisions: Mapped[list[Any]] = mapped_column(JSONB, default=list)
    # Indexed: the read path is "the most recent N rows".
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )


class FxRate(Base):
    """A reference foreign-exchange rate, base = USD.

    ``rate_to_base`` is the value of one unit of ``currency`` in USD on ``as_of``
    (so USD itself is 1.0 by definition and is handled in code, not stored).
    Conversion picks the row with the greatest ``as_of`` on-or-before the
    document's date (falling back to the earliest), giving date-aware historical
    conversion (see ``library.fx``). Seeded with a researched yearly snapshot by
    migration 0015; rows can be added later to refine accuracy.
    """

    __tablename__ = "fx_rates"

    id: Mapped[int] = mapped_column(primary_key=True)
    currency: Mapped[str] = mapped_column(CHAR(3), index=True)
    as_of: Mapped[date] = mapped_column(Date)
    rate_to_base: Mapped[Decimal] = mapped_column(Numeric(18, 8))

    __table_args__ = (UniqueConstraint("currency", "as_of", name="fx_rates_currency_as_of"),)


class InstanceSetting(Base):
    """One instance-wide operational setting, changeable at runtime.

    The third kind of configuration in library, alongside per-user display
    preferences (``User.preferences``) and environment variables read once at
    startup into ``Settings``. This one is instance-wide *and* mutable without a
    restart — which is what an operational toggle like the LLM backend needs.

    An **override layer**, not a replacement: a missing row means "use the
    ``Settings`` value", so an empty table behaves exactly as the environment
    says. That is also what every existing deployment gets on upgrade, and what
    makes reverting a setting equivalent to deleting its row.

    Deliberately key/value with a JSON ``value`` rather than a typed column per
    setting: the alternative costs a migration for every new toggle.
    """

    __tablename__ = "instance_settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[Any] = mapped_column(JSONB)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    # SET NULL on user delete, not CASCADE: removing a user must never silently
    # revert an instance-wide setting to its environment default.
    updated_by_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class PaymentOverride(Base):
    """A human correction to the derived payment identity.

    ``MERGE`` joins two documents the rules kept apart; ``SPLIT`` separates two
    the rules joined. ``doc_a < doc_b`` is enforced by a check constraint so a
    pair has one canonical representation.
    """

    __tablename__ = "payment_overrides"

    __table_args__ = (
        CheckConstraint("kind IN ('MERGE','SPLIT')", name="payment_overrides_kind"),
        CheckConstraint("doc_a < doc_b", name="payment_overrides_ordered"),
        UniqueConstraint("kind", "doc_a", "doc_b", name="payment_overrides_unique"),
        _household_key("payment_overrides", "doc_a", "documents", "CASCADE"),
        _household_key("payment_overrides", "doc_b", "documents", "CASCADE"),
    )

    household_id: Mapped[int] = _household_id()

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String(8))
    doc_a: Mapped[int] = mapped_column(BigInteger)
    doc_b: Mapped[int] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Chart(Base):
    """A saved question over ``spend_facts``.

    ``rule`` is a serialised :class:`library.charts.rule.Rule`. The two axes
    are independent by design: ``default_grain`` and ``default_split`` are
    only starting positions, and changing either at request time never alters
    the total (spec §9.2).
    """

    __tablename__ = "charts"
    __table_args__ = (_household_unique("charts", "name"),)

    household_id: Mapped[int] = _household_id()

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # Unique within the household (`__table_args__`), not across the instance (0051).
    name: Mapped[str] = mapped_column(String(120))
    question_text: Mapped[str] = mapped_column(Text)
    rule: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    default_grain: Mapped[Grain] = mapped_column(
        Enum(
            Grain,
            name="chart_grain",
            native_enum=False,
            length=16,
            # Without this SQLAlchemy persists the member *name* ("MONTH"),
            # which the migration's `default_grain IN ('week',...)` CHECK
            # rejects. Same treatment as every other enum column here.
            values_callable=lambda obj: [member.value for member in obj],
        ),
        default=Grain.MONTH,
        server_default=Grain.MONTH.value,
    )
    default_split: Mapped[str | None] = mapped_column(String(64), nullable=True)
    display_currency: Mapped[str] = mapped_column(String(3))
    ordinal: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
