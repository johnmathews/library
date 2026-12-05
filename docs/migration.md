# Migrating from paperless-ngx

**Status:** active. **Last updated:** 2026-12-03 (§1.3.1: senders, kinds and tags are found or created in the household being imported into). Earlier the same day: a paperless id is unique within a household, and the importer looks for an earlier import only in that household; §1.2: `--household` names the household the import files into, default 1. Earlier entries are in this file's history.
**Last verified:** 2026-12-05 — method: partial. Re-verified after the `cli.py` change of the household follow-ups (#273: an operator command run without a system URL says to run it in the worker container): `library import paperless` runs through `_run_household` on the app role, not the system role, so it is unchanged and still runs where this page says; no import command changed. Earlier, 2026-12-03, after the `cli.py` change (`user passwd` revokes credentials, `user set-email`): no import command changed, and `tests/test_cli.py` passes. Earlier the same day: partial, scoped to the covered `importer/runner.py` change: the tag and kind lookups and the tag insert name the household, the sender goes through `extraction.apply.upsert_sender`, which does too, and the linked-documents pass loads each document through `tenancy.get_in_household`. Read the diff; ran `tests/test_importer.py`, `tests/test_household_loads_guard.py` and the full backend suite. The rest carries its earlier verifications forward.
**Covers:** src/library/importer/, src/library/cli.py, src/library/money/statistics.py

`library import paperless` copies every document out of a running
paperless-ngx instance (2.x or 3.0) into Library over the paperless REST
API — originals bit-for-bit, metadata mapped onto Library's model. The
import is idempotent and resumable: run it as often as you like; each
paperless document lands exactly once. Code: `src/library/importer/`.

## 1.1 Prerequisites

- A reachable paperless-ngx instance and an **API token** for a user who
  can see all documents: paperless UI → profile (top right) → *My
  Profile* → API Auth Token (or `Authorization: Token …` from
  `POST /api/token/` with username/password).
- The Library database migrated (`alembic upgrade head`) and the
  configured `LIBRARY_DATA_DIR` writable — imported originals are stored
  exactly like uploads.
- The Library **worker running** if you want the queued follow-up jobs
  (thumbnails, Claude extraction, OCR for documents paperless had no
  text for) to execute during/after the import. The import itself does
  not need the worker.

Credentials are given as flags or environment variables:

| Flag | Env var |
|---|---|
| `--url` | `LIBRARY_PAPERLESS_URL` |
| `--token` | `LIBRARY_PAPERLESS_TOKEN` |

Paperless has no notion of a Library user, so every imported document is
attributed to a **default owner** resolved from `LIBRARY_IMPORT_DEFAULT_OWNER`
(setting `import_default_owner`). That user becomes each document's `uploader`,
which is also the last rung of the recipient ladder — so leaving it unset means
imported documents arrive with no uploader to fall back to.

The client pins `Accept: application/json; version=9`, which both
paperless-ngx 2.x and 3.0 understand.

## 1.2 Workflow: dry-run first

Always start with a dry run. It fetches and maps everything (taxonomies
plus every document page) but downloads nothing and writes nothing — the
database is only read, to detect already-imported documents — and prints
the mapping summary: how many documents would import, and the kind /
sender / storage-path / tag distributions so you can sanity-check the
mapping before committing.

```console
$ library import paperless --url http://paperless.lan:8000 --token <token> --dry-run
paperless import (dry run — nothing was written)
  documents seen:     1843
  would import:       1840
  skipped (duplicate): 0
  skipped (trashed):   3
  failed:             0
  kinds:
    invoice: 612
    receipt: 401
    ...
  senders:
    Belastingdienst: 214
    Vattenfall: 96
    ...
  storage paths:
    Family: 1102
    Atlas Consulting Expenses: 741
    ...
```

Then a small careful live run, then the real one:

```console
$ library import paperless --url http://paperless.lan:8000 --token <token> --limit 10
$ library import paperless --url http://paperless.lan:8000 --token <token>
```

Other flags: `--no-extract` skips queueing Claude extraction for the
imported documents (you can re-run extraction later per document);
`--limit N` only considers the first N documents; `--household <id>` files
the import into that household, default 1, the only household until more
can be created, and stops before reading paperless when no household has
that id. The command exits non-zero if any document failed, with the
per-document reasons listed.

## 1.3 What is transferred, exactly

Per document the importer fetches `metadata/` (for the original's MD5
checksum) and `download/?original=true` (the bit-exact original file),
verifies the MD5 — one retry on mismatch, then the document is recorded
as failed and the run continues — and ingests the bytes through the
standard ingestion path (content-addressed by SHA-256, deduplicated).
Downloads run with small concurrency (4); trashed documents
(`deleted_at` set) are skipped.

### 1.3.1 Mapping table

| paperless | Library |
|---|---|
| original file | original under `/data/originals/` (sha256-addressed), `source=import` |
| `title` | `title` |
| `created` | `document_date` |
| `content` (paperless OCR text) | `ocr_text` (audit event engine `paperless-import`); document is immediately searchable, no re-OCR |
| `correspondent` | `sender` (created by name, case-insensitive match) |
| `document_type` | `kind` via a name table (English + Dutch synonyms, e.g. *Factuur* → `invoice`); unmapped types → `other` plus a `paperless:<type>` tag |
| `tags` | tags (slugified, display name kept); any tag with `is_inbox_tag` adds the `needs-review` tag |
| `storage_path` | a plain tag — `slugify(name)`, **no prefix** (e.g. *Atlas Consulting Expenses* → `atlas-consulting-expenses`), display name kept; raw name also in `extra["paperless"]["storage_path"]`. Null storage path → no tag, no key; a stale storage-path id is logged and skipped |
| custom field, monetary (`"EUR123.45"`) | first one → `amount_total` + `currency` (bare numbers use the field's `default_currency`); raw value also kept in `extra` |
| custom field, select | option **label** (resolved from `extra_data.select_options`) in `extra["paperless"]["custom_fields"]` |
| custom field, documentlink | `extra["paperless"]["linked_documents"]`, remapped to Library document ids in a second pass after all documents exist |
| other custom fields | `extra["paperless"]["custom_fields"]` verbatim |
| `added`, `archive_serial_number`, notes | `extra["paperless"]` (`added`, `asn`, `notes`) |
| paperless id, document type name | always in `extra["paperless"]` as `id`; `document_type` when the document has one |
| trashed (`deleted_at` set) | skipped |

Senders, kinds and tags are the household's: a correspondent, document type
or tag is matched against, and created in, the household being imported into
only, so another household's sender or tag of the same name is never reused.

Every field migrated from paperless is listed in
`extra["user_edited_fields"]`, so later Claude extraction fills gaps but never
overwrites curated paperless values. The entries are **column** names, not the
paperless ones: `title`, `document_date`, `amount_total`, `currency`, `kind_id`,
`sender_id` — and each is recorded only when that field was actually mapped.

### 1.3.2 Follow-up processing

Documents arriving **with** paperless OCR text go straight to status
`indexed` and queue only Claude extraction (skippable with
`--no-extract`) and a thumbnail job. Documents **without** text (rare —
e.g. paperless never finished processing them) go through Library's
normal pipeline: OCR, extraction, thumbnail.

### 1.3.3 Planner statistics

When a real (not dry-run) import has written at least one document, it ends
with one `ANALYZE` of the tables the money views read
(`analyze_money_tables`, `src/library/money/statistics.py`). Freshly inserted
rows have no statistics, and `payments` is a recursive view: on never-analysed
tables a money question over 4,000 documents timed out at 120 s, against 1.34 s
after `ANALYZE`. Autovacuum fixes this on its own, but not at once. Details and
the measurement are in [money-facts.md](money-facts.md) §6.2.

## 1.4 Idempotency and re-runs

Two keys make re-runs safe:

1. **paperless id** — each imported document stores its
   `paperless_id` (unique within a household). A re-run skips these before
   downloading anything. Only the household being imported into is
   searched: another household holding the same paperless id does not
   stop the import.
2. **content hash** — if the same bytes already exist in the household (e.g.
   you had also uploaded the file manually), no second document is
   created; the existing document is linked to the paperless id so the
   next run skips it by key 1. Its existing metadata is left untouched.

A run that died midway is simply re-run: completed documents are
skipped, failed/unprocessed ones are imported, and a document caught
exactly between ingest and metadata (ingested bytes with `source=import`
but no `extra["paperless"]`) is detected and finished rather than
skipped.

## 1.5 Batch escape hatch

Every run gets a batch uuid, printed in the final report and stored on
each imported document in `extra["paperless"]["batch_id"]` (plus a
`paperless_imported` ingestion event). If a batch turns out wrong,
identify it:

```sql
SELECT id FROM documents
WHERE extra->'paperless'->>'batch_id' = '<batch-id>';
```

and delete those documents through the API (soft delete) or SQL. The
report also lists every failed document with its paperless id and
reason, so a partial batch can be reconciled against the source
instance, which stays untouched throughout (the importer only ever
reads from paperless).

## 1.6 Limitations

- **Originals only.** paperless's archived (OCR-layered) PDF variants
  are not imported; Library re-derives searchable PDFs itself when it
  OCRs, and reuses paperless's text otherwise.
- **Extraction uses the regular API**, not the Anthropic Batch API the
  original plan suggested for the backfill discount — the standard
  per-document `extract_document` job keeps one code path and respects
  the daily budget; at family scale the difference is cents.
- paperless **owners/permissions, saved views and workflows** are not
  migrated (Library has no equivalents). Storage paths *are* carried
  over — as plain tags plus `extra["paperless"]["storage_path"]` (see
  the mapping table) — but the path *templates* themselves are not:
  Library's content-addressed storage has no configurable layout.
- ASN and notes survive only inside `extra["paperless"]`, not as
  first-class fields.
- A paperless document whose bytes match a **soft-deleted** Library
  document is recorded as a failure (Library refuses to resurrect
  deleted content); restore or purge the deleted document first.
- Custom fields beyond the first monetary one are preserved in `extra`
  but not promoted to typed columns.
