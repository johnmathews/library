# Documents over time: a count series for Ask, MCP and the Charts page

Asked on /ask whether more documents were being added now than last month,
the agent said it had no tool for it. Its aggregates counted senders, summed
money or listed documents, all by the date printed on a document. This entry
records what was built so the agent, MCP clients and the web app can answer
"how many documents per month, and is that rising?".

## 1. What changed

- **`count_over_time`** in `structured_query.py`: documents per month, ISO
  week or day, by `added` (`created_at`) or `document_date`. It reuses the
  shared filters and the `Coverage` contract. Rows are zero-filled, periods
  are Amsterdam calendar periods, and `timeline.partial_last_period` flags a
  period still running. On `document_date`, undated documents are reported as
  `no_document_date`. Past 400 periods, the earliest are `over_limit`.
- **Ask:** `query_documents` takes `aggregate='count_over_time'`, `interval`,
  `date_field` and `group_by='source'`. Every structured tool gains a
  `source` filter, and the prompt steers "added" questions to the series.
- **MCP:** a read-only `documents_over_time` tool.
- **HTTP:** `GET /api/stats/documents-over-time`, open to any household member.
- **Charts page:** a "Documents added" card above the saved spending charts.
  It shows the last 12 months stacked by source, with a screen-reader table.
- **Paperless imports keep their Paperless added date** as `created_at`
  (migration 0095 for existing imports, the importer for new ones;
  ADR 0004).

## 2. Decisions

- **Correct `created_at` rather than add `added_at`.** The imports all
  carried the day of the import, so a monthly series showed one spike and
  almost nothing before it. Their real dates, spread over the months before,
  were in `extra.paperless.added`. Only the `added_date` sort, the document page
  and `library_stats` read `created_at`, so correcting it makes all of them
  agree. The downgrade restores the import day from each document's first
  ingestion event. This was checked on live data: every import has one within
  two minutes of `created_at`. Recorded in
  [ADR 0004](../docs/adr/0004-added-date-is-archive-entry.md).
- **The date window bounds the counted field.** "Added in the last three
  months" filters on `created_at`, not on the printed date.
- **Source colours by identity:** email, upload, scan folder, import and
  note take `category-1` to `category-5`, and api and mcp fold into Other.
  Seven sources do not fit five slots, and the two folded are the rarest.

## 3. Context worth keeping

- The chart helpers SpendingChart owned (bar width, fonts, the empty-month
  stub) moved to `frontend/src/utils/chartStyle.ts` rather than being
  copied. `chartFonts()` must read `--font-sans` when a chart is set up, not
  at import, or it runs before the stylesheet loads.
- A new route needs a decision in `auth/route_policy.py` and in the viewer
  list in `docs/admin.md`, or `tests/test_route_policy.py` fails.
- A new household route or MCP tool also needs an isolation probe
  (`tests/isolation/recipes_*.py`), the tool's name in
  `route_classes.MCP_TOOL_IDS`, and the class counts in
  `test_route_classification.py`. Only the full suite runs `tests/isolation`,
  so a narrow run never shows those failures.
- `sr-only` on a `<table>` does not hide its width in WebKit, which ignores
  `width` on a `display: table` box. The hidden table spread the page to
  530 px on a 375 px phone. The class now sits on a wrapping `div`, and a
  unit test pins that.

## 4. What the review before merging changed

An independent review of the diff found no wrong count. It found four edges,
each fixed with a test that failed before the fix (confirmed):

- **Migration 0095 could abort on an impossible timestamp.** A value shaped
  like a timestamp but with no real date (month 13) passed the pattern and
  then failed the cast, which would have failed the whole `UPDATE` and the
  deploy. It now reads the value through a helper function that answers NULL
  for a bad value, and drops the helper when it finishes. The live values
  were all valid when checked, so this guards future runs, such as a restore.
- **Extreme windows.** A window running to year 9999 answered `500`, and one
  starting at year 1 built a period for every day before keeping the last
  400. The periods are now built backward from the last one, so the cost is
  at most 400 steps and the loop never steps past either end of the
  calendar. A `date_from` after `date_to` is a `422` at the route. Before,
  it answered with no rows.
- **Ask ignored an unknown `source`** and counted every source instead. It
  is now refused with the valid sources listed, like a bad `interval`.
- **The chart took "today" from the browser's zone.** It now takes it in
  Amsterdam, the zone the server counts in.

The importer now accepts an `added` value only in the exact shape migration
0095 accepts, so both treat a value the same way. Before, Python also read
`2024-03-16 08:00:00+01:00`, which the migration left alone.

## 5. What is deliberately not done

- No second column for the insert time of an import. ADR 0004 records why.
- No per-household time zone. Series count in Europe/Amsterdam, as AI spend
  does.
- No chart controls (interval, date field, filters) on the web card. Ask and
  MCP offer every option, and the card answers one question.
- The ADR digest (`docs/adr/in-force.md`) is still missing. It is issue #283
  and predates this work.
