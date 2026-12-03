"""Money per household: household-filtered money views; chart names unique per household

Revision ID: 0051
Revises: 0050

Two changes (docs/money-facts.md §4.4, docs/charts.md §2.4).

**The three money views answer for one household.** ``payment_edges``,
``payments`` and ``spend_facts`` are recreated with:

* ``household_id = app_household_id()`` on every table they read, at the top
  level of each CTE: both sides of the ``pairs`` and ``sym`` self-joins, the
  documents ``payments`` starts its closure from, the ``MERGE`` overrides and
  their documents, and in ``spend_facts`` the documents, spend lines, document
  and line labels, facets and facet values. A correlated ``EXISTS`` matches
  the household of the row it is correlated with instead, which is already
  filtered.
* ``household_id`` equality beside the id on every join between two tables
  or CTEs, ``pairs`` and ``sym`` included, so documents of two households
  never pair even through a sender id both point at.
* ``household_id`` as each view's last column. ``payments`` joins
  ``payment_edges``, and ``spend_facts`` joins ``payments``, on it as well as
  the document.
* ``security_invoker``, as 0049 set, now given in ``CREATE VIEW`` itself.

Every other column keeps its name, type and place, and the rules, ranking and
label merge are unchanged (0034 and 0042 explain them). Row-level security
already limits these tables for the app role; written into the views, the
household holds on a role that bypasses row-level security as well, and with
no household set (``app_household_id()`` is ``NULL``) the views return no rows
on any role, the owner included.

**A chart's name is unique per household.** ``uq_charts_name``, the
instance-wide ``UNIQUE (name)``, is dropped. 0047 added
``uq_charts_household_id_name`` beside it, and it stays; the upgrade checks it
is there first and refuses otherwise, as 0050 does for its keys. Nothing names
``uq_charts_name`` in an ``ON CONFLICT``.

``downgrade`` recreates the views as 0049 left them (0034's ``payment_edges``
and ``payments``, 0042's ``spend_facts``, each ``security_invoker``), from SQL
copied below rather than imported, and recreates ``uq_charts_name``. **It fails
once two households have a chart of the same name**, which this migration
exists to allow: the unique cannot be built, and nothing changes. Past that
point the way back is a restore from backup.

ONE statement per ``op.execute``: Alembic runs over asyncpg, which prepares
each statement (see 0035).
"""

from collections.abc import Sequence

from alembic import op
from sqlalchemy import text

revision: str = "0051"
down_revision: str | None = "0050"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: ``(instance-wide unique, its per-household replacement from 0047)``.
REPLACED: tuple[str, str] = ("uq_charts_name", "uq_charts_household_id_name")

#: Dependants first: ``spend_facts`` reads ``payments``, which reads ``payment_edges``.
VIEWS_TOP_DOWN: tuple[str, ...] = ("spend_facts", "payments", "payment_edges")

PAYMENT_EDGES = """
CREATE VIEW payment_edges WITH (security_invoker = true) AS
WITH pairs AS (
  SELECT a.household_id, a.id AS a, b.id AS b, a.reference ra, b.reference rb,
         (a.document_date = b.document_date) AS same_day
  FROM documents a JOIN documents b
    ON b.household_id = a.household_id
   AND a.id < b.id
   AND a.sender_id = b.sender_id
   AND a.currency IS NOT DISTINCT FROM b.currency
   AND a.amount_total = b.amount_total
   AND (a.amount_kind IS DISTINCT FROM 'refund') = (b.amount_kind IS DISTINCT FROM 'refund')
  WHERE a.household_id = app_household_id() AND b.household_id = app_household_id()
    AND a.deleted_at IS NULL AND b.deleted_at IS NULL
    AND a.amount_total IS NOT NULL AND a.sender_id IS NOT NULL
),
-- R3's directional mutual-nearest ranking, unchanged from 0034 but for the
-- household: see 0034 and docs/money-facts.md §4.1.
sym AS (
  SELECT d.household_id, d.id AS due, m.id AS made,
         CASE WHEN m.document_date >= d.document_date
              THEN m.document_date - d.document_date
              ELSE 1000 + (d.document_date - m.document_date) END AS rank
  FROM documents d JOIN documents m
    ON m.household_id = d.household_id
   AND d.sender_id = m.sender_id
   AND d.currency IS NOT DISTINCT FROM m.currency AND d.amount_total = m.amount_total
   AND d.amount_kind = 'payment_due' AND m.amount_kind = 'payment_made'
  WHERE d.household_id = app_household_id() AND m.household_id = app_household_id()
    AND d.deleted_at IS NULL AND m.deleted_at IS NULL
    AND d.amount_total IS NOT NULL AND d.sender_id IS NOT NULL
    AND abs(m.document_date - d.document_date) <= 60
    AND NOT (d.reference IS NOT NULL AND m.reference IS NOT NULL AND d.reference <> m.reference)
),
best_due  AS (SELECT household_id, due,  min(rank) AS g FROM sym GROUP BY household_id, due),
best_made AS (SELECT household_id, made, min(rank) AS g FROM sym GROUP BY household_id, made),
mutual AS (
  SELECT s.household_id, least(s.due, s.made) AS a, greatest(s.due, s.made) AS b
  FROM sym s
  JOIN best_due  bd ON bd.household_id = s.household_id AND bd.due  = s.due  AND bd.g = s.rank
  JOIN best_made bm ON bm.household_id = s.household_id AND bm.made = s.made AND bm.g = s.rank
), ruled AS (
  SELECT p.household_id, p.a, p.b, CASE
    WHEN p.ra IS NOT NULL AND p.rb IS NOT NULL AND p.ra <> p.rb THEN NULL
    WHEN p.ra IS NOT NULL AND p.ra = p.rb                       THEN 'R2'
    WHEN p.same_day                                             THEN 'R1'
    WHEN m.a IS NOT NULL                                        THEN 'R3'
    ELSE NULL END AS rule
  FROM pairs p
  LEFT JOIN mutual m ON m.household_id = p.household_id AND m.a = p.a AND m.b = p.b)
SELECT a, b, rule, household_id FROM ruled
WHERE rule IS NOT NULL
  AND NOT EXISTS (
    SELECT 1 FROM payment_overrides o
    WHERE o.household_id = ruled.household_id
      AND o.kind='SPLIT' AND o.doc_a=ruled.a AND o.doc_b=ruled.b)
UNION
-- The latest correction on a pair wins; a tie falls to the SPLIT (0034).
SELECT o.doc_a, o.doc_b, 'OVERRIDE', o.household_id
FROM payment_overrides o
JOIN documents da ON da.household_id = o.household_id AND da.id = o.doc_a
JOIN documents db ON db.household_id = o.household_id AND db.id = o.doc_b
WHERE o.household_id = app_household_id()
  AND da.household_id = app_household_id() AND db.household_id = app_household_id()
  AND o.kind='MERGE' AND da.deleted_at IS NULL AND db.deleted_at IS NULL
  AND NOT EXISTS (SELECT 1 FROM payment_overrides s
                  WHERE s.household_id = o.household_id
                    AND s.kind='SPLIT' AND s.doc_a=o.doc_a AND s.doc_b=o.doc_b
                    AND s.created_at >= o.created_at)
"""

PAYMENTS = """
CREATE VIEW payments WITH (security_invoker = true) AS
WITH RECURSIVE bidir AS (
  SELECT household_id, a, b FROM payment_edges
  UNION
  SELECT household_id, b, a FROM payment_edges),
reach(household_id, doc, member) AS (
  SELECT household_id, id, id FROM documents
  WHERE household_id = app_household_id() AND deleted_at IS NULL
  UNION
  SELECT r.household_id, r.doc, e.b FROM reach r
  JOIN bidir e ON e.household_id = r.household_id AND e.a = r.member)
SELECT doc AS document_id, min(member) AS payment_id, household_id
FROM reach GROUP BY household_id, doc
"""

SPEND_FACTS = """
CREATE VIEW spend_facts WITH (security_invoker = true) AS
WITH doc_labels AS (
  SELECT dl.household_id, dl.document_id, jsonb_object_agg(f.key, fv.key) AS labels
  FROM document_labels dl
  JOIN facets f ON f.household_id = dl.household_id AND f.id = dl.facet_id
  JOIN facet_values fv ON fv.household_id = dl.household_id AND fv.id = dl.facet_value_id
  WHERE dl.household_id = app_household_id()
    AND f.household_id = app_household_id() AND fv.household_id = app_household_id()
  GROUP BY dl.household_id, dl.document_id
),
line_lbls AS (
  SELECT ll.household_id, ll.line_id, jsonb_object_agg(f.key, fv.key) AS labels
  FROM line_labels ll
  JOIN facets f ON f.household_id = ll.household_id AND f.id = ll.facet_id
  JOIN facet_values fv ON fv.household_id = ll.household_id AND fv.id = ll.facet_value_id
  WHERE ll.household_id = app_household_id()
    AND f.household_id = app_household_id() AND fv.household_id = app_household_id()
  GROUP BY ll.household_id, ll.line_id
),
eligible AS (
  SELECT d.id, d.sender_id, d.document_date, d.amount_total, d.currency,
         d.amount_kind, d.reference, p.payment_id,
         EXISTS (SELECT 1 FROM spend_lines sl
                 WHERE sl.household_id = d.household_id AND sl.document_id = d.id) AS has_lines,
         d.household_id
  FROM documents d
  JOIN payments p ON p.household_id = d.household_id AND p.document_id = d.id
  WHERE d.household_id = app_household_id()
    AND d.deleted_at IS NULL AND d.amount_total IS NOT NULL
),
-- The one copy of the twin order (0042). `payment_id` is a document id, and a
-- payment's documents are all in one household, so it partitions by household too.
ranked AS (
  SELECT e.*, row_number() OVER (
           PARTITION BY e.payment_id
           ORDER BY e.has_lines DESC,
                    COALESCE(e.amount_kind = 'payment_made', false) DESC,
                    e.id ASC
         ) AS rank
  FROM eligible e
),
-- Read from the label tables, not by unpacking `doc_labels` with `jsonb_each`:
-- a set-returning call lifts the estimate over `jit_above_cost` (0042).
group_labels AS (
  SELECT r.payment_id, r.rank, f.key AS facet, fv.key AS value
  FROM ranked r
  JOIN document_labels dl ON dl.household_id = r.household_id AND dl.document_id = r.id
  JOIN facets f ON f.household_id = dl.household_id AND f.id = dl.facet_id
  JOIN facet_values fv ON fv.household_id = dl.household_id AND fv.id = dl.facet_value_id
  WHERE dl.household_id = app_household_id()
    AND f.household_id = app_household_id() AND fv.household_id = app_household_id()
),
inherited AS (
  SELECT payment_id, jsonb_object_agg(facet, value) AS labels
  FROM (
    SELECT DISTINCT ON (payment_id, facet) payment_id, facet, value
    FROM group_labels
    WHERE rank > 1
    ORDER BY payment_id, facet, rank
  ) best
  GROUP BY payment_id
),
conflicted AS (
  SELECT DISTINCT payment_id
  FROM group_labels
  GROUP BY payment_id, facet
  HAVING count(DISTINCT value) > 1
),
twins AS (
  SELECT r.payment_id, array_agg(dl.labels ORDER BY r.rank) AS labels
  FROM ranked r
  JOIN doc_labels dl ON dl.household_id = r.household_id AND dl.document_id = r.id
  WHERE r.rank > 1
  GROUP BY r.payment_id
),
merged AS (
  SELECT r.*, r.rank = 1 AS is_canonical,
         CASE WHEN r.rank = 1 THEN COALESCE(i.labels, '{}'::jsonb)
              ELSE '{}'::jsonb END AS inherited,
         (r.rank = 1 AND c.payment_id IS NOT NULL) AS label_conflict,
         CASE WHEN r.rank = 1 THEN COALESCE(t.labels, '{}'::jsonb[])
              ELSE '{}'::jsonb[] END AS twin_labels
  FROM ranked r
  LEFT JOIN inherited i ON i.payment_id = r.payment_id
  LEFT JOIN conflicted c ON c.payment_id = r.payment_id
  LEFT JOIN twins t ON t.payment_id = r.payment_id
)
SELECT m.id AS document_id, NULL::bigint AS line_id, m.payment_id, m.is_canonical,
       m.sender_id, m.document_date AS date, m.amount_total AS amount, m.currency,
       m.amount_kind, m.reference,
       m.inherited || COALESCE(dl.labels, '{}'::jsonb) AS labels,
       m.label_conflict, m.twin_labels, m.rank AS twin_rank, m.household_id
FROM merged m
LEFT JOIN doc_labels dl ON dl.household_id = m.household_id AND dl.document_id = m.id
WHERE NOT m.has_lines
UNION ALL
SELECT m.id, sl.id, m.payment_id, m.is_canonical,
       m.sender_id, m.document_date, sl.amount, m.currency,
       m.amount_kind, m.reference,
       m.inherited || COALESCE(dl.labels, '{}'::jsonb) || COALESCE(ll.labels, '{}'::jsonb),
       m.label_conflict, m.twin_labels, m.rank, m.household_id
FROM merged m
JOIN spend_lines sl ON sl.household_id = m.household_id AND sl.document_id = m.id
LEFT JOIN doc_labels dl ON dl.household_id = m.household_id AND dl.document_id = m.id
LEFT JOIN line_lbls ll ON ll.household_id = sl.household_id AND ll.line_id = sl.id
WHERE m.has_lines AND sl.household_id = app_household_id()
"""

#: Created in this order, after dropping in :data:`VIEWS_TOP_DOWN`.
VIEWS: tuple[str, ...] = (PAYMENT_EDGES, PAYMENTS, SPEND_FACTS)

# --- 0049's views, for the downgrade ------------------------------------------
# 0034's payment_edges (with the sign guard) and payments, and 0042's
# spend_facts, copied verbatim (comments included): a migration must not change
# when an earlier one is edited. 0049 then made each `security_invoker`.

_PAYMENT_EDGES_0034 = """
CREATE VIEW payment_edges AS
WITH pairs AS (
  SELECT a.id AS a, b.id AS b, a.reference ra, b.reference rb,
         (a.document_date = b.document_date) AS same_day
  FROM documents a JOIN documents b
    ON a.id < b.id
   AND a.sender_id = b.sender_id
   AND a.currency IS NOT DISTINCT FROM b.currency
   AND a.amount_total = b.amount_total
    AND (a.amount_kind IS DISTINCT FROM 'refund') = (b.amount_kind IS DISTINCT FROM 'refund')
  WHERE a.deleted_at IS NULL AND b.deleted_at IS NULL
    AND a.amount_total IS NOT NULL AND a.sender_id IS NOT NULL
),
-- R3 pairs only MUTUAL NEAREST complementary partners, and "nearest" here is
-- DIRECTIONAL: a payment follows the thing it pays. A recurring same-amount
-- charge documented as invoice-then-receipt puts every cycle's receipt inside
-- 60 days of the NEXT cycle's invoice as well as its own, so an R3 that fires
-- on every complementary pair in the window chains cycle to cycle and the
-- recursive closure below collapses a whole subscription history into one
-- payment. Ranking those candidates by UNSIGNED gap does not separate them:
-- on a 1st/16th cadence both gaps are 15 days, the tie readmits the
-- cross-cycle edge, and twelve cycles come back as nine payments; and in a
-- short February the next cycle's invoice is 13 days from the receipt against
-- its own invoice's 15, so the wrong pair wins outright.
--
-- `sym` is therefore keyed (due, made) rather than being a symmetric
-- self-join, so direction is expressible at all. It ranks a receipt dated on
-- or after its invoice by the days between the two, and a receipt dated
-- before it by 1000 + that distance. The offset exceeds the 60-day window, so
-- EVERY forward candidate outranks EVERY backward one and a backward match is
-- used only where no forward one exists — which is what still merges a
-- prepayment. `best_due`/`best_made` take each document's minimum rank and
-- `mutual` keeps the pairs where the two agree.
--
-- `sym` also excludes VETO'd pairs. A document whose reference contradicts a
-- neighbour's can never merge with it, so letting it hold that neighbour's
-- nearest slot would do nothing but suppress a legitimate merge.
sym AS (
  SELECT d.id AS due, m.id AS made,
         CASE WHEN m.document_date >= d.document_date
              THEN m.document_date - d.document_date
              ELSE 1000 + (d.document_date - m.document_date) END AS rank
  FROM documents d JOIN documents m
    ON d.sender_id = m.sender_id
   AND d.currency IS NOT DISTINCT FROM m.currency AND d.amount_total = m.amount_total
   AND d.amount_kind = 'payment_due' AND m.amount_kind = 'payment_made'
  WHERE d.deleted_at IS NULL AND m.deleted_at IS NULL
    AND d.amount_total IS NOT NULL AND d.sender_id IS NOT NULL
    AND abs(m.document_date - d.document_date) <= 60
    AND NOT (d.reference IS NOT NULL AND m.reference IS NOT NULL AND d.reference <> m.reference)
),
best_due  AS (SELECT due,  min(rank) AS g FROM sym GROUP BY due),
best_made AS (SELECT made, min(rank) AS g FROM sym GROUP BY made),
mutual AS (
  SELECT least(s.due, s.made) AS a, greatest(s.due, s.made) AS b
  FROM sym s
  JOIN best_due  bd ON bd.due  = s.due  AND bd.g = s.rank
  JOIN best_made bm ON bm.made = s.made AND bm.g = s.rank
), ruled AS (
  SELECT p.a, p.b, CASE
    WHEN p.ra IS NOT NULL AND p.rb IS NOT NULL AND p.ra <> p.rb THEN NULL
    WHEN p.ra IS NOT NULL AND p.ra = p.rb                       THEN 'R2'
    WHEN p.same_day                                             THEN 'R1'
    WHEN m.a IS NOT NULL                                        THEN 'R3'
    ELSE NULL END AS rule
  FROM pairs p LEFT JOIN mutual m ON m.a=p.a AND m.b=p.b)
SELECT a, b, rule FROM ruled
WHERE rule IS NOT NULL
  AND NOT EXISTS (
    SELECT 1 FROM payment_overrides o
    WHERE o.kind='SPLIT' AND o.doc_a=ruled.a AND o.doc_b=ruled.b)
UNION
-- The LATEST correction on a pair wins. The rule-derived arm above is
-- suppressed by any SPLIT at all; this arm re-adds the edge explicitly when
-- the MERGE is the more recent of the two, which is how a MERGE undoes a
-- SPLIT. Without the NOT EXISTS here the guard applied to the rule arm only,
-- so a SPLIT recorded AFTER a MERGE changed nothing: the override edge
-- survived, the pair stayed merged, and "Not the same payment" answered 200
-- while doing nothing at all. A tie (identical timestamps) falls to the
-- SPLIT: not merging is the safe direction.
SELECT o.doc_a, o.doc_b, 'OVERRIDE'
FROM payment_overrides o
JOIN documents da ON da.id = o.doc_a
JOIN documents db ON db.id = o.doc_b
WHERE o.kind='MERGE' AND da.deleted_at IS NULL AND db.deleted_at IS NULL
  AND NOT EXISTS (SELECT 1 FROM payment_overrides s
                  WHERE s.kind='SPLIT' AND s.doc_a=o.doc_a AND s.doc_b=o.doc_b
                    AND s.created_at >= o.created_at)
"""

_PAYMENTS_0034 = """
CREATE VIEW payments AS
WITH RECURSIVE bidir AS (
  SELECT a, b FROM payment_edges UNION SELECT b, a FROM payment_edges),
reach(doc, member) AS (
  SELECT id, id FROM documents WHERE deleted_at IS NULL
  UNION
  SELECT r.doc, e.b FROM reach r JOIN bidir e ON e.a = r.member)
SELECT doc AS document_id, min(member) AS payment_id FROM reach GROUP BY doc
"""

_SPEND_FACTS_0042 = """
CREATE VIEW spend_facts AS
WITH doc_labels AS (
  SELECT dl.document_id, jsonb_object_agg(f.key, fv.key) AS labels
  FROM document_labels dl
  JOIN facets f ON f.id = dl.facet_id
  JOIN facet_values fv ON fv.id = dl.facet_value_id
  GROUP BY dl.document_id
),
line_lbls AS (
  SELECT ll.line_id, jsonb_object_agg(f.key, fv.key) AS labels
  FROM line_labels ll
  JOIN facets f ON f.id = ll.facet_id
  JOIN facet_values fv ON fv.id = ll.facet_value_id
  GROUP BY ll.line_id
),
-- Unchanged from 0035: the join to `payments` groups and excludes deleted
-- documents, and `deleted_at IS NULL` is the defence in depth beside it.
eligible AS (
  SELECT d.id, d.sender_id, d.document_date, d.amount_total, d.currency,
         d.amount_kind, d.reference, p.payment_id,
         EXISTS (SELECT 1 FROM spend_lines sl WHERE sl.document_id = d.id) AS has_lines
  FROM documents d
  JOIN payments p ON p.document_id = d.id
  WHERE d.deleted_at IS NULL AND d.amount_total IS NOT NULL
),
-- The one copy of the twin order: line-bearing first, then `payment_made`,
-- then the lowest id. Kept as the rank itself rather than only `= 1`, because
-- the label merge below orders twins by it, and exposed as `twin_rank` so
-- `structured_query._payment_choices` ranks a filtered subset by it instead of
-- restating the order. `e.id` is the last key, so no two documents of a
-- payment share a rank.
--
-- COALESCE(..., false) is load-bearing: `amount_kind = 'payment_made'` is
-- NULL for an undecided document and Postgres sorts NULLs FIRST under DESC.
ranked AS (
  SELECT e.*, row_number() OVER (
           PARTITION BY e.payment_id
           ORDER BY e.has_lines DESC,
                    COALESCE(e.amount_kind = 'payment_made', false) DESC,
                    e.id ASC
         ) AS rank
  FROM eligible e
),
-- One row per (document, facet) for every ranked document's DOCUMENT-level
-- labels. Line labels are left out on purpose: a twin labels the payment, and
-- one line of an itemised invoice is not the payment.
--
-- Read from the label tables, not by unpacking `doc_labels` with
-- `jsonb_each`: the planner estimates 100 rows per set-returning call, and on a
-- synthetic 4,000-document archive that estimate alone lifted every
-- `sum_amount` statement over `jit_above_cost`, adding ~0.3 s of JIT
-- compilation to each (measured: 1.3 s became 2.2 s per total).
group_labels AS (
  SELECT r.payment_id, r.rank, f.key AS facet, fv.key AS value
  FROM ranked r
  JOIN document_labels dl ON dl.document_id = r.id
  JOIN facets f ON f.id = dl.facet_id
  JOIN facet_values fv ON fv.id = dl.facet_value_id
),
-- What the canonical row inherits: on each facet, the best-ranked twin's
-- value. The canonical document's own labels are applied over this below, so
-- it wins wherever it has a value.
inherited AS (
  SELECT payment_id, jsonb_object_agg(facet, value) AS labels
  FROM (
    SELECT DISTINCT ON (payment_id, facet) payment_id, facet, value
    FROM group_labels
    WHERE rank > 1
    ORDER BY payment_id, facet, rank
  ) best
  GROUP BY payment_id
),
-- A payment whose documents give one facet two different values. Counted
-- across all of its documents, canonical included, so it covers both "the
-- receipt says supplies, the bill says services" and two twins disagreeing on
-- a facet the canonical document leaves blank.
conflicted AS (
  SELECT DISTINCT payment_id
  FROM group_labels
  GROUP BY payment_id, facet
  HAVING count(DISTINCT value) > 1
),
twins AS (
  SELECT r.payment_id, array_agg(dl.labels ORDER BY r.rank) AS labels
  FROM ranked r
  JOIN doc_labels dl ON dl.document_id = r.id
  WHERE r.rank > 1
  GROUP BY r.payment_id
),
-- The three joins only ever feed the canonical row: a non-canonical row keeps
-- its own labels, a false flag and no twin labels.
merged AS (
  SELECT r.*, r.rank = 1 AS is_canonical,
         CASE WHEN r.rank = 1 THEN COALESCE(i.labels, '{}'::jsonb)
              ELSE '{}'::jsonb END AS inherited,
         (r.rank = 1 AND c.payment_id IS NOT NULL) AS label_conflict,
         CASE WHEN r.rank = 1 THEN COALESCE(t.labels, '{}'::jsonb[])
              ELSE '{}'::jsonb[] END AS twin_labels
  FROM ranked r
  LEFT JOIN inherited i ON i.payment_id = r.payment_id
  LEFT JOIN conflicted c ON c.payment_id = r.payment_id
  LEFT JOIN twins t ON t.payment_id = r.payment_id
)
-- `||` on jsonb takes the RIGHT operand on a key collision, so each layer
-- overrides the one before it: inherited, then the document's own, then (in
-- the second arm) the line's own.
SELECT m.id AS document_id, NULL::bigint AS line_id, m.payment_id, m.is_canonical,
       m.sender_id, m.document_date AS date, m.amount_total AS amount, m.currency,
       m.amount_kind, m.reference,
       m.inherited || COALESCE(dl.labels, '{}'::jsonb) AS labels,
       m.label_conflict, m.twin_labels, m.rank AS twin_rank
FROM merged m
LEFT JOIN doc_labels dl ON dl.document_id = m.id
WHERE NOT m.has_lines
UNION ALL
SELECT m.id, sl.id, m.payment_id, m.is_canonical,
       m.sender_id, m.document_date, sl.amount, m.currency,
       m.amount_kind, m.reference,
       m.inherited || COALESCE(dl.labels, '{}'::jsonb) || COALESCE(ll.labels, '{}'::jsonb),
       m.label_conflict, m.twin_labels, m.rank
FROM merged m
JOIN spend_lines sl ON sl.document_id = m.id
LEFT JOIN doc_labels dl ON dl.document_id = m.id
LEFT JOIN line_lbls ll ON ll.line_id = sl.id
WHERE m.has_lines
"""

#: 0049's views, created in this order; each is then made ``security_invoker``.
VIEWS_0049: tuple[str, ...] = (_PAYMENT_EDGES_0034, _PAYMENTS_0034, _SPEND_FACTS_0042)


def _replacement_missing() -> bool:
    """Whether 0047's per-household chart-name unique is absent."""
    found = op.get_bind().execute(
        text(
            "SELECT 1 FROM pg_constraint "
            "WHERE conname = :name AND conrelid = CAST('charts' AS regclass)"
        ),
        {"name": REPLACED[1]},
    )
    return found.first() is None


def upgrade() -> None:
    if _replacement_missing():
        raise RuntimeError(
            f"0051 drops {REPLACED[0]} only beside its per-household replacement, and "
            f"{REPLACED[1]} is missing. Restore it (migration 0047) before upgrading."
        )
    op.drop_constraint(REPLACED[0], "charts", type_="unique")
    # A plain DROP, not CASCADE: nothing else depends on the views, and if
    # something ever does, failing here is better than dropping it silently.
    for view in VIEWS_TOP_DOWN:
        op.execute(f"DROP VIEW {view}")
    for statement in VIEWS:
        op.execute(statement)


def downgrade() -> None:
    for view in VIEWS_TOP_DOWN:
        op.execute(f"DROP VIEW {view}")
    for statement in VIEWS_0049:
        op.execute(statement)
    for view in reversed(VIEWS_TOP_DOWN):
        op.execute(f"ALTER VIEW {view} SET (security_invoker = true)")
    op.create_unique_constraint(REPLACED[0], "charts", ["name"])
