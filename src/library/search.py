"""Shared document query building and retrieval for the REST API, Ask and MCP.

One place owns the filter conditions, the bilingual full-text search
(rank + snippet), the ordering, and the hybrid (vector + full-text)
retrieval with its coverage counts (``hybrid_search``), so the consumers
cannot drift.

Search semantics (see docs/api.md §1.3.3)
-----------------------------------------
- The query runs ``websearch_to_tsquery`` against both generated tsvector
  columns (``dutch`` and ``english`` configs), OR-combined; the rank is
  ``greatest`` of the two ``ts_rank`` values so a document matching
  strongly in either language surfaces.
- ``semantic_search``'s full-text leg first drops question and request words
  (``fts_terms``): ``websearch_to_tsquery`` ANDs every word, so "find every
  document about X" would otherwise need "find" and "every" in the document.
  The web UI's keyword search (``build_document_query``) keeps every word.
- Snippets come from ``ts_headline`` over ``coalesce(pages_markdown,
  ocr_text)`` — the same prefer-markdown source the tsvector columns index —
  using whichever config produced the higher rank, capped by
  ``HEADLINE_OPTIONS``. The default ``<b>``/``</b>`` markers are kept; the
  text is NOT HTML-escaped, so clients must render snippets as text and
  interpret only the ``<b>`` markers.

Households
----------
Every statement here names the household it searches, on top of row-level
security (docs/architecture.md §1.5.2): ``build_document_query`` takes the
current household (``tenancy.require_household``), and the retrieval
functions the household their session works in (``tenancy.household_of``).
The full-text match goes through ``documents_matching`` (migration 0054), the
one way it keeps its GIN index under row-level security
(docs/architecture.md §1.5.3).
"""

import re
from collections.abc import AsyncIterator, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import date
from enum import StrEnum
from typing import Any

from sqlalchemy import Select, case, cast, exists, func, literal, select
from sqlalchemy import text as sql_text
from sqlalchemy.dialects.postgresql import REGCONFIG
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from library.models import (
    Document,
    DocumentChunk,
    DocumentLabel,
    DocumentLanguage,
    DocumentSource,
    DocumentStatus,
    Facet,
    FacetValue,
    Kind,
    Matter,
    Project,
    Recipient,
    ReviewStatus,
    Sender,
    Tag,
)
from library.tenancy import household_of, require_household

# ts_headline options: fragment mode, short fragments, default <b>/</b> markers.
HEADLINE_OPTIONS: str = (
    'MaxFragments=2, MaxWords=12, MinWords=4, ShortWord=2, FragmentDelimiter=" … "'
)

# Reciprocal Rank Fusion constant: a document at rank r in a result list
# contributes 1/(RRF_K + r). The conventional 60 damps the influence of the
# long tail so the top few results from each retriever dominate.
RRF_K: int = 60

# Over-fetch factor for the HNSW-accelerated vector candidate prefetch
# (``_vector_candidates``): fetch ``pool * FANOUT`` nearest chunks so enough
# *distinct* documents survive the one-chunk-per-document collapse even when
# several near chunks share a document (~6 chunks/doc typical).
VECTOR_CANDIDATE_FANOUT: int = 5

# ts_rank normalization bitmask (Postgres). 1 divides the rank by the logarithm
# of the document length, damping long documents that accumulate raw match count
# so the score reflects match density and short on-topic invoices stay
# competitive. 0 restores the prior behaviour.
#
# PostgreSQL's own prose says "1 + the logarithm", and the measured divisor is
# `log2(length + 1)` — checked against a running database at four lengths with
# match density held constant, matching to four decimal places. Recorded because
# the difference is not cosmetic: the divisor grows FASTER than the saturating
# numerator, so normalization 1 does not merely damp long documents, it inverts
# the ordering. At one match per twenty words, a 400-word document ranks BELOW a
# 20-word one.
#
# Which matters for issue #106: the vector leg's max-over-chunks collapse favours
# long documents (more chunks is more draws at the nearest-chunk minimum), and
# this leg favours short ones. RRF fusion therefore self-corrects part of that
# bias, and a remedy applied to the vector side alone risks over-correcting past
# neutral. See docs/ask.md §1.2 and journal/260903-recall-corpus-multichunk.md.
FTS_RANK_NORMALIZATION: int = 1

#: The most nodes (lexemes and operators) ``documents_matching`` takes in either
#: query. Migration 0054 holds the same number; a test pins the two together.
MAX_QUERY_NODES: int = 4000

#: What a search past :data:`MAX_QUERY_NODES` tells the user, on every surface.
SEARCH_TOO_COMPLEX_MESSAGE: str = (
    "This search has too many terms to run: the limit is 4,000 terms and operators, "
    "about 2,000 words. Use fewer words or a shorter phrase."
)

#: ``statement_too_complex``, which ``documents_matching`` raises past the cap.
_STATEMENT_TOO_COMPLEX: str = "54001"


class SearchTooComplexError(Exception):
    """A full-text search had more terms than ``documents_matching`` takes."""

    def __init__(self) -> None:
        super().__init__(SEARCH_TOO_COMPLEX_MESSAGE)


@asynccontextmanager
async def full_text_refusals(session: AsyncSession) -> AsyncIterator[None]:
    """Run full-text statements in a savepoint; a query past the cap raises
    :class:`SearchTooComplexError`.

    The savepoint is what keeps the caller's transaction usable: the refusal
    rolls back only the statements inside, so a route can answer and an Ask
    turn can carry on with what it did before. Only ``statement_too_complex``
    is translated; every other database error propagates unchanged.
    """
    try:
        async with session.begin_nested():
            yield
    except DBAPIError as exc:
        if getattr(exc.orig, "sqlstate", None) != _STATEMENT_TOO_COMPLEX:
            raise
        raise SearchTooComplexError() from exc


class DocumentSort(StrEnum):
    """Field the non-search document list is ordered by."""

    DOCUMENT_DATE = "document_date"
    ADDED_DATE = "added_date"


class SortDirection(StrEnum):
    """Direction for :class:`DocumentSort`."""

    ASC = "asc"
    DESC = "desc"


# Defaults preserve the historic ordering (newest document_date first, unknown
# dates last, then created_at, then id).
DEFAULT_DOCUMENT_SORT: DocumentSort = DocumentSort.DOCUMENT_DATE
DEFAULT_SORT_DIRECTION: SortDirection = SortDirection.DESC


@dataclass(frozen=True, slots=True)
class DocumentFilters:
    """Metadata filters that AND-compose (with each other and with a query)."""

    kind_slug: str | None = None
    sender_id: int | None = None
    sender_contains: str | None = None
    recipient_id: int | None = None
    recipient_contains: str | None = None
    tag_slugs: Sequence[str] = field(default_factory=tuple)
    # Projects OR-compose (a document in ANY of these slugs matches), unlike
    # tags which AND-compose — see docs/api.md. A document rarely belongs to
    # several projects, so intersection would usually return nothing.
    project_slugs: Sequence[str] = field(default_factory=tuple)
    # Matters OR-compose too (a document in ANY of these matters matches); a
    # document commonly belongs to several matters, so union is what the
    # homepage matter buttons want.
    matter_slugs: Sequence[str] = field(default_factory=tuple)
    language: DocumentLanguage | None = None
    status: DocumentStatus | None = None
    source: DocumentSource | None = None
    date_from: date | None = None
    date_to: date | None = None
    review_status: ReviewStatus | None = None
    # Facet labels AND-compose: a document holds one value per facet, so two
    # values of the SAME facet intersect to nothing by construction, while two
    # DIFFERENT facets are the narrowing a user means by selecting both.
    facets: Mapping[str, str] = field(default_factory=dict)
    # Ordering for the non-search branch. Ignored when a query ``q`` is present,
    # where relevance rank always wins.
    sort: DocumentSort = DEFAULT_DOCUMENT_SORT
    direction: SortDirection = DEFAULT_SORT_DIRECTION


@dataclass(frozen=True, slots=True)
class DocumentQuery:
    """A ready-to-execute pair of statements for one list/search request.

    ``statement`` yields ``Document`` rows when ``has_rank`` is False, and
    ``(Document, rank, snippet)`` rows when it is True. Apply
    ``.limit()``/``.offset()`` before executing; ``count`` returns the
    filtered total independent of pagination.
    """

    statement: Select[Any]
    count: Select[tuple[int]]
    has_rank: bool


def _ilike_escape(value: str) -> str:
    """Escape LIKE wildcards so a user substring matches literally under
    ``ilike(..., escape="\\")``."""
    return value.replace("\\", "\\\\").replace("%", r"\%").replace("_", r"\_")


def filter_conditions(filters: DocumentFilters) -> list[Any]:
    """WHERE conditions for the filters; always excludes soft-deleted rows."""
    conditions: list[Any] = [Document.deleted_at.is_(None)]
    if filters.kind_slug is not None:
        conditions.append(Document.kind.has(Kind.slug == filters.kind_slug))
    if filters.sender_id is not None:
        conditions.append(Document.sender_id == filters.sender_id)
    if filters.recipient_id is not None:
        conditions.append(Document.recipient_id == filters.recipient_id)
    if filters.sender_contains is not None:
        escaped = _ilike_escape(filters.sender_contains)
        conditions.append(Document.sender.has(Sender.name.ilike(f"%{escaped}%", escape="\\")))
    if filters.recipient_contains is not None:
        escaped = _ilike_escape(filters.recipient_contains)
        conditions.append(Document.recipient.has(Recipient.name.ilike(f"%{escaped}%", escape="\\")))
    for slug in filters.tag_slugs:
        conditions.append(Document.tags.any(Tag.slug == slug))
    if filters.project_slugs:
        # OR/union: a document in any of the selected projects matches.
        conditions.append(Document.projects.any(Project.slug.in_(tuple(filters.project_slugs))))
    if filters.matter_slugs:
        # OR/union: a document in any of the selected matters matches.
        conditions.append(Document.matters.any(Matter.slug.in_(tuple(filters.matter_slugs))))
    if filters.language is not None:
        conditions.append(Document.language == filters.language)
    if filters.status is not None:
        conditions.append(Document.status == filters.status)
    if filters.review_status is not None:
        conditions.append(Document.review_status == filters.review_status)
    if filters.date_from is not None:
        conditions.append(Document.document_date >= filters.date_from)
    if filters.date_to is not None:
        conditions.append(Document.document_date <= filters.date_to)
    if filters.source is not None:
        conditions.append(Document.source == filters.source)
    for facet_key, value_key in filters.facets.items():
        # Aliased per iteration: two facet filters produce two EXISTS clauses
        # over the same three tables, and unaliased references would collide.
        label = aliased(DocumentLabel)
        facet = aliased(Facet)
        value = aliased(FacetValue)
        conditions.append(
            select(literal(1))
            .select_from(label)
            .join(facet, facet.id == label.facet_id)
            .join(value, value.id == label.facet_value_id)
            .where(
                label.document_id == Document.id,
                facet.key == facet_key,
                value.key == value_key,
            )
            .exists()
        )
    return conditions


def household_conditions(household_id: int, filters: DocumentFilters) -> list[Any]:
    """``filter_conditions`` for the documents of one household.

    The household predicate comes first, so a caller can tell the caller's own
    filters apart from the two always-on conditions (``[2:]``).
    """
    return [Document.household_id == household_id, *filter_conditions(filters)]


#: How many conditions ``household_conditions`` holds before any user filter.
_BASE_CONDITIONS: int = 2


def full_text_match(tsq_nl: Any, tsq_en: Any) -> Any:
    """The documents whose Dutch or English search vector matches, as a condition.

    A plain ``search_vector @@ query`` loses the GIN index under row-level
    security: ``@@`` is not ``LEAKPROOF``, so Postgres tests it row by row
    after the policy. ``documents_matching`` (migration 0054) runs the match
    with the index, for the household the session works in, and returns the
    ids; rank and snippet are still computed here, on those rows only.
    """
    return Document.id.in_(select(func.public.documents_matching(tsq_nl, tsq_en)))


def _order_by(filters: DocumentFilters) -> list[Any]:
    """ORDER BY terms for the non-search branch, honouring sort + direction.

    ``document_date`` keeps NULLS LAST in both directions (unknown dates never
    lead). ``id`` is the final tiebreaker, following the chosen direction so the
    total order is deterministic. ``created_at`` is non-nullable, so it needs no
    NULLS handling.
    """
    descending = filters.direction is SortDirection.DESC

    def dir_of(column: Any) -> Any:
        return column.desc() if descending else column.asc()

    id_term = dir_of(Document.id)
    if filters.sort is DocumentSort.ADDED_DATE:
        return [dir_of(Document.created_at), id_term]
    return [dir_of(Document.document_date).nulls_last(), dir_of(Document.created_at), id_term]


def build_document_query(q: str | None, filters: DocumentFilters) -> DocumentQuery:
    """The list/search statement pair for a query string and filters.

    With ``q`` (non-empty), rows are ``(Document, rank, snippet)`` ordered by
    rank (``filters.sort``/``direction`` are ignored — relevance wins). Without
    it, plain ``Document`` rows ordered by ``filters.sort``/``direction``,
    defaulting to document_date (newest first, unknown dates last), then
    created_at.

    Both statements are the current household's documents only; with no
    household set this raises ``tenancy.NoHouseholdError``. With ``q``, run
    them inside :func:`full_text_refusals`, so a query past the cap is a
    :class:`SearchTooComplexError` and not an aborted transaction.
    """
    conditions = household_conditions(require_household(), filters)

    if q:
        dutch = cast("dutch", REGCONFIG)
        english = cast("english", REGCONFIG)
        # Fold the query's accents the same way the generated columns fold the
        # document's (migration 0039). Both sides or neither: unaccenting only
        # one moves the mismatch rather than removing it.
        folded = func.public.immutable_unaccent(q)
        tsq_nl = func.websearch_to_tsquery(dutch, folded)
        tsq_en = func.websearch_to_tsquery(english, folded)
        rank_nl = func.ts_rank(Document.search_vector_nl, tsq_nl, FTS_RANK_NORMALIZATION)
        rank_en = func.ts_rank(Document.search_vector_en, tsq_en, FTS_RANK_NORMALIZATION)
        conditions.append(full_text_match(tsq_nl, tsq_en))
        rank = func.greatest(rank_nl, rank_en).label("rank")
        # Prefer the vision "understood layer" (pages_markdown) and fall back to
        # raw OCR — the same source the generated tsvector columns index — so an
        # image-PDF snippet shows real body text, not just the thin letterhead.
        snippet_source = func.public.immutable_unaccent(
            func.coalesce(Document.pages_markdown, Document.ocr_text, "")
        )
        snippet = case(
            (rank_nl >= rank_en, func.ts_headline(dutch, snippet_source, tsq_nl, HEADLINE_OPTIONS)),
            else_=func.ts_headline(english, snippet_source, tsq_en, HEADLINE_OPTIONS),
        ).label("snippet")
        statement: Select[Any] = (
            select(Document, rank, snippet)
            .where(*conditions)
            .order_by(rank.desc(), Document.created_at.desc(), Document.id.desc())
        )
        has_rank = True
    else:
        statement = select(Document).where(*conditions).order_by(*_order_by(filters))
        has_rank = False

    count = select(func.count()).select_from(Document).where(*conditions)
    return DocumentQuery(statement=statement, count=count, has_rank=has_rank)


@dataclass(frozen=True, slots=True)
class SemanticHit:
    """One fused retrieval result: a document plus its best-matching chunk.

    ``score`` is the RRF score (higher is better). ``chunk_index``/``chunk_text``
    are the document's chunk nearest the query by vector distance, whichever
    leg found the document: a document only full-text search found gets its
    nearest chunk fetched after fusion (#163). They are ``None`` only for a
    document with no chunks at all (never embedded). ``page_number`` is that
    chunk's page, or ``None`` when the chunk has none or there is no chunk.

    ``chunk_texts`` holds up to ``chunks_per_doc`` nearest passages (best-first)
    for long, multi-topic documents; it is ``(chunk_text,)`` for the single-chunk
    default and ``()`` for a document with no chunks. ``chunk_text`` stays the
    single BEST chunk for citation back-compat.
    """

    document: Document
    score: float
    chunk_index: int | None
    chunk_text: str | None
    page_number: int | None
    chunk_texts: tuple[str, ...] = ()


async def _vector_candidates(
    session: AsyncSession,
    household_id: int,
    conditions: list[Any],
    query_embedding: Sequence[float],
    pool: int,
    *,
    has_user_filters: bool,
) -> tuple[list[int], dict[int, tuple[int, str, int | None]]]:
    """The ``pool`` nearest *documents* (by their closest chunk), with that chunk.

    Query shape matters for the HNSW index. A single
    ``SELECT DISTINCT ON (document_id) … ORDER BY document_id, distance`` forces
    Postgres to sort by ``document_id`` first — which the distance-ordered ANN
    index (``ix_document_chunks_embedding``) cannot satisfy — so it degrades to a
    sequential scan over every chunk (O(N)). Instead we split the work:

    1. **Prefetch** the ``pool * VECTOR_CANDIDATE_FANOUT`` globally-nearest chunks
       with ``ORDER BY embedding <=> query LIMIT k`` — the exact shape the HNSW
       index accelerates (O(log N) per neighbour).
    2. **Collapse** that small prefetched set to one row per document (its nearest
       chunk) with ``DISTINCT ON`` — cheap, because it runs over ``k`` rows, not
       the whole table — and take the ``pool`` nearest documents.

    The fanout over-fetches so enough *distinct* documents survive the collapse
    even when several near chunks share a document. It is an approximation of
    "every document's nearest chunk", and it has a limit: a document whose
    nearest chunk lies beyond the k-th nearest chunk overall is not a candidate,
    even when it would have ranked second. When one document holds all ``k``
    nearest chunks, the pool comes back with that one document, and the next
    document is lost however close it is (``test_semantic_search.py`` pins that
    boundary). Full-text search can still bring such a document back through
    fusion. On the deployed archive the window is far from saturated: #106
    measured 87 to 162 distinct documents in the prefetch for a pool of 60.

    **Where the filter is applied depends on whether the caller supplied
    metadata filters** — because a join to ``documents`` defeats the ANN index
    scan (verified via ``EXPLAIN``):

    - *Unfiltered* (``conditions`` is only the always-on soft-delete exclusion):
      the prefetch runs over ``document_chunks`` alone, so the HNSW index is
      used; the soft-delete exclusion is then applied in the collapse, over the
      ``k`` prefetched rows. (Soft-deleted documents' chunks are never removed,
      so they must still be filtered — just after the index scan, not before it.
      A negligible under-fetch is possible if some of the ``k`` nearest chunks
      belong to deleted documents; deletions are rare and the fanout absorbs it.)
    - *Filtered* (the caller set kind/sender/date/... filters): the predicates
      are applied **before** the limit (joining ``documents``), so a restrictive
      filter can't under-fetch. This forgoes the index scan, but the filter
      itself narrows the rows the sort touches.

    **The household is applied inside the prefetch on both paths**, on
    ``document_chunks.household_id``, which needs no join. Applied after it, a
    small household would lose its documents to a larger one's nearer chunks:
    the prefetch would fill with the other household's rows and the filter keep
    none. Inside it, the HNSW index scan meets the filter row by row, so
    ``hnsw.iterative_scan`` is on (``relaxed_order``): without it the scan
    stops after ``ef_search`` rows, filtered or not, and a household with few
    of the nearest chunks would again come back short. ``relaxed_order`` may
    return the rows slightly out of order; the ``ORDER BY distance`` above it
    sorts them again. The planner may still choose the household's btree
    instead of the HNSW index for a small household, and that is exact.
    """
    distance = DocumentChunk.embedding.cosine_distance(query_embedding).label("distance")
    prefetch_query = select(
        DocumentChunk.document_id.label("document_id"),
        DocumentChunk.chunk_index.label("chunk_index"),
        DocumentChunk.page_number.label("page_number"),
        DocumentChunk.text.label("text"),
        distance,
    ).where(DocumentChunk.household_id == household_id)
    if has_user_filters:
        prefetch_query = prefetch_query.join(
            Document, Document.id == DocumentChunk.document_id
        ).where(*conditions)
    prefetch = (
        prefetch_query.order_by(distance.asc()).limit(pool * VECTOR_CANDIDATE_FANOUT).subquery()
    )
    collapse_query = select(
        prefetch.c.document_id,
        prefetch.c.chunk_index,
        prefetch.c.page_number,
        prefetch.c.text,
        prefetch.c.distance,
    )
    if not has_user_filters:
        # The index-accelerated prefetch didn't join, so apply the always-on
        # soft-delete exclusion here, over the small prefetched set.
        collapse_query = collapse_query.join(Document, Document.id == prefetch.c.document_id).where(
            *conditions
        )
    nearest_per_document = (
        collapse_query.order_by(prefetch.c.document_id, prefetch.c.distance.asc())
        .distinct(prefetch.c.document_id)
        .subquery()
    )
    statement = (
        select(
            nearest_per_document.c.document_id,
            nearest_per_document.c.chunk_index,
            nearest_per_document.c.page_number,
            nearest_per_document.c.text,
        )
        .order_by(nearest_per_document.c.distance.asc())
        .limit(pool)
    )
    # pgvector's HNSW scan returns at most `hnsw.ef_search` rows, whatever the
    # LIMIT asks for, unless `hnsw.iterative_scan` is on. The default is 40 — far
    # below the `pool * VECTOR_CANDIDATE_FANOUT` this prefetch is built around
    # (250 at the shipped top_k of 10) — so on the index path the whole fanout
    # above silently collapses to 40 chunks and the collapse yields ~38 documents
    # where `pool` asked for 50. No error, no warning, nothing in the result to
    # show it happened.
    #
    # Latent rather than live today: measured on the deployed archive (1300
    # chunks) the planner picks a sequential scan for every recall query, so the
    # cap is not being hit. It arms as the archive grows into the size the index
    # was added for, which is exactly when nobody would be looking. See #161.
    #
    # SET LOCAL, so it lasts only for the surrounding transaction and cannot leak
    # into another caller's session.
    #
    # Interpolated, not bound: PostgreSQL's SET does not accept bind parameters
    # ("syntax error at or near $1"). Safe here because the value is arithmetic
    # on two module constants and an int argument, never caller text — asserted
    # rather than left to a reader to verify.
    ef_search = pool * VECTOR_CANDIDATE_FANOUT
    assert isinstance(ef_search, int)
    await session.execute(sql_text(f"SET LOCAL hnsw.ef_search = {ef_search}"))
    await session.execute(sql_text("SET LOCAL hnsw.iterative_scan = relaxed_order"))
    order: list[int] = []
    best_chunk: dict[int, tuple[int, str, int | None]] = {}
    for document_id, chunk_index, page_number, text in (await session.execute(statement)).all():
        best_chunk[document_id] = (chunk_index, text, page_number)
        order.append(document_id)
    return order, best_chunk


#: Question and request words in English that the full-text leg of
#: :func:`semantic_search` drops (:func:`fts_terms`). ``websearch_to_tsquery``
#: ANDs every word it keeps, and neither text-search config stops most of these
#: (``find``, ``every``, ``document``, ``show``, ``list``, ...). The ``dutch``
#: config stops none of the English ones, and the two parses are OR-ed, so each
#: parse needs its own language's words gone. Left in, they turn a question into
#: an AND no document satisfies: "Find every document about the solar panel
#: installation" parsed to ``'find' & 'everi' & 'document' & 'solar' & 'panel' &
#: 'instal'``, and six of the seven recall cases got no full-text hit at all
#: (docs/ask.md §1.2). Three groups:
#:
#: - request verbs a question opens with: find, show, list, give, tell, get, got;
#: - quantifiers and the object of the request: every, all, any, document(s),
#:   doc(s), about;
#: - question words, pronouns and auxiliaries of the question's frame: what,
#:   which, who, when, where, how, did, do, does, have, has, can, say, says, i,
#:   me, my, we, our, us, you, please.
#:
#: Most of the third group are English stopwords already; they are listed so the
#: ``dutch`` parse loses them too.
FTS_QUESTION_WORDS_EN: frozenset[str] = frozenset(
    [
        "find",
        "show",
        "list",
        "give",
        "tell",
        "get",
        "got",
        "every",
        "all",
        "any",
        "document",
        "documents",
        "doc",
        "docs",
        "about",
        "what",
        "which",
        "who",
        "when",
        "where",
        "how",
        "did",
        "do",
        "does",
        "have",
        "has",
        "can",
        "say",
        "says",
        "i",
        "me",
        "my",
        "we",
        "our",
        "us",
        "you",
        "please",
    ]
)

#: The Dutch counterpart of :data:`FTS_QUESTION_WORDS_EN`, by the same three
#: groups: request verbs (zoek, vind, toon, geef, laat, zien: "laat me ... zien"),
#: quantifiers and the object (alle, elke, ieder, document(en), over), and the
#: question's frame (wat, welke, wie, wanneer, waar, hoe, heb, heeft, hebben,
#: ik, mij, me, mijn, we, wij, ons, onze, kun, kunt, zegt, graag). The ``english``
#: config stops none of them.
FTS_QUESTION_WORDS_NL: frozenset[str] = frozenset(
    [
        "zoek",
        "vind",
        "toon",
        "geef",
        "laat",
        "zien",
        "alle",
        "elke",
        "ieder",
        "document",
        "documenten",
        "over",
        "wat",
        "welke",
        "wie",
        "wanneer",
        "waar",
        "hoe",
        "heb",
        "heeft",
        "hebben",
        "ik",
        "mij",
        "me",
        "mijn",
        "we",
        "wij",
        "ons",
        "onze",
        "kun",
        "kunt",
        "zegt",
        "graag",
    ]
)

_FTS_QUESTION_WORDS: frozenset[str] = FTS_QUESTION_WORDS_EN | FTS_QUESTION_WORDS_NL

#: One ``websearch_to_tsquery`` token: a quoted phrase (to its closing quote, or
#: to the end when it has none, as the parser reads it) or a run of anything
#: else up to whitespace or a quote.
_FTS_TOKEN = re.compile(r'"[^"]*(?:"|$)|[^\s"]+')

#: Punctuation at either end of a word ("kiln?", "(all"), ignored when comparing.
_FTS_EDGE_PUNCTUATION = re.compile(r"^[\W_]+|[\W_]+$")


def fts_terms(query: str) -> str:
    """``query`` without its question and request words, for the full-text leg.

    Drops every unquoted word whose letters, case folded and stripped of
    surrounding punctuation, are in :data:`FTS_QUESTION_WORDS_EN` or
    :data:`FTS_QUESTION_WORDS_NL`. A quoted phrase, a ``-negated`` word and the
    ``or`` operator pass through untouched: they are the ``websearch_to_tsquery``
    syntax a user typed on purpose. When no word or phrase to look for is left
    ("what do I have?", "find -invoices"), the query comes back unchanged, so
    the leg still runs on what the user wrote.

    Only :func:`semantic_search` applies it (Ask, MCP, ``eval-recall``). The
    vector leg embeds the whole question, and the web UI's keyword search
    (:func:`build_document_query`) keeps every word, ANDed.
    """
    dropped: list[tuple[int, int]] = []
    positive = False
    for match in _FTS_TOKEN.finditer(query):
        token = match.group()
        if token.startswith('"'):
            positive = positive or any(ch.isalnum() for ch in token)
            continue
        if token.startswith("-") or token.casefold() == "or":
            continue
        core = _FTS_EDGE_PUNCTUATION.sub("", token).casefold()
        if core in _FTS_QUESTION_WORDS:
            dropped.append(match.span())
        elif core:
            positive = True
    if not dropped or not positive:
        return query
    kept: list[str] = []
    cursor = 0
    for start, end in dropped:
        kept.append(query[cursor:start])
        cursor = end
    kept.append(query[cursor:])
    return " ".join("".join(kept).split())


async def _fts_candidates(
    session: AsyncSession, conditions: list[Any], query: str, pool: int
) -> list[int]:
    """Document ids matching the bilingual FTS query, best rank first.

    The query goes through :func:`fts_terms` first, so a natural-language
    question matches on its subject words rather than on "find" or "every".
    """
    dutch = cast("dutch", REGCONFIG)
    english = cast("english", REGCONFIG)
    # Fold as above — this is the second of the two query-side sites.
    folded = func.public.immutable_unaccent(fts_terms(query))
    tsq_nl = func.websearch_to_tsquery(dutch, folded)
    tsq_en = func.websearch_to_tsquery(english, folded)
    rank = func.greatest(
        func.ts_rank(Document.search_vector_nl, tsq_nl, FTS_RANK_NORMALIZATION),
        func.ts_rank(Document.search_vector_en, tsq_en, FTS_RANK_NORMALIZATION),
    )
    statement = (
        select(Document.id)
        .where(*conditions, full_text_match(tsq_nl, tsq_en))
        .order_by(rank.desc(), Document.id.desc())
        .limit(pool)
    )
    async with full_text_refusals(session):
        return list((await session.execute(statement)).scalars().all())


async def _chunks_per_document(
    session: AsyncSession,
    conditions: list[Any],
    query_embedding: Sequence[float],
    document_ids: Sequence[int],
    per_doc: int,
) -> dict[int, list[tuple[int, str, int | None]]]:
    """The ``per_doc`` nearest chunks per document (best-first by distance), each
    as ``(chunk_index, text, page_number)``.

    ``ROW_NUMBER() OVER (PARTITION BY document_id ORDER BY distance)`` ranks
    chunks within each document; rows with rownum <= ``per_doc`` are kept. Same
    ``conditions`` as the candidate retrievers, restricted to ``document_ids``.
    A document with no chunks is absent from the result.
    """
    if not document_ids:
        return {}
    distance = DocumentChunk.embedding.cosine_distance(query_embedding)
    rownum = (
        func.row_number()
        .over(partition_by=DocumentChunk.document_id, order_by=distance.asc())
        .label("rownum")
    )
    ranked = (
        select(
            DocumentChunk.document_id.label("document_id"),
            DocumentChunk.chunk_index.label("chunk_index"),
            DocumentChunk.text.label("text"),
            DocumentChunk.page_number.label("page_number"),
            rownum,
        )
        .join(Document, Document.id == DocumentChunk.document_id)
        .where(
            *conditions,
            DocumentChunk.household_id == Document.household_id,
            DocumentChunk.document_id.in_(document_ids),
        )
        .subquery()
    )
    statement = (
        select(ranked.c.document_id, ranked.c.chunk_index, ranked.c.text, ranked.c.page_number)
        .where(ranked.c.rownum <= per_doc)
        .order_by(ranked.c.document_id, ranked.c.rownum)
    )
    chunks: dict[int, list[tuple[int, str, int | None]]] = {}
    for document_id, chunk_index, text, page_number in (await session.execute(statement)).all():
        chunks.setdefault(document_id, []).append((chunk_index, text, page_number))
    return chunks


@dataclass(frozen=True, slots=True)
class SearchReach:
    """How much of the archive a filtered content search could even see.

    ``matched`` counts documents passing the caller's filters. ``unembedded``
    counts how many of those have no chunks at all — they are invisible to the
    vector retriever no matter what the query says, so a caller that reports
    only ``matched`` cannot distinguish "the archive does not say this" from
    "the documents exist but were never indexed" (finding #14).
    """

    matched: int
    unembedded: int


async def search_reach(session: AsyncSession, filters: DocumentFilters) -> SearchReach:
    """Both counts in one round trip, via a conditional aggregate.

    Same shape as ``structured_query.count_coverage``: ``count(*)`` for the
    denominator and a ``FILTER``ed ``count(*)`` for the subset, so the two can
    never disagree by being computed against different snapshots.

    Both count the documents of the household ``session`` works in.
    """
    has_chunk = exists().where(
        DocumentChunk.document_id == Document.id,
        DocumentChunk.household_id == Document.household_id,
    )
    statement = (
        select(
            func.count().label("matched"),
            func.count().filter(~has_chunk).label("unembedded"),
        )
        .select_from(Document)
        .where(*household_conditions(household_of(session), filters))
    )
    row = (await session.execute(statement)).one()
    return SearchReach(matched=int(row.matched), unembedded=int(row.unembedded))


async def semantic_search(
    session: AsyncSession,
    *,
    query: str,
    query_embedding: Sequence[float],
    filters: DocumentFilters | None = None,
    top_k: int = 10,
    candidate_pool: int | None = None,
    chunks_per_doc: int = 1,
) -> list[SemanticHit]:
    """Hybrid retrieval: fuse vector kNN and full-text search with RRF.

    The vector retriever ranks documents by their nearest chunk to
    ``query_embedding``; the FTS retriever ranks by ``ts_rank`` over the query
    text (skipped when ``query`` is blank). Both honour ``filters``. Results
    are combined with Reciprocal Rank Fusion and the top ``top_k`` returned,
    each carrying its nearest chunk for citation. Only the documents of the
    household ``session`` works in. A query past the full-text cap raises
    :class:`SearchTooComplexError`, and the session's transaction stays usable.
    """
    filters = filters or DocumentFilters()
    household_id = household_of(session)
    conditions = household_conditions(household_id, filters)
    # household_conditions always begins with exactly the household and the
    # soft-delete conditions and appends one or more per user-set filter. This
    # gates the HNSW-index fast path in _vector_candidates.
    has_user_filters = len(conditions) > _BASE_CONDITIONS
    pool = candidate_pool if candidate_pool is not None else max(top_k * 5, 50)

    vector_order, best_chunk = await _vector_candidates(
        session, household_id, conditions, query_embedding, pool, has_user_filters=has_user_filters
    )
    fts_order = await _fts_candidates(session, conditions, query, pool) if query.strip() else []

    scores: dict[int, float] = {}
    for position, document_id in enumerate(vector_order, start=1):
        scores[document_id] = scores.get(document_id, 0.0) + 1.0 / (RRF_K + position)
    for position, document_id in enumerate(fts_order, start=1):
        scores[document_id] = scores.get(document_id, 0.0) + 1.0 / (RRF_K + position)

    if not scores:
        return []
    ranked = sorted(
        scores, key=lambda document_id: (scores[document_id], document_id), reverse=True
    )[:top_k]

    documents = (
        (
            await session.execute(
                select(Document).where(
                    Document.household_id == household_id, Document.id.in_(ranked)
                )
            )
        )
        .scalars()
        .all()
    )
    by_id = {document.id: document for document in documents}

    # Fetch the nearest chunks, by distance to the query, for every ranked
    # document the vector pool did not supply: the ones full-text search found
    # alone (#163), so Ask and MCP get a passage for them too. With
    # chunks_per_doc > 1, the vector-pool documents' further passages as well.
    # One query for both. A document with no chunks at all keeps none.
    wanted = [
        document_id for document_id in ranked if chunks_per_doc > 1 or document_id not in best_chunk
    ]
    nearest = await _chunks_per_document(
        session, conditions, query_embedding, wanted, chunks_per_doc
    )

    hits: list[SemanticHit] = []
    for document_id in ranked:
        document = by_id.get(document_id)
        if document is None:
            continue
        passages = nearest.get(document_id, [])
        chunk = best_chunk.get(document_id) or (passages[0] if passages else None)
        chunk_text = chunk[1] if chunk else None
        if passages:
            chunk_texts: tuple[str, ...] = tuple(text for _, text, _ in passages)
        elif chunk_text is not None:
            chunk_texts = (chunk_text,)
        else:
            chunk_texts = ()
        hits.append(
            SemanticHit(
                document=document,
                score=scores[document_id],
                chunk_index=chunk[0] if chunk else None,
                chunk_text=chunk_text,
                page_number=chunk[2] if chunk else None,
                chunk_texts=chunk_texts,
            )
        )
    return hits


@dataclass(frozen=True, slots=True)
class SearchCoverage:
    """What a content search could see, beside what it returned.

    ``matched`` and ``unembedded`` are :class:`SearchReach`'s counts over the
    call's filters; ``returned`` is how many hits came back. ``matched: 0``
    means the filters excluded everything; ``matched: 40, returned: 0`` means
    those 40 documents do not say this; a non-zero ``unembedded`` means part
    of the answer is missing because documents were never indexed.
    """

    matched: int
    returned: int
    unembedded: int


@dataclass(frozen=True, slots=True)
class HybridSearchResult:
    """The hits of one :func:`hybrid_search` call and their coverage."""

    hits: list[SemanticHit]
    coverage: SearchCoverage


async def hybrid_search(
    session: AsyncSession,
    *,
    query: str,
    query_embedding: Sequence[float],
    filters: DocumentFilters,
    top_k: int,
    chunks_per_doc: int,
) -> HybridSearchResult:
    """Content search for a caller that reports its result to a model.

    :func:`semantic_search` (vector + FTS, fused with RRF) plus the
    :class:`SearchCoverage` of ``filters``, which is what lets a model tell
    "the archive does not say this" from "the documents were never indexed".
    Shared by Ask's ``semantic_search`` tool and the MCP ``semantic_search``
    tool. The caller embeds ``query`` itself (``embedding.embed_query``) and
    handles the embedding service being down.
    """
    hits = await semantic_search(
        session,
        query=query,
        query_embedding=query_embedding,
        filters=filters,
        top_k=top_k,
        chunks_per_doc=chunks_per_doc,
    )
    reach = await search_reach(session, filters)
    return HybridSearchResult(
        hits=hits,
        coverage=SearchCoverage(
            matched=reach.matched, returned=len(hits), unembedded=reach.unembedded
        ),
    )
