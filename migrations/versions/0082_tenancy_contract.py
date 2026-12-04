"""The tenancy contract: household-only keys, a household default, jobs that name it

Revision ID: 0082
Revises: 0063

The contract step of the households migration (expand, code, contract). Every
image that runs against the result writes each row's household itself, so what
was kept for the image before households can go.

* **The 28 single-column foreign keys between household tables.** Migration
  0047 gave each a composite twin, ``(household_id, <column>) REFERENCES
  <parent> (household_id, id)``, with the same ``ON DELETE``. The composite key
  holds wherever the single one does, and refuses a reference to another
  household's row as well, so the single one only doubled the checks. The
  upgrade refuses, and changes nothing, when a twin is missing.
* **``DEFAULT 1`` on ``household_id``.** The 34 tables that have it now take
  ``DEFAULT app_household_id()``: the household of the transaction (0049). A
  row written with no ``household_id`` lands in the household the transaction
  works in, and with none set it is refused (``NOT NULL``) rather than filed
  into household 1. This covers a link table the ORM writes with its two
  references only, and an ``INSERT`` written as SQL.
* **Waiting jobs that do not name their household.** A household task's job
  now has to (``library.jobs``). A ``todo`` or ``doing`` job of one, queued
  without ``household_id``, takes it from the row it acts on: its document,
  held email or household export. A ``doing`` job is included because a failed
  attempt goes back to ``todo`` with the same arguments. A ``todo`` job whose
  row is gone has no household to take: it is cancelled, as Procrastinate's
  own ``cancel`` does it, since it could only have failed. A ``doing`` one is
  left to finish as it was. Neither stops the migration.

The 11 instance-wide uniques the plan put here went earlier: 0050, 0051 and
0052 dropped them. While any of them is back, signup refuses to start
(``library.accounts.signup.GLOBAL_UNIQUES``).

``downgrade`` puts back the single-column keys and ``DEFAULT 1``, and leaves
the jobs' arguments: the previous image reads ``household_id`` when it is there.
It does not refuse when a second household holds data, but going back past
0052 does: the instance-wide uniques cannot come back once two households hold
the same name. Then restore from a backup.
"""

import logging
from collections.abc import Sequence

from alembic import op
from sqlalchemy import text

revision: str = "0082"
down_revision: str | None = "0063"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

logger = logging.getLogger("alembic.runtime.migration")

#: ``(table, single-column key, its definition, its composite twin)``. The
#: definition is ``pg_get_constraintdef`` at 0063, so the downgrade makes the
#: same key again.
SUPERSEDED_KEYS: tuple[tuple[str, str, str, str], ...] = (
    (
        "ask_turns",
        "fk_ask_turns_thread_id_ask_threads",
        "FOREIGN KEY (thread_id) REFERENCES ask_threads(id) ON DELETE CASCADE",
        "fk_ask_turns_household_id_thread_id_ask_threads",
    ),
    (
        "document_chunks",
        "fk_document_chunks_comment_id_document_comments",
        "FOREIGN KEY (comment_id) REFERENCES document_comments(id) ON DELETE CASCADE",
        "fk_document_chunks_household_id_comment_id_document_comments",
    ),
    (
        "document_chunks",
        "fk_document_chunks_document_id_documents",
        "FOREIGN KEY (document_id) REFERENCES documents(id) ON DELETE CASCADE",
        "fk_document_chunks_household_id_document_id_documents",
    ),
    (
        "document_comments",
        "fk_document_comments_document_id_documents",
        "FOREIGN KEY (document_id) REFERENCES documents(id) ON DELETE CASCADE",
        "fk_document_comments_household_id_document_id_documents",
    ),
    (
        "document_labels",
        "fk_document_labels_document_id_documents",
        "FOREIGN KEY (document_id) REFERENCES documents(id) ON DELETE CASCADE",
        "fk_document_labels_household_id_document_id_documents",
    ),
    (
        "document_labels",
        "fk_document_labels_facet_id_facets",
        "FOREIGN KEY (facet_id) REFERENCES facets(id) ON DELETE RESTRICT",
        "fk_document_labels_household_id_facet_id_facets",
    ),
    (
        "document_matters",
        "fk_document_matters_document_id_documents",
        "FOREIGN KEY (document_id) REFERENCES documents(id) ON DELETE CASCADE",
        "fk_document_matters_household_id_document_id_documents",
    ),
    (
        "document_matters",
        "fk_document_matters_matter_id_matters",
        "FOREIGN KEY (matter_id) REFERENCES matters(id) ON DELETE CASCADE",
        "fk_document_matters_household_id_matter_id_matters",
    ),
    (
        "document_pages",
        "fk_document_pages_document_id_documents",
        "FOREIGN KEY (document_id) REFERENCES documents(id) ON DELETE CASCADE",
        "fk_document_pages_household_id_document_id_documents",
    ),
    (
        "document_projects",
        "fk_document_projects_document_id_documents",
        "FOREIGN KEY (document_id) REFERENCES documents(id) ON DELETE CASCADE",
        "fk_document_projects_household_id_document_id_documents",
    ),
    (
        "document_projects",
        "fk_document_projects_project_id_projects",
        "FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE",
        "fk_document_projects_household_id_project_id_projects",
    ),
    (
        "document_tags",
        "fk_document_tags_document_id_documents",
        "FOREIGN KEY (document_id) REFERENCES documents(id) ON DELETE CASCADE",
        "fk_document_tags_household_id_document_id_documents",
    ),
    (
        "document_tags",
        "fk_document_tags_tag_id_tags",
        "FOREIGN KEY (tag_id) REFERENCES tags(id) ON DELETE CASCADE",
        "fk_document_tags_household_id_tag_id_tags",
    ),
    (
        "documents",
        "fk_documents_kind_id_kinds",
        "FOREIGN KEY (kind_id) REFERENCES kinds(id) ON DELETE SET NULL",
        "fk_documents_household_id_kind_id_kinds",
    ),
    (
        "documents",
        "fk_documents_recipient_id_recipients",
        "FOREIGN KEY (recipient_id) REFERENCES recipients(id) ON DELETE SET NULL",
        "fk_documents_household_id_recipient_id_recipients",
    ),
    (
        "documents",
        "fk_documents_sender_id_senders",
        "FOREIGN KEY (sender_id) REFERENCES senders(id) ON DELETE SET NULL",
        "fk_documents_household_id_sender_id_senders",
    ),
    (
        "facet_value_aliases",
        "fk_facet_value_aliases_facet_value_id_facet_values",
        "FOREIGN KEY (facet_value_id) REFERENCES facet_values(id) ON DELETE CASCADE",
        "fk_facet_value_aliases_household_id_facet_value_id_facet_values",
    ),
    (
        "facet_value_suggestions",
        "fk_facet_value_suggestions_document_id_documents",
        "FOREIGN KEY (document_id) REFERENCES documents(id) ON DELETE CASCADE",
        "fk_facet_value_suggestions_household_id_document_id_documents",
    ),
    (
        "facet_value_suggestions",
        "fk_facet_value_suggestions_facet_id_facets",
        "FOREIGN KEY (facet_id) REFERENCES facets(id) ON DELETE CASCADE",
        "fk_facet_value_suggestions_household_id_facet_id_facets",
    ),
    (
        "facet_values",
        "fk_facet_values_facet_id_facets",
        "FOREIGN KEY (facet_id) REFERENCES facets(id) ON DELETE RESTRICT",
        "fk_facet_values_household_id_facet_id_facets",
    ),
    (
        "facet_values",
        "fk_facet_values_parent_id_facet_values",
        "FOREIGN KEY (parent_id) REFERENCES facet_values(id) ON DELETE RESTRICT",
        "fk_facet_values_household_id_parent_id_facet_values",
    ),
    (
        "ingestion_events",
        "fk_ingestion_events_document_id_documents",
        "FOREIGN KEY (document_id) REFERENCES documents(id) ON DELETE CASCADE",
        "fk_ingestion_events_household_id_document_id_documents",
    ),
    (
        "line_labels",
        "fk_line_labels_facet_id_facets",
        "FOREIGN KEY (facet_id) REFERENCES facets(id) ON DELETE RESTRICT",
        "fk_line_labels_household_id_facet_id_facets",
    ),
    (
        "line_labels",
        "fk_line_labels_line_id_spend_lines",
        "FOREIGN KEY (line_id) REFERENCES spend_lines(id) ON DELETE CASCADE",
        "fk_line_labels_household_id_line_id_spend_lines",
    ),
    (
        "note_versions",
        "fk_note_versions_document_id_documents",
        "FOREIGN KEY (document_id) REFERENCES documents(id) ON DELETE CASCADE",
        "fk_note_versions_household_id_document_id_documents",
    ),
    (
        "payment_overrides",
        "fk_payment_overrides_doc_a_documents",
        "FOREIGN KEY (doc_a) REFERENCES documents(id) ON DELETE CASCADE",
        "fk_payment_overrides_household_id_doc_a_documents",
    ),
    (
        "payment_overrides",
        "fk_payment_overrides_doc_b_documents",
        "FOREIGN KEY (doc_b) REFERENCES documents(id) ON DELETE CASCADE",
        "fk_payment_overrides_household_id_doc_b_documents",
    ),
    (
        "spend_lines",
        "fk_spend_lines_document_id_documents",
        "FOREIGN KEY (document_id) REFERENCES documents(id) ON DELETE CASCADE",
        "fk_spend_lines_household_id_document_id_documents",
    ),
)

#: Every table whose ``household_id`` defaults to 1 at 0063.
DEFAULT_TABLES: tuple[str, ...] = (
    "ask_threads",
    "ask_turns",
    "charts",
    "document_chunks",
    "document_comments",
    "document_labels",
    "document_matters",
    "document_pages",
    "document_projects",
    "document_tags",
    "documents",
    "email_selection_traces",
    "facet_value_aliases",
    "facet_value_suggestions",
    "facet_values",
    "facets",
    "held_emails",
    "household_email_senders",
    "household_email_tokens",
    "household_exports",
    "household_invites",
    "household_pdf_passwords",
    "ingestion_events",
    "kinds",
    "line_labels",
    "matters",
    "note_versions",
    "payment_overrides",
    "projects",
    "recipients",
    "saved_views",
    "senders",
    "spend_lines",
    "tags",
)

#: Each household task: the argument naming its row, and the row's table.
HOUSEHOLD_TASKS: dict[str, tuple[str, str]] = {
    "library.jobs.process_document": ("document_id", "documents"),
    "library.jobs.generate_thumbnail": ("document_id", "documents"),
    "library.jobs.extract_document": ("document_id", "documents"),
    "library.jobs.classify_document_matters": ("document_id", "documents"),
    "library.jobs.embed_document": ("document_id", "documents"),
    "library.jobs.markdown_document": ("document_id", "documents"),
    "library.jobs.ingest_held_email": ("held_email_id", "held_emails"),
    "library.jobs.export_household": ("export_id", "household_exports"),
}

_MISSING_TWINS = text(
    "SELECT name FROM unnest(CAST(:names AS text[])) AS name "
    "WHERE NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = name AND contype = 'f') "
    "ORDER BY name"
)

# Identifiers from the constants above, not input: these take no bind parameters.
_BACKFILL = """
UPDATE procrastinate_jobs AS job
SET args = job.args || jsonb_build_object('household_id', parent.household_id)
FROM {table} AS parent
WHERE job.task_name = :task
  AND job.status IN ('todo', 'doing')
  AND job.args ->> 'household_id' IS NULL
  AND job.args ->> '{argument}' ~ '^[0-9]+$'
  AND parent.id = CAST(job.args ->> '{argument}' AS bigint)
"""

_CANCEL_UNRESOLVED = text(
    "UPDATE procrastinate_jobs SET status = 'cancelled' "
    "WHERE task_name = ANY(CAST(:tasks AS text[])) AND status = 'todo' "
    "AND args ->> 'household_id' IS NULL "
    "RETURNING id, task_name"
)


def upgrade() -> None:
    bind = op.get_bind()
    twins = [twin for _, _, _, twin in SUPERSEDED_KEYS]
    missing = bind.execute(_MISSING_TWINS, {"names": twins}).scalars().all()
    if missing:
        raise RuntimeError(
            "0082 drops the single-column keys between household tables only beside their "
            f"composite twins, and these are missing: {', '.join(missing)}. Nothing was changed."
        )
    for table, key, _, _ in SUPERSEDED_KEYS:
        op.execute(f"ALTER TABLE {table} DROP CONSTRAINT {key}")
    for table in DEFAULT_TABLES:
        op.execute(f"ALTER TABLE {table} ALTER COLUMN household_id SET DEFAULT app_household_id()")
    for task, (argument, table) in HOUSEHOLD_TASKS.items():
        result = bind.execute(
            text(_BACKFILL.format(table=table, argument=argument)), {"task": task}
        )
        if result.rowcount:
            logger.info(
                "0082: %s waiting %s job(s) now name their household", result.rowcount, task
            )
    cancelled = bind.execute(_CANCEL_UNRESOLVED, {"tasks": list(HOUSEHOLD_TASKS)}).all()
    for job_id, task in cancelled:
        logger.warning("0082: cancelled job %s (%s): the row it acts on is gone", job_id, task)


def downgrade() -> None:
    for table in DEFAULT_TABLES:
        op.execute(f"ALTER TABLE {table} ALTER COLUMN household_id SET DEFAULT 1")
    for table, key, definition, _ in SUPERSEDED_KEYS:
        op.execute(f"ALTER TABLE {table} ADD CONSTRAINT {key} {definition}")
