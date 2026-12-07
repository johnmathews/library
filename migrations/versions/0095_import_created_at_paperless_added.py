"""Paperless imports are dated by when they were added to Paperless

Revision ID: 0095
Revises: 0094

``documents.created_at`` is when a document was added to the archive: the
``added_date`` sort, the document page's "Date added to library" and the
documents-over-time series all read it (ADR 0004). A Paperless import was
given the day of the import instead, so its whole history landed in one
month. Its real added date survived the import in ``extra.paperless.added``.

Upgrade copies that date into ``created_at`` for every ``source = 'import'``
document whose value is an ISO-8601 timestamp with an offset that Postgres
can read. A missing or unreadable value leaves the row as it was, so one bad
value cannot fail the deploy: a value shaped right but impossible, such as
month 13, is read by a helper function that answers NULL instead of raising,
and the helper is dropped again before the migration ends. Documents from
other sources are never moved, whatever their ``extra`` holds.

Downgrade puts back the import day: the ``created_at`` of each such
document's first ingestion event, which the import wrote at the same moment
as the row.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0095"
down_revision: str | None = "0094"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: An ISO-8601 timestamp with an explicit offset, as Paperless's API writes it.
#: Anything else is left alone rather than guessed at.
ISO_WITH_OFFSET: str = r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?([+-]\d{2}:\d{2}|Z)$"


#: Reads a Paperless ``added`` value, or answers NULL: for anything but the
#: shape above, and for a value of that shape no calendar has (a cast that
#: raises would abort the whole UPDATE, and the deploy with it).
READ_ADDED: str = "public.migration_0095_paperless_added"


def _create_reader() -> None:
    op.execute(
        f"""
        CREATE FUNCTION {READ_ADDED}(value text) RETURNS timestamptz
        LANGUAGE plpgsql IMMUTABLE AS $body$
        BEGIN
            IF value IS NULL OR value !~ '{ISO_WITH_OFFSET}' THEN
                RETURN NULL;
            END IF;
            RETURN CAST(value AS timestamptz);
        EXCEPTION WHEN data_exception THEN
            RETURN NULL;
        END
        $body$
        """
    )


def _drop_reader() -> None:
    op.execute(f"DROP FUNCTION {READ_ADDED}(text)")


def _added(table: str) -> str:
    return f"{READ_ADDED}({table}.extra -> 'paperless' ->> 'added')"


def _moved(table: str) -> str:
    """The documents this migration moves, in both directions."""
    return f"{table}.source = 'import' AND {_added(table)} IS NOT NULL"


def upgrade() -> None:
    _create_reader()
    op.execute(
        f"""
        UPDATE documents
        SET created_at = {_added("documents")}
        WHERE {_moved("documents")}
        """
    )
    _drop_reader()


def downgrade() -> None:
    _create_reader()
    op.execute(
        f"""
        UPDATE documents AS d
        SET created_at = first_event.created_at
        FROM (
            SELECT document_id, min(created_at) AS created_at
            FROM ingestion_events
            GROUP BY document_id
        ) AS first_event
        WHERE first_event.document_id = d.id AND {_moved("d")}
        """
    )
    _drop_reader()
