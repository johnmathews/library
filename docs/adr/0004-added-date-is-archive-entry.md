# "Added" is when a document entered the archive, and a Paperless import entered it in Paperless

**Status:** accepted (2026-12-07).

This is a point-in-time decision record. It is not kept in step with the code.
Its decision ids (D1, D3) refer to the improvement plan of run
`manual-20261206T224659Z`, which is not part of the repository; each decision
is restated here in full. [ask.md](../ask.md) and [mcp.md](../mcp.md) describe
the documents-over-time series that reads it.

## 1. Context

Asked on /ask whether more documents were being added now than last month,
the agent said it had no tool for the question. Its tools counted only by a
document's own date, the one printed on it. Building a count by added date
showed the archive already had the timestamp, `documents.created_at`, but that
it was wrong for one group of documents.

The documents brought over from Paperless (`source = 'import'`) were all
given the day of the import as `created_at`. Their real dates, spread over the
months before, survived in `extra.paperless.added`. A monthly series on
`created_at` put every one of them in the import month and almost nothing
before, which reads as a falling rate that never happened.

`created_at` already meant "added" in three places:

- the `added_date` sort
- the document page's "Date added to library"
- the MCP `library_stats` field `ingested_last_7_days`

## 2. Decision

- **D1. `documents.created_at` is the date a document was added to the archive.** For a Paperless import, the archive is taken to include Paperless, so that is its Paperless `added` date. Migration 0095 corrects the existing imports. The importer sets it for new ones. One column, one meaning: the sort, the document page, `library_stats` and the new series all agree.
- **D3. A series counts by calendar periods in Europe/Amsterdam.** Months, ISO weeks starting Monday, or days, as Ask's AI spend already does (`SPEND_TIME_ZONE`). A document added at 00:30 on 1 February in Amsterdam counts in February.

Values that are missing, unreadable or lack a UTC offset are not guessed at. The document keeps its import day, in the migration and in the importer alike.

## 3. Options considered

- **A second column, `added_at`, beside `created_at`.** Rejected. It keeps the row's insert time intact, but leaves two "added" dates. The sort, the document page and `library_stats` would each need switching to the new one, and every future reader would have to know which to use.
- **Computing the date at query time**, `coalesce(extra->'paperless'->>'added', created_at)`. Rejected. It casts JSON on every row, cannot use the `created_at` index, fails a whole query on one malformed value, and still disagrees with the sort and the document page.
- **Leaving the imports dated by the import day.** Rejected by the owner: the timeline should show when documents were actually filed.

## 4. Consequences

- The import day is no longer on the document row. It remains in each import's first ingestion event, which is what migration 0095's downgrade restores from.
- `created_at` is no longer strictly the row's insert time for imports. Nothing in the code relies on that.
- A series' earliest months now hold the Paperless history, so an "added" rate over 2025–2026 compares like with like.
