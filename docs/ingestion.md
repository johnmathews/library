# Ingestion

**Status:** active. **Last updated:** 2026-12-23 (the consume folder is now the inbox folder, its archive `processed-documents`; the old setting names still work, and a refused file sends a push). Before that, 2026-12-18 (the inbox watcher retries a failed watch, such as a stale NFS handle after a NAS reboot, instead of stopping. Earlier the same day: `PROMPT_VERSION` `2026-12-18.1`: the recipient can be an organisation, taken from the address block when the salutation names no one; extraction's recipient matching ignores punctuation and spacing, a manual edit's does not; `amount_grounding` accepts the sum of two printed figures). Before that, 2026-12-13 (a person's resolutions in `extra["validation"]["resolved"]`; the `amount_grounding` message names the amount). Before that, 2026-12-12 (`PROMPT_VERSION` `2026-12-12.1`: extraction offers a household's own kinds and their hints, #307; `missing_amount` leaves a tax filing letter alone, #311). Before that, 2026-12-11 (`PROMPT_VERSION` `2026-12-11.1`: the `tax` kind, and `utility-bill` limited to providers). Before that, 2026-12-07 (`PROMPT_VERSION` `2026-12-07.1`: a receipt's `reference` is the invoice it settles, #296). Before that, 2026-12-05 (the configuration table: the monthly cap's month is Amsterdam's, not UTC). Before that, 2026-12-04 (households audit: uploads need a member and count against the per-person and per-household limits and the storage quota; the household's PDF passwords; fair job priorities and erasing households in jobs; the inbox folder's refusals; mail routed by plus-address, deduplicated within its household, the Rejected folder made on first use; held mail per household; AI budgets read from the spend ledger, with the household cap's skips; per-household configuration rows; plan ids removed). Earlier entries are in this file's history.
**Last verified:** 2026-12-23 — method: partial, the inbox section and its settings read against `inbox.py`, `config.py` (`RENAMED_SETTINGS`) and migration 0098, with `tests/test_inbox.py`, `tests/test_config.py` and the 0098 tests passing. Before that, 2026-12-18 — method: partial, the manual-path paragraph (exact `upsert_recipient`, loose extraction) read against `apply.py`, with `tests/test_extraction_apply.py` passing. Earlier the same day — method: partial, the inbox folder's "Watch failures are retried" paragraph read against `InboxWatcher.run` in `consume.py`, with the three retry tests in `tests/test_inbox.py` passing and the two that a no-retry watcher fails seen red first. Earlier the same day — method: partial, the `recipient_name`/`addressee_raw` rows, the `PROMPT_VERSION` paragraph and rung 1 read against `extractor.py`, `schema.py` and `apply.py` (`match_existing_recipient`), with `tests/test_extraction_extractor.py` and `tests/test_extraction_apply.py` passing and the new prompt run on the production model against two stored company-addressed letters; the `amount_grounding` row against `validation.py` with `tests/test_extraction_validation.py` passing and the rule run over the archive's stored amounts. Before that, 2026-12-13 — method: partial, the `review_status` lifecycle and `extra["validation"]` shape read against `extraction/apply.py` (`revalidate_document`) and `extraction/validation.py` (`apply_resolutions`, the `amount_grounding` message), with `tests/test_finding_resolutions.py` passing. Before that, 2026-12-12 — method: partial, the "A household's own kinds" paragraph read against `extraction/kinds.py`, `extractor.py` and `apply.py`, with `tests/test_extraction_kinds.py` and `tests/test_extraction_household_kinds.py` passing; the `missing_amount` row against `validation.py` with `tests/test_extraction_validation.py` passing. Before that, 2026-12-11 — method: partial, the `PROMPT_VERSION` paragraph read against `extractor.py` and `schema.py`. Before that, 2026-12-07 — method: partial, the `PROMPT_VERSION` paragraph and the two `prompt_version` examples read against `extractor.py` and `schema.py`. Before that, 2026-12-05 — method: partial, the configuration table's `LIBRARY_HOUSEHOLD_MONTHLY_AI_CAP_USD` row read against `llm/metering.py` (`month_start` in `SPEND_TIME_ZONE`) and `config.py`. Before that, 2026-12-04 — method: full read against `ingest.py`, `api/documents.py`, `app.py`, `auth/usage_limits.py`, `auth/route_policy.py`, `config.py`, `storage.py`, `jobs.py`, `households/quota.py`, `households/email_in.py`, `email_routing.py`, `email_ingest.py`, `email_label.py`, `api/held_emails.py`, `models.py`, `consume.py`, `notes_service.py`, `api/notes.py`, `matter_classifier.py`, `markdown/apply.py`, `extraction/apply.py`, `extraction/repair.py`, `llm/metering.py`, `cli.py` and migrations 0060 and 0063; every cross-reference checked.

How a file becomes a Document: upload → content-addressed storage →
database row → background job → status lifecycle. This document covers
storage layout, MIME handling, HEIC conversion, the upload API, the
Procrastinate job queue, the OCR stage, the Claude metadata
extraction stage, the inbox watcher, email-in
ingestion, and in-app note authoring. Every document belongs to one
household, and each step below works inside that household.

> **Authentication.** Every endpoint below requires a session cookie or
> bearer API token — see [api.md §1.9](api.md).

## Flow overview

Two stages: a synchronous **upload request** that stores the file and records a
row, then an asynchronous **worker pipeline** that processes it.

### Upload request — `POST /api/documents` (multipart)

The file is filed in the request's household. Uploading needs the member
role or higher there (a viewer gets `403`). Uploads and notes share a rate
limit: `LIBRARY_INGEST_PER_USER_PER_HOUR` per person (default 300) and
`LIBRARY_INGEST_PER_HOUSEHOLD_PER_HOUR` per household (default 600); over
either, `429` with `Retry-After`.

The request handler runs these steps in order:

1. **Size check** — reject over `LIBRARY_MAX_UPLOAD_BYTES` (default 100 MB) with `413`.
2. **MIME detection** — sniff content, fall back to the client-declared type; `415` if unsupported.
3. **PDF unlock** — if the content is an encrypted PDF, try the household's passwords (see [PDF unlock](#pdf-unlock-librarypdf_unlock)); a success replaces `content` with the decrypted bytes before hashing.
4. **Hash** — compute `sha256(content)`.
5. **Duplicate check** — a non-deleted document **in the same household** with the same `sha256`? If so, log a `duplicate_upload` event and return `200 {duplicate: true}`. Another household's document with the same bytes is not a duplicate: it is never looked at.
6. **Quota check** — a new file that would take the household past its storage quota ([admin.md §1.1.7](admin.md)) is refused with `403` and `code: "household_storage_full"`; nothing is stored. A duplicate stores nothing and is never refused.
7. **Store original** — atomic, idempotent write to the household's root, `/data/households/<h>/originals/ab/cd/<sha256>`.
8. **HEIC/HEIF** — if needed, convert to JPEG at `/data/households/<h>/derived/ab/cd/<sha256>/converted.jpg`.
9. **Insert row** — `documents` row with `status=received` + a `received` ingestion event (whose detail records `pdf_unlocked`).
10. **Commit & defer** — commit, then defer `process_document(document_id, household_id)`: the job carries the document's household (see [Households in jobs](#households-in-jobs)).
11. **Respond** — `201 {id, sha256, status, duplicate: false}`.

### Worker pipeline — `process_document(document_id)`

Runs in the `worker` process (`python -m library.worker`). The document moves
through one status per stage, emitting one `ingestion_event` per transition:

`received → ocr → extract → markdown → embed → indexed`

The status is committed when a stage is **entered**, not when it completes (it
is what drives the live "now doing X" progress stream), so a crash inside a
stage leaves the status advanced and the work undone. A resume therefore
**re-runs the stage the document is sitting in** before advancing past it — see
["`process_document(document_id)` — pipeline"](#process_documentdocument_id--pipeline).

Any error at any stage moves the document to `failed` and writes a `failed`
event with the error detail.

## Content-addressed storage (`library.storage`)

Originals are stored by SHA-256 digest under the root of the household the
document belongs to, fanned out over two directory levels to keep directories
small:

```
{LIBRARY_DATA_DIR}/households/<h>/originals/<sha[0:2]>/<sha[2:4]>/<sha256>
```

The same bytes in two households are two files, one under each root, so
removing one household's copy never touches the other's
([architecture.md §1.3.2](architecture.md)).

- **No file extension.** The MIME type and the original filename live in
  the `documents` row (`mime_type`, `original_filename`); the file on
  disk is pure content.
- **Atomic writes.** Content is written to a temporary file in the same
  directory and `os.replace`d into place, so a crash never leaves a
  half-written original under its final name.
- **Idempotent.** `store()` returns `created=False` when the hash
  already exists on disk and does not rewrite the file.

API. Every function takes a required keyword `household_id`: the household
of the document the caller works on (at ingest, the household the new row is
written in). Each also accepts an optional `data_dir` override; the default
comes from settings.

| Function | Behaviour |
| --- | --- |
| `store(content, *, household_id) -> StoreResult(sha256, path, created)` | Hash and persist bytes under the household's root; no-op if already stored there. |
| `original_path(sha256, *, household_id) -> Path` | Where the original is written (validates the digest format; does not touch disk). |
| `path_for(sha256, *, household_id) -> Path` | Where to read the original: `original_path`, whether or not it exists. |
| `open_original(sha256, *, household_id) -> BinaryIO` | Open an original for reading; `FileNotFoundError` if absent. |
| `derived_dir(sha256, *, household_id) -> Path` | Create (if needed) and return the derived-artifacts directory the pipeline writes to. |
| `derived_path(sha256, *, household_id) -> Path` | The derived directory to read from, without creating it. |
| `derived_file(sha256, name, *, household_id) -> Path` | One derived artifact to read, whether or not it exists. |
| `remove(sha256, *, household_id) -> None` | Delete the original and every derived artifact, under the household's root only. Idempotent. |

Derived artifacts (conversions, `searchable.pdf`, `thumb.webp`, …) live next
to — never inside — the originals tree:

```
{LIBRARY_DATA_DIR}/households/<h>/derived/<sha[0:2]>/<sha[2:4]>/<sha256>/<artifact>
```

**The legacy layout.** A store from before the per-household roots holds
household 1's files at `{LIBRARY_DATA_DIR}/originals/...` and
`{LIBRARY_DATA_DIR}/derived/...`. `library storage adopt-legacy` moves them
into household 1's root ([deployment.md §1.7.4](deployment.md)). Nothing reads,
writes or deletes there any more, and the api and the worker refuse to start
while a file is left there.

## MIME detection and the allowed set

Accepted types: `application/pdf`, `image/jpeg`, `image/png`,
`image/heic`, `image/heif`, `image/tiff`, `text/plain`, `text/markdown`,
and Word `.docx`
(`application/vnd.openxmlformats-officedocument.wordprocessingml.document`,
`DOCX_MIME` in `library.docx`).

Detection (`library.ingest.detect_mime`) prefers content sniffing over
the client-declared type:

1. Sniff magic bytes with the **`filetype`** library (pure Python — no
   `libmagic` system dependency, unlike `python-magic`; it covers every
   binary type we accept, including HEIC).
2. `filetype` cannot identify text (it is magic-bytes based), so if
   sniffing fails and the content decodes as UTF-8, the type is
   `text/markdown` when the filename ends `.md`/`.markdown`, otherwise
   `text/plain`. (The binary sniff always wins over the filename.)
3. Otherwise fall back to the client-declared type (normalised, e.g.
   `image/jpg` → `image/jpeg`, `text/x-markdown` → `text/markdown`).

A `.docx` is a zip, and `filetype` returns the Office wordprocessing MIME
for it directly (the sniff is keyed off content, not the filename), so it
is detected the same way whatever channel it arrives on.

Anything that resolves outside the allowed set is rejected with **415**.
`.epub` and legacy `.doc` (`application/msword`) are **not** supported —
there is no route for them.

## HEIC handling (`library.images`)

`normalize_image(content, mime) -> NormalizedImage(content, mime, converted)`

- Non-HEIC input is returned unchanged (`converted=False`).
- HEIC/HEIF is decoded with `pillow-heif`, orientation is applied
  (`ImageOps.exif_transpose`; pillow-heif also applies the HEIF
  orientation properties on decode), and the image is re-encoded as
  JPEG at quality 90 with the EXIF orientation tag cleared.

The **original HEIC bytes** are what gets content-addressed stored —
the conversion is written as the derived artifact `converted.jpg` under
`derived_dir(sha256)` and is what downstream steps (OCR, thumbnails)
will consume.

## DOCX handling (`library.docx`)

`docx_to_markdown(content: bytes) -> str`

Word `.docx` is converted to Markdown at ingest rather than given a bespoke
OCR route — Markdown is already a first-class type, so the conversion lets a
`.docx` flow through the existing extraction → chunk → search → viewer path.
The conversion is the "light path": `mammoth.convert_to_html` (semantic HTML
from the docx structure) → the shared `html_to_markdown` helper
(`library.markdown.html`: strip `script`/`style` via BeautifulSoup +
`markdownify` ATX). Headings, tables, lists, and free text survive; mammoth
warnings (e.g. unmapped styles) are non-fatal.

Storage mirrors HEIC: the **original `.docx` bytes** are what gets
content-addressed stored (so it stays downloadable and re-convertible), and
the Markdown is written as the derived artifact `converted.md` under
`derived_dir(sha256)`. Unlike HEIC, the document keeps its own
`mime_type` (`DOCX_MIME`), which is threaded through every MIME-routing
surface so the derived Markdown is what the pipeline actually consumes:

- **OCR router** (`library.ocr.router`): a `DOCX_MIME` branch reads
  `converted.md` (engine `docx`); if the derived file is missing (e.g. a
  re-process after the derived dir was cleaned) it re-converts the stored
  original.
- **Markdown layer** (`library.markdown.apply`): `DOCX_MIME` joins
  `text/markdown`/`text/plain` in the born-digital passthrough — the derived
  Markdown captured as `ocr_text` is written verbatim as one `DocumentPage`,
  with no Anthropic call.
- **Embedding** (`library.embedding.chunker.chunker_for_mime`): `DOCX_MIME`
  chunks with the structure-aware `chunk_markdown`, like `text/markdown`.
- **Extraction** and the **vision renderer** need no docx branch: extraction
  reads `ocr_text` (the Markdown) as text; the renderer is never reached
  because the passthrough handles docx first.

Conversion at ingest is **best-effort**: a corrupt `.docx` that still sniffs as
`DOCX_MIME` but that mammoth cannot parse does not fail the upload (which would
orphan the just-stored original) — the derived write is skipped and the document
is created anyway. The worker's OCR docx branch then re-converts from the stored
original, so a genuinely unreadable file surfaces as a normal `failed` document
(visible, retryable) rather than a 500. On the email channel the attachment is
instead recorded as a per-message skip (`email_ingest` catches per attachment).

The viewer has no inline preview for a `.docx` (it is neither image nor PDF);
the detail page shows the converted Markdown in the reader and offers a
**Download original** link for the stored `.docx`
(`GET /api/documents/{id}/original` serves it with its real MIME/filename).

## PDF unlock (`library.pdf_unlock`)

`unlock_pdf(content: bytes, passwords: Sequence[str]) -> bytes`

A password-protected PDF is decrypted **at ingest**, before hashing and storing,
so the **decrypted PDF becomes the source of truth** — dedup, OCR, thumbnails,
the viewer, and the *Download original* link all see a normal unlocked file.
This is safe because the library app is itself behind authentication.

The passwords tried are those of the **household the document is filed
into**, and no other household's (`library.households.pdf_passwords`). A
household admin sets them (`PUT /api/household/pdf-passwords`,
[api.md §1.26.7](api.md)); they are stored in `household_pdf_passwords`
(migration 0059, under row-level security), each encrypted with
`LIBRARY_SECRET_KEY` (`library.secret_box`), and tried in the order given.
They are **case-sensitive** and none are set by default, so a genuinely
password-protected PDF stays locked until its household adds one. A stored
password that does not decrypt (no key, or another key) is logged and left
out, never an error.

For one release, `LIBRARY_PDF_UNLOCK_PASSWORDS` (the instance-wide list from
before, comma-separated) is still tried after household 1's own passwords,
and for household 1 alone. `library household import-pdf-passwords
--household 1` moves it into household 1's list; then unset it.

The **empty password is always tried first**, covering PDFs with
only an owner password or an empty user password. `unlock_pdf` uses `pikepdf`
(already in the tree via OCRmyPDF) and:

- returns `content` unchanged when the PDF opens without a password (nothing to
  unlock) or when it is corrupt / not a real PDF (best-effort — never fail the
  upload here; the OCR pipeline surfaces unreadable PDFs, mirroring the docx
  branch);
- returns the decrypted bytes on the first password that opens it;
- raises `PdfLockedError` when none work. The message reports only the *count*
  of passwords tried — never their values.

The `received` ingestion event records `pdf_unlocked: true|false`. Passwords are
never logged.

When no password unlocks the file, ingest stores the **encrypted original** as
usual and the pipeline runs; the OCR router (`library.ocr.router._route_pdf`)
detects the still-encrypted PDF and raises `EncryptedPdfError`, which the worker
turns into a `failed` document with a clear reason — **visible and retryable**
in the app. Adding the right password to the household's list and running
`library sweep-encrypted` then unlocks it in place.

## Ingestion service (`library.ingest`)

`ingest_file(session, *, content, filename, mime=None, source,
uploader_id=None, extra_event_detail=None, extra_document=None,
defer_processing=True) -> IngestResult(document, duplicate)` is the single
entry point used by the upload endpoint, the inbox folder, email-in, the
MCP `ingest_document` tool and the paperless importer (hence `source`). It
takes no household argument: it files into the current household
(`tenancy.require_household()`), which the request, the inbox watcher or
the email poll sets before calling it.

Steps: detect/validate MIME → unlock an encrypted PDF with the household's
passwords → hash → dedup check → quota check (`StorageFullError`, see
"Upload request") → store original →
write the derived artifact for transform-at-ingest types (`converted.jpg`
for HEIC, `converted.md` for `.docx`) → create `Document`
(`status=received`, `source`, `original_filename`, `mime_type`) →
append a `received` ingestion event → **commit** → defer
`process_document(document_id, household_id)`.

Decisions:

- **Dedup:** an existing, non-deleted document with the same sha256, in the
  household the file is being filed into, is returned with `duplicate=True`
  (only that household is searched, both before the insert and in the
  fallback when two ingests race); a `duplicate_upload` ingestion event
  is recorded against it (with the attempted filename/source), and no
  file or row is written. **Notes are exempt** — they are authored, not
  uploaded, through the `/api/notes` router rather than `ingest_file`, and
  their `sha256` is a salted digest so identical/edited-back-to-identical
  bodies coexist (see "Notes" below).
- **Soft-deleted collision:** if the only match in the household is
  soft-deleted, ingest raises `DeletedDuplicateError` (HTTP **409**) —
  `sha256` is unique per household in the schema, so re-inserting is
  impossible; restoring or purging the
  deleted document is a deliberate user action, not an upload side
  effect.
- **Commit before defer:** the job is deferred only after the document
  row is committed. Procrastinate uses its own connection, so deferring
  first would race the worker against an uncommitted row. The rare
  failure mode (commit succeeds, defer fails) leaves a `received`
  document with no job — visible in `/api/jobs` and re-queueable —
  which beats a job pointing at a row that does not exist.

## Job queue (Procrastinate)

- **Connector:** `procrastinate.PsycopgConnector` (async, psycopg 3) —
  the connector Procrastinate 3.x recommends and ships by default.
  Procrastinate's base dependency is pure-python `psycopg`, which needs
  the system `libpq` — absent from our `python:3.13-slim` runtime image —
  so the project depends on `psycopg[binary]` explicitly (bundled libpq).
  The SQLAlchemy URL from settings (`postgresql+asyncpg://…`) is
  translated to a plain libpq URL for it.
- **App wiring:** `library.jobs.job_app` is the Procrastinate app. The
  FastAPI lifespan opens/closes its connection pool so the API can
  `defer()`; the worker opens it itself.
- **Worker:** `python -m library.worker` runs the Procrastinate worker
  programmatically (this is the `worker` service command in
  docker-compose). It processes `LIBRARY_WORKER_CONCURRENCY` documents at
  once (default 1 — serial). Raising it drains bursts faster but multiplies
  peak worker RAM (parallel OCR subprocesses + embedder batches), so only
  raise it with host headroom to spare.

### Households in jobs

Every job that works on one household's data carries that household in its
arguments: the document jobs (`process_document`, `generate_thumbnail`,
`extract_document`, `markdown_document`, `embed_document`,
`classify_document_matters`) as `{"document_id": …, "household_id": …}`,
`ingest_held_email` as `{"held_email_id": …, "household_id": …}`, and
`export_household` as `{"export_id": …, "household_id": …}`.

- **Queueing.** Code queues a document job through
  `library.jobs.defer_for_document(task, document_id=…)`, and any other
  household job through `defer_in_household`, never `task.defer_async`
  directly. The household is the one the caller passes,
  else the current household (a request's), else the document's own, read
  from the database. Jobs a job queues (the thumbnail and matter
  classification after OCR and extraction) carry the household of the job
  that queued them.
- **Fair scheduling.** A household's new job gets the priority minus the
  number of that household's jobs already waiting, so a household with
  nothing waiting goes ahead of another's backlog. A follow-up job keeps the
  priority of the job that queued it. The periodic tasks and the erasure have
  fixed priorities above every backlog
  ([jobs-and-notifications.md §1.2.5](jobs-and-notifications.md)).
- **A household being erased.** A job for a household being erased raises
  `HouseholdErasingError` before any work; only the erasure itself runs
  there.
- **Running.** Before any work the job reads the document's household with
  one query on the system role. The job then runs in that household: rows it
  writes (events, pages, chunks) take it, and every transaction hands it to
  Postgres, as a request does ([architecture.md §1.5.2](architecture.md)).
- **A job that names no household fails closed.** Migration 0082 gave every
  waiting job of a household task the household of its document, held email
  or export, and cancelled the ones whose row was gone. A job without one
  after that (queued by the image before it, for a document already gone)
  logs one error line and raises `JobHouseholdMissingError` before any work;
  Procrastinate marks it `failed`, with no retry, and the worker goes on.
- **A job whose `household_id` is not its document's household fails
  closed.** It logs the mismatch at error level and raises
  `HouseholdMismatchError` before touching the document, so Procrastinate
  marks the job `failed` with that error. The document is not changed: no
  status change, no `failed` event, no notification, since those would be
  writes into another household's document. The error is not on the
  transient allowlist, so the job is not retried. A held email job checks
  the held email's household the same way.
- **A job for a document that no longer exists** fails as it always has,
  with `document N not found`.

The periodic tasks work across households and do not take one; see
[jobs-and-notifications.md](jobs-and-notifications.md) §1.2.3. The email
poll is one of them, but each message it files is ingested in one household
(see "Email-in"), so the jobs it queues carry that household, as the inbox
folder's do.

### `process_document(document_id)` — pipeline

- Transitions: `received → ocr → extract → markdown → embed → indexed`, one
  commit and one `status_changed` ingestion event (`detail: {"from": …, "to": …}`)
  per transition. Entering `ocr` runs the OCR stage (below); entering `extract`
  runs Claude metadata extraction (see "Extraction"); entering `markdown` runs
  Claude vision markdown generation followed by the fill-only extraction repair
  pass (see "Markdown layer" and "Fill-only extraction repair"); entering `embed` chunks
  the text and stores bge-m3 vectors for semantic search (best-effort — a
  document that fails to embed still reaches `indexed`; see [ask.md](ask.md)).
- Stage hooks are `async def run_ocr(session, document)` / `run_extraction(session, document)` / `run_markdown(session, document)` / `run_embed(session, document)` in `library.jobs`. The OCR work
  itself is CPU-bound and subprocess-heavy, so it runs in a thread via
  `asyncio.to_thread`, keeping the async worker responsive.
- Re-runs are idempotent, and a resume **re-runs the stage the document is
  sitting in**. `documents.status` records the stage that was *entered*, never
  one that finished: it is committed (and `NOTIFY`d, so the Jobs view can show
  "now doing X") *before* the stage hook runs. A worker hard-killed inside a hook
  therefore leaves the status advanced and the work undone — a kill inside the
  OCR hook leaves `status=ocr, ocr_text=NULL`, and a naive resume that computed
  `next(ocr) = extract` would drive the document to `indexed` with no text at
  all, permanently invisible to search, while the job logged success. So
  `advance_pipeline` runs the entered stage's hook once up front (for any status
  other than `received`, which has no hook) before entering the advance loop.
  Every stage hook is re-runnable by design: OCR re-reads the content-addressed
  original and overwrites its results, extraction is fill-only over
  `extra["user_edited_fields"]` and budget-gated, and embedding deletes and
  re-inserts the document's chunks. An already-`indexed` (or `failed`) document
  is left untouched.
- **Re-running a stage is safe; the billed stages also make it free.** The
  status is committed at the top of the loop and the hook runs *after* it, so a
  hook's own results land while the status still names that stage. A kill in the
  window between "the hook committed its work" and "the next iteration committed
  the advance" therefore leaves a **finished** stage looking exactly like an
  **interrupted** one, and the resume re-runs it. For OCR and embedding that is
  only wasted local CPU. For the stages that call Anthropic it would be a second
  billed call for work already paid for, so each of those carries a completion
  guard keyed on the stage's own durable evidence rather than on `status`:

  | Stage | Guard | Evidence it already finished |
  | --- | --- | --- |
  | extract | `extraction_skipped {reason: "already_extracted"}` | `extra["extraction"]["prompt_version"]` equals the current `PROMPT_VERSION` |
  | markdown | `markdown_skipped {reason: "already_generated"}` | a `markdown_completed` event at the current generator `PROMPT_VERSION` (committed in the same transaction as the page rows) |
  | markdown (repair pass) | `extraction_repair_skipped {reason: "already_repaired"}` | `extra["extraction_repair"]["prompt_version"]` |
  | matter classification | the deferred job returns without calling | `extra["matter_classification"]["prompt_version"]` (see "Matter classification") |

  Every guard is **version-scoped**, so a prompt bump makes the whole corpus
  eligible again and the backfill CLIs keep working. The guards apply to the
  *pipeline* only: `extract_document` and `markdown_document` pass `force=True`,
  because a caller who defers those tasks (the re-extract endpoint, a note edit,
  `library backfill`, the budget backfill) is asking for a re-run on purpose.
- Any exception marks the document `failed`, records a `failed` event
  with `{"error": …, "status": <status it failed in>}`, and re-raises so
  Procrastinate also marks the job failed. A *clean* exception is therefore
  terminal and visible — unless it is on the **transient allowlist**: the
  pipeline tasks carry `retry=TRANSIENT_RETRY` (5 attempts, exponential wait),
  whose `retry_exceptions` names only genuinely retryable failures (Anthropic
  connection/timeout/rate-limit/5xx, `httpx.TransportError`,
  `OperationalError`, `InterfaceError`, `EmbeddingError`). Everything else —
  including every constraint violation — is terminal on the first raise, which
  is the point of an allowlist rather than a blanket retry.
- **Crash recovery (stalled-job sweeper).** A *hard* kill (OOM, `SIGKILL`, host
  crash, or a redeploy that `SIGKILL`s the worker mid-stage) never runs the
  `except` block, so the document is left in a committed non-terminal status
  (`ocr`/`extract`/`markdown`/`embed`) and its Procrastinate job stays in
  `doing` with no re-queue — silently stranded. A periodic task
  `library.jobs.sweep_stalled_jobs` closes this: every
  `LIBRARY_STALLED_JOB_SWEEP_MINUTES` (default 5; `0` disables) it asks
  Procrastinate for `process_document` jobs whose worker heartbeat is older than
  `LIBRARY_STALLED_JOB_HEARTBEAT_SECONDS` (default 60 — safely above the ~10 s
  heartbeat period, so a live worker mid-OCR is never swept) and re-enqueues
  each via `retry_job`. Recovery is safe *and complete* because the resume
  re-runs the stranded stage (per the bullet above) rather than assuming it
  finished — the stranded status names the stage that was interrupted. It is
  also *cheap*: a sweep of a document killed just after a billed stage committed
  hits that stage's completion guard and records an `already_extracted` /
  `already_generated` skip instead of paying twice. `get_stalled_jobs` can only see a
  stranded job while its dead worker's row still exists, and Procrastinate
  prunes those rows at worker startup — so the prune timeout is raised to 24 h
  via `LIBRARY_STALLED_WORKER_PRUNE_SECONDS`, otherwise a redeploy could delete
  the crashed worker's row before the sweep runs and hide the job permanently.

### `generate_thumbnail(document_id)` — first-page thumbnail

Deferred by the pipeline immediately after the OCR stage succeeds (it
needs nothing from extraction, so it runs in parallel with that stage).
Renders page 1 — pypdfium2 for PDFs, Pillow for images, HEIC via the
derived `converted.jpg` — to a ~480 px wide WebP at
`thumb.webp` in the document's derived directory
(`households/<h>/derived/ab/cd/<sha256>/`) and records a `thumbnail_generated` (or
`thumbnail_skipped`, e.g. for `text/plain`/`text/markdown`) event. The file's existence
is the only thumbnail marker; `GET /api/documents/{id}/thumbnail` serves
it (see [api.md](api.md)).

## OCR (`library.ocr`)

Tesseract alone is not good enough (see the inception decisions: great
on clean scans, collapses on phone photos), so OCR is a **router over
three engines**, selected by input type, with a confidence gate.

```
run_ocr(document, original_path, derived_dir) -> OcrResult
  │
  ├─ text/plain, text/markdown ► passthrough read           engine="text"
  ├─ DOCX_MIME (.docx) ────► read derived converted.md      engine="docx"
  ├─ application/pdf ──────► analyze_pdf (library.ocr.analysis)
  │    ├─ text layer (avg chars/page ≥
  │    │  LIBRARY_TEXT_LAYER_MIN_CHARS_PER_PAGE, default 50)
  │    │  AND not scan-like ► direct extraction, no OCR    engine="text-layer"
  │    └─ scan-like, or too little text
  │         ─► Tesseract path + confidence gate
  │            (--redo-ocr when any embedded text exists)
  │            └─ on OCRmyPDF/Tesseract FAILURE with a usable
  │               text layer ► embedded text   engine="text-layer-fallback"
  ├─ image/tiff ──────────► convert to PDF (img2pdf, Pillow fallback)
  │                          ─► Tesseract path + confidence gate
  ├─ image/jpeg, image/png ► photo path                    engine="rapidocr"
  └─ image/heic, image/heif ► photo path on the derived converted.jpg
```

`OcrResult` (`library.ocr.base`) carries `text`, `confidence` (0–100 on
the producing engine's own scale, or `None`), `searchable_pdf` (path or
`None`), `engine`, `pages`, and `gate` (both engines' confidences when
the confidence gate retried; `None` otherwise). An `OcrEngine` Protocol
documents the engine call shape for future implementations.

### Scan detection (`library.ocr.analysis`)

The OCR benchmark ([260610-ocr-benchmark.md](benchmarks/260610-ocr-benchmark.md))
found that iOS Notes scan exports — the primary input type — carry an
embedded Apple-OCR text layer of mediocre quality, so "has a text layer"
alone cannot decide the route. `analyze_pdf` makes one pass over the PDF
and classifies:

- a page is **image-backed** when a single raster image covers ≥ 50% of
  the page area;
- a document is **scan-like** when ≥ 50% of its pages are image-backed.

Scan-like PDFs are always OCRed, even when they carry a text layer; the
embedded text is only used as a fallback if OCR itself fails (engine
`text-layer-fallback` — mediocre text beats failing the document). A
born-digital report with a few embedded scan pages stays below the 50%
page fraction and keeps the text-layer route. The benchmark validated
both directions on the real corpus (10/10 scans detected, 6/6
born-digital documents untouched).

### Tesseract path (`library.ocr.tesseract`)

Runs **OCRmyPDF** as a subprocess (`python -m ocrmypdf`) with
`-l {LIBRARY_OCR_LANGUAGES} --rotate-pages --clean --oversample 300
--sidecar` plus a mode flag set:

- **default** (`redo=False`): `--deskew --skip-text` — image-only input,
  nothing to re-OCR;
- **redo** (`redo=True`, chosen by the router when the PDF has any
  embedded text): `--redo-ocr` — replaces existing (invisible) OCR text
  instead of skipping pages that have text. OCRmyPDF 17.x rejects
  `--redo-ocr` combined with `--deskew`, `--clean-final` or
  `--remove-background`, so the redo set drops `--deskew`; that is fine
  for its targets (scan-app exports are already deskewed and cropped by
  the app), and plain `--clean` still applies to the image fed to
  Tesseract.

Output artifacts in the document's derived dir: `searchable.pdf` (PDF/A
with a text layer) and `ocr.txt` (the sidecar text, which becomes
`ocr_text`).

OCRmyPDF does not report word confidence, so a separate **confidence
probe** runs after it: up to 3 pages of the *produced* `searchable.pdf`
(i.e. after rotation/deskew, what Tesseract effectively saw) are
rasterized at 300 dpi with pypdfium2 and fed to `tesseract … tsv`; the
mean of per-word `conf` values (level-5 rows, conf ≥ 0, non-blank text)
is the document confidence. Subprocess + TSV was chosen over pytesseract
because it is the same thing with one fewer dependency.

System binaries required on this path: `tesseract` (+ `nld`/`eng`
tessdata), `ghostscript` (PDF/A output), `unpaper` (`--clean`). They are
installed in the runtime Docker image and in CI.

### Photo path (`library.ocr.photo`)

For camera shots (and the HEIC-derived JPEG). OpenCV preprocessing:
grayscale → page contour detection (largest 4-point contour covering
≥ 30% of the frame) → 4-point perspective transform when found → CLAHE
contrast enhancement. Then **RapidOCR** (PP-OCRv5 `latin` recognition
model — covers Dutch+English in one model — on ONNX Runtime, CPU).
Boxes are sorted by (top-y, left-x) for reading order; text is joined
line-per-box; confidence is the mean of per-box scores scaled to 0–100.
This path produces no searchable PDF (`searchable_pdf=None`).

#### Where the weights come from

The three ONNX models this path runs (Det, Cls, Rec, ~13 MB total) are
**committed to this repository** under `models/ocr/` and copied into the
image by the Dockerfile. Nothing is downloaded — not at run time, not
during the image build, not in CI. `library.ocr.weights` owns the pins
and points rapidocr's `Global.model_root_dir` at that directory;
rapidocr skips its download entirely when the file is already there with
the expected SHA256.

This replaced a first-use download from `modelscope.cn`. Two of the three
pinned models are not the ones bundled in the rapidocr wheel, and nothing
persisted what was fetched, so every `docker compose up --force-recreate`
re-armed two downloads. The resulting failure was invisible until it hit
a document: `get_engine()` is lazy and `lru_cache`d, so a deploy came up
healthy and the first photo, PNG, HEIC or gate-retried scan ingested
afterwards failed its OCR on its own. `modelscope.cn` being unreachable
on 2026-08-28 is what surfaced it (GH #109).

Two guards keep that from coming back quietly:

- `/healthz` reports `ocr_models: "ok" | "missing"` and degrades the
  overall status when a weight is absent — existence only, no hashing,
  since the container healthcheck polls it every 10 seconds.
- `compose-smoke` runs `python -m scripts.fetch_ocr_models --check`
  inside both the `api` and `worker` containers. Committing a file ships
  nothing without a Dockerfile `COPY`, and `--check` verifies checksums,
  so a truncated layer is caught as well as a missing one.

After a rapidocr bump that repoints a pinned stage,
`tests/test_ocr_weights.py` goes red (the committed bytes no longer match
what the pins resolve to). Recover with `python -m
scripts.fetch_ocr_models` and commit the result — that is the only thing
that needs network. **Delete the superseded `.onnx` in the same commit**:
the same test asserts `models/ocr/` holds the pinned files and nothing
else, because these barely compress and every distinct blob costs ~13 MiB
in the pack permanently (measured: adding them took the pack from 2.69 MiB
to 15.91 MiB).

That cost is rarer than it sounds. The three models were introduced in
rapidocr 3.8.0 and their checksums are unchanged in every release through
3.9.2. Their upstream URL embeds the rapidocr version tag, so it moves on
every release, but the pin check compares the file's SHA256 rather than
its URL — a version bump on its own costs nothing. Contributors who never
touch the weights can skip the history entirely with `git clone
--filter=blob:none`.

`library.ocr.weights` pins **every** axis rapidocr uses to select a model
— `engine_type`, `ocr_version`, `lang_type` and `model_type`, for each of
the Det, Cls and Rec stages — including axes whose value equals the
library's current default. rapidocr resolves each stage from that
4-tuple and raises `ValueError("Invalid OCR configuration.")` when the
combination is absent from its model list, so any axis left implicit lets
a rapidocr release repoint or break the pipeline with no change on our
side. That is why the pins look redundant and are not: the 3.9.x bump
moved the Det/Rec defaults from `mobile`/PP-OCRv4 to `small`/PP-OCRv6,
and since only `Det.ocr_version` had been pinned (to PP-OCRv5), the
resulting PP-OCRv5-det-`small` pair did not exist and every photo OCR
call raised. Bumping rapidocr therefore fails loudly at the pins, which
is a readable diff, instead of silently selecting models we never chose.

Both real-engine paths are covered by the `slow_ocr` tests in
`tests/test_ocr_real.py`, which run the actual binaries and models. Only
the Tesseract guard skips, and only for a missing binary (no tesseract on
a laptop). The RapidOCR guard does not skip at all: vendoring the weights
removed its one legitimate trigger — a blocked model hub — and a skip
branch with no reachable cause is an invisible pass waiting to happen. A
renamed enum, a changed constructor, a rejected params dict or a lost
weight file all fail the test, because all of them are now our bug rather
than the environment's. Since pytest reports a skip as success, the
backend CI job additionally runs `scripts/check_engine_skips.py` over the
JUnit report and fails if any test skipped for a rapidocr or tesseract
reason.

### Confidence gate

If the Tesseract path's mean word confidence is below
`LIBRARY_OCR_CONFIDENCE_THRESHOLD` (default 65.0) — or no words were
found at all — the router rasterizes the PDF pages at 300 dpi and
retries them through the photo path. Tesseract word confidence and
RapidOCR box confidence are **not comparable** (the OCR benchmark measured
RapidOCR near-constant at 97–99 regardless of quality), so the winner is
decided by text yield, never by cross-engine confidence: the retry is
kept iff it produced at least 0.8× Tesseract's character count
(`RETRY_MIN_TEXT_RATIO`), otherwise Tesseract's result stands. Both raw
confidences are recorded in `OcrResult.gate` (and the `ocr_completed`
event detail); the retained `confidence` stays on the chosen engine's
own scale, with `engine` naming which. The `searchable.pdf` artifact
from the Tesseract run is kept either way (it is still the right viewing
artifact; only `ocr_text`/`ocr_confidence` come from the winning
engine).

### Persistence

The `run_ocr` job hook stores the result on the document: `ocr_text`,
`ocr_confidence`, `page_count`, and `searchable_pdf` (boolean: the
artifact exists in the derived dir). It appends an `ocr_completed`
ingestion event with `{engine, confidence, pages, characters}` — the
"born-digital PDF skipped OCR" assertion is `engine == "text-layer"`
in that event. On error it appends `ocr_failed` with the error message
and re-raises (so the standard `failed` handling also applies).

## Extraction (`library.extraction`)

The `extract` pipeline stage turns the document — normally its OCR text;
for thin scans or unusable OCR, the original file itself (see "Input
selection") — into structured metadata
with Claude: kind, sender, recipient,
title, summary, dates, total amount + currency, language, suggested tags. The
guiding invariant is that **extraction is best-effort**: whatever
happens here — API failure, unusable input, budget exhausted, feature
disabled — the document still reaches `indexed` and stays searchable by
its OCR text. Only the pipeline machinery itself can fail a document.

### Models and structured outputs

`client.messages.parse()` (async SDK, structured outputs GA) is called
with the Pydantic schema `library.extraction.schema.ExtractedMetadata`;
the SDK converts the model to a JSON schema (with
`additionalProperties: false`) and returns a validated instance via
`response.parsed_output`. The SDK retries 429/5xx itself.

- **Primary model:** `claude-haiku-4-5` ($1/$5 per MTok).
- **Escalation:** if the parsed result reports `confidence: "low"`, or
  the response fails to parse/validate, the document is retried **once**
  on `claude-sonnet-4-6` ($3/$15 per MTok). When the primary ran on OCR text,
  this retry sends the **original file** (vision) rather than the same text —
  see "Input selection" below. The escalated result is used even if its
  confidence is also low (there is nothing better to do).

### Schema (`library.extraction.schema.ExtractedMetadata`)

| Field | Type | Notes |
| --- | --- | --- |
| `kind_slug` | enum | The 16 seeded kind slugs (`invoice` … `other`, plus `tax`, including the general-reference kinds `reference`, `research`, `note` and `quote` — a priced offer not yet owed, excluded from spend totals); enforced by the JSON schema, so the model cannot invent kinds. The enum is the single source for the built-in set: `KIND_SLUGS = get_args(KindSlug)` in `library.extraction.schema`, pinned to the migration-seeded set by `tests/test_migrations.py`. A household that added or deleted kinds gets its own enum for the call: see "A household's own kinds" below. |
| `sender_name` | `str \| None` | Canonical short organisation/person name. The **signer** (sign-off) is the sender for letters/emails. |
| `recipient_name` | `str \| None` | The person **or organisation** the document is addressed **to**, in short canonical form (e.g. "John"). A salutation that names someone ("Dear/Beste/Geachte/T.a.v. …") is the primary signal. When it names no one ("Geachte heer/mevrouw", "Dear Sir or Madam"), the name at the top of the address block is the recipient, a company included. `None` only for impersonal material, or a generic greeting with no address block. |
| `addressee_raw`, `signer_raw` | `str \| None` | The **verbatim** salutation-target / sign-off names, copied as printed before canonicalisation (`addressee_raw` takes the address block's first line when the salutation names no one). Additive (default `None`); feed the hybrid recipient path and the deterministic cross-checks. |
| `title`, `summary` | `str` | Always in **English** (translated from the source language if needed — prompt-enforced); summary ≤ 2 sentences (also prompt-enforced — string length constraints are not supported in structured-output schemas). |
| `document_date`, `due_date`, `expiry_date` | `date \| None` | Wire format is an ISO `YYYY-MM-DD` string; a before-validator trims it and maps empty/placeholder values to `None`, so sloppy-but-harmless output degrades to "no date" while a truly malformed date raises (and triggers escalation). The prompt and per-field descriptions define them distinctly: **document_date** = issue date; **due_date** = an act-by deadline (pay/respond/renew — Dutch "vervaldatum" on an invoice); **expiry_date** = a validity end ("geldig tot", "verloopt"). |
| `amount_total` | `str \| None` | Decimal string, parsed defensively (currency symbols stripped, `12,50` → `12.50`); unparseable values become `None` rather than failing the document. Converted to `Decimal` when applied. |
| `currency` | `str \| None` | ISO 4217; anything that is not three letters becomes `None`. |
| `language` | enum | `nld` / `eng` / `mixed` / `unknown`. |
| `tags` | `list[str]` | Normalised to lowercase slugs, deduplicated, capped at 8 client-side (array length constraints are also unsupported in the schema). |
| `topics` | `list[str]` | Human-readable topic phrases (kept as prose, **not** slugified) for general-reference material — what the document covers. Stripped, case-insensitively deduplicated, capped at 12. Empty (`[]`) for transactional paperwork. Persisted to the `documents.topics` JSONB column (migration 0010). |
| `confidence` | enum | `high` / `low` — `low` triggers escalation (the gate is binary). |
| `reasoning_note` | `str \| None` | One-line note when something needed judgement. |

Numeric min/max, string-length, and array-length constraints are not
supported by structured outputs, so everything of that shape is either
prompt-instructed or normalised by validators.

### Input selection

- **Email recipient hint:** when the document arrived as an email attachment, a
  one-line text block is appended to the user content naming who the email was
  addressed to (`_email_context_block` / `build_user_content(...,
  recipient_hint=…)`). It is a hint, not an override — a recipient named in the
  document itself still wins.
- **Normal case:** the user message is the document's `ocr_text`. Text up
  to `MAX_TEXT_CHARS` (8,000) is sent whole. **Longer text is sampled, not
  truncated** (`_sample_long_text`): `_SAMPLE_WINDOWS` (6) evenly-spaced
  windows — the first anchored at the start, the last at the end — are
  joined by a `[...]` marker, capped at `MAX_TEXT_CHARS_LONG` (24,000). This
  keeps head, middle, and tail of long general-reference material (manuals,
  papers, notes) in front of the model while spend stays bounded; the marker
  tells the model not to read across the gaps.
- **Garbage/empty OCR** (stripped text < 20 chars) and the original is
  a PDF or image: the original file is sent directly as a base64
  `document` (PDF) or `image` content block. HEIC/HEIF uses the derived
  `converted.jpg` (Claude does not accept HEIC). Files over 5 MB are
  not sent — extraction is skipped gracefully (`reason:
  "file_too_large"`). TIFF and text without usable OCR text are skipped
  with `reason: "input_unusable"`.
- **Thin-scan density trigger (vision on the primary call):** when OCR
  actually ran (`ocr_confidence` is set — born-digital text-layer documents
  have it NULL and are exempt) and the stripped OCR text averages fewer than
  `LIBRARY_EXTRACTION_VISION_MIN_CHARS_PER_PAGE` (default 800) characters per
  page, the **primary** call sends the original file (vision) instead of the
  text — the same `force_file` path the escalation uses. Rationale: a garbled
  scan can come back *confidently wrong* on text (prod doc 150: a 460-char
  1-page till receipt self-reported `confidence: "high"`, so the
  low-confidence escalation below never fired); density is an input-based
  signal that acts before the model answers. Threshold calibration: the
  scanned receipts that failed on text ran 321–460 chars/page (prod docs
  144/150 — must trigger), while scanned letters average ~2,700 and contracts
  ~10,000 chars/page (must not trigger); born-digital receipts (540–1,000
  chars/page) are exempt via the `ocr_confidence IS NULL` gate, not the
  threshold. If the original cannot be sent (unusable mime, missing artifact,
  oversized), the primary falls back to plain text — the trigger never fails
  a document that extracts today. Setting the threshold to `0` disables the
  trigger entirely. The empty/garbage floor (`MIN_TEXT_CHARS`, above) is
  unchanged and independent of this trigger.
- **Vision escalation (thin-OCR recovery):** when the primary pass ran on OCR
  text and comes back **low-confidence**, the escalation re-attempts with the
  **original file** (`build_user_content(..., force_file=True)`) instead of
  re-sending the same text — an image PDF whose OCR captured only the letterhead
  (so the amount/recipient/date never reached the model) is then *read* by the
  escalation model off the page. It stays a single escalation call (2 total). If
  the original can't be sent (unusable mime, missing, or oversized) it falls back
  to the text escalation, so behavior never regresses; the escalated result's
  `input_mode` records what was actually sent (`document`/`image` vs `text`).
  When the density trigger already sent the file on the primary call, a
  low-confidence result still escalates once — the escalation simply reuses
  the same vision content (there is nothing better to send).

### Prompt

A versioned system prompt (`PROMPT_VERSION` in
`library.extraction.extractor`) describes Library, the kinds taxonomy, and
the Dutch+English domain. It now frames the archive as **two groups** —
transactional paperwork (invoices, receipts, …) and general reference
material (manuals, reference docs, research papers, notes) — and adapts the
instructions accordingly: a 2-sentence summary for paperwork but 3–6
sentences plus `topics` for general material, and an explicit note that a
missing sender/date/amount is normal for reference material and must **not**
be treated as a low-confidence signal (so clean general docs are not flagged
for review). It also gives explicit, contrasting guidance for the fields users
most often see blank or wrong: the **salutation** identifies the recipient (or,
when it names no one, the **address block**) and the **sign-off** identifies the
sender; **due_date** (an act-by deadline) is
distinguished from **expiry_date** (a validity end), including the Dutch
"vervaldatum" (due) vs "verloopt/geldig tot" (expiry) trap; and a short rubric
disambiguates overlapping `kind_slug` pairs (invoice vs receipt, **quote vs
invoice**, utility-bill vs invoice, **tax vs utility-bill**, letter vs contract, …).
`PROMPT_VERSION` is currently `"2026-12-18.1"`, which lets the recipient be an
organisation and takes it from the address block when the salutation names no
one ("Geachte heer/mevrouw" above a company's address returned no recipient
before). `"2026-12-12.1"` made the kind list the household's own (next paragraph). `"2026-12-11.1"` added the `tax` kind: an
assessment, demand, refund decision, return request or other letter from a tax
authority about tax (the national tax office, a municipality's tax department, a
water board; Dutch cues "aanslag", "belastingdienst", "voorlopige aanslag",
"gemeentelijke belastingen", "waterschapsbelasting"). `utility-bill` is now only
a recurring charge from an energy, water, telecom or internet provider, so
municipal levies (property tax, waste and sewer charges) are `tax`. Existing
documents keep their kind until re-extracted or edited. `"2026-12-07.1"` made a receipt's `reference` the number of the
invoice it pays rather than its own receipt number: two documents whose
references differ are never one payment, so a receipt carrying its own number
was counted beside its invoice (#296, [money-facts.md](money-facts.md) §3).

**A household's own kinds (#307).** The kinds a document can get are the
household's rows in `kinds`, read for each extraction by `load_offered_kinds`
(`library.extraction.kinds`): the built-in kinds it still has, then the kinds it
added, by slug. A household whose kinds are exactly the built-in set gets the
unchanged prompt and the unchanged `ExtractedMetadata` schema. Any other
household gets:

- a schema whose `kind_slug` enum is its own slugs (`metadata_model_for`, a
  `pydantic.create_model` subclass of `ExtractedMetadata`, so every validator
  still applies). A kind the household deleted is not offered; a household with
  no kinds gets `kind_slug: null`.
- a prompt whose kind list is those slugs, followed by one line per kind of its
  own (`slug (Name): hint`), and one line per built-in kind it gave a hint.

A kind's **hint** (`kinds.hint`, migration 0097, 300 characters at most) is what
the household says belongs under the kind and what does not; it is set in
Household → Taxonomy → Kinds, or with `POST /api/kinds` and
`PATCH /api/admin/kinds/{slug}`. Names and hints are household text inside a
prompt, so `prompt_safe` flattens each to one line and caps its length. The
schema is cached by its slug tuple, so editing a hint changes only the prompt.
`extra["extraction"]["household_kinds"]` records the household's own slugs that
were offered on a run. A household is offered at most 50 kinds of its own
(`MAX_OWN_KINDS`), the first it added: each one adds a line to every prompt,
and nothing else limits how many a household has. A household past the cap gets
a warning in the worker log on each extraction. The review rules still know
only the built-in kinds: a household's own kind is never a money kind there.
`"2026-07-26.1"` added the quote rule: a quote (Dutch
"offerte", "vrijblijvende aanbieding") is a priced offer for work not yet done
and not yet owed, so carrying a total never on its own makes it an invoice.
Existing documents keep whatever they were classified as until they are
re-extracted — see "Backfill (stale prompt version)" below. From
`"2026-07-14.1"` the sender rule is hardened for receipts: `sender_name` must
be the **printed merchant/organisation name** on the document, never a generic
category word such as "Restaurant" or "Shop" — when no name is legible the
model must return null instead (the `generic_sender` validation rule catches
any that slip through). The same semantics are mirrored into per-field
`Field(description=…)` on the schema (Anthropic's structured-output guidance
recommends per-field descriptions). All free-text fields (title, summary,
reasoning_note) are **in English** (translated from the source language when the
document is e.g. Dutch), while the `language` field still records the *detected
source* language. The prompt version, model
and token usage of every run are stored on the document
(`extra["extraction"]`) and in the audit trail, so a future prompt
change can identify documents extracted with an older prompt.

### Applying results (`library.extraction.apply`)

On success:

- **Sender** is upserted by case-insensitive name match among the
  household's senders (create if new).
- **Recipient** resolution follows a **priority ladder**: the recipient named in
  the document itself is the overriding signal, and the contextual fallbacks only
  fire when the document names nobody. All tiers are **fill-only** and skipped
  once a user has edited `recipient_id`. Every tier looks only in the
  document's household (see "Within the household" below):
  1. **Document-stated recipient (rung 1).** The LLM's `recipient_name` (or the
     verbatim `addressee_raw` when it gave only that) is resolved by
     `match_existing_recipient` (`extraction/apply.py`): first against the
     household's members (by username / display name → that member's recipient
     in the household), then against the household's recipients by
     case-insensitive name, and failing that (extraction only) by a loose match that ignores
     punctuation and spacing ("Voorbeeld B.V" finds "Voorbeeld B.V."; among
     several loose matches the oldest recipient wins). A match is always assigned. If
     the name matches **nothing**, a plain recipient is **created**
     (`upsert_recipient`) — but only when the extraction is **high-confidence**,
     so a garbled-OCR guess can't seed a junk row (it drops through instead). This
     is the "hybrid" model: a confident "Beste heer de Vries" becomes recipient
     "heer de Vries" even if that person was previously unknown.
  2. **Email `To:` (rung 2).** When the document named nobody usable,
     `resolve_recipient_from_email` (`extraction/apply.py`) matches the `To:`
     addresses on `extra["email_to"]` against the `email_forward_addresses` of
     the household's members (case-insensitive, via `match_user_by_email`) and
     sets that member's recipient in the household. For forwarded mail the outer `To:` is the dropbox, so ingest also
     parses the **original** `To:`/`Aan:` from the forwarded body
     (`_forwarded_to_addresses` in `email_ingest`) and lists it **first**, so the
     earliest known recipient in the chain wins.
  3. **Owner (uploader) (rung 3).** If recipient is *still* unset and the document
     has an `uploader_id`, it is attributed to that owner's recipient in the
     household (`get_or_create_user_recipient`). An uploader who is no longer a
     member of the household gets none, and the recipient stays unset. For email, `uploader_id` comes from the
     forwarder's `From:` (`resolve_sender_owner`); for the **inbox folder** and
     **paperless importer** — which have no inherent uploader — it comes from the
     `import_default_owner` setting (unset = the document stays unowned and relies
     on rungs 1–2). A user's manual edit still wins over every rung.

  The **manual** edit path (`apply_document_update`, `PATCH /api/documents/{id}`)
  also uses `upsert_recipient`, unconditionally — a user assigning a recipient by
  hand always creates it if new. Its match is exact apart from case, never the
  loose one rung 1 uses: a person who adds "J C Voorbeeld" beside a stored
  "J.C. Voorbeeld" gets the spelling they typed.

  **Within the household.** `users` belongs to no household: a user is in a
  household through `household_memberships`, and may be in several. So a name
  or an address resolves to a user only through the members of the document's
  household. A user of another household never matches, even when no member
  has that name and they are the only user who does. When two members match
  one name (one's username is the other's display name) or one forwarding
  address, the lower user id wins. A member's recipient is the one linked to
  them **in that household**: a user who belongs to two households has a
  recipient in each, at most one per household (`UNIQUE (household_id,
  user_id)` on `recipients`, migration 0053), and a document resolves to the
  one in its own household. `get_or_create_user_recipient` makes it when it is
  missing, adopting an unlinked recipient of the member's name, and makes none
  for a user who is not a member. A new household seeded with a founding member
  (`seed_household(..., founder_user_id=...)`) starts with that member's
  recipient.
- **Kind** is resolved by slug to the household's seeded `kinds` row.
- **Tags** are get-or-created by slug among the household's tags and merged
  into the document's tag set (never removed).
- Scalar fields (`title`, `summary`, dates, `amount_total`, `currency`,
  `language`) are set; `None` extraction values never null out existing
  data, and `language` is only set when not `unknown`.
- `topics` is written to `documents.topics` when the model returned any
  (and the field is not user-edited); like the other fields it is recorded
  in `fields_set`.
- `extra["extraction"]` records `{prompt_version, model, confidence,
  input_tokens, output_tokens, cost_usd, escalated, input_mode,
  fields_set, reasoning_note, addressee_raw, signer_raw}`, plus
  `skipped_fields` when anything was withheld. The `raw` pair are the verbatim
  salutation/sign-off names the model read; they power the deterministic
  recipient/sender cross-checks in `validation.py`.

**Allocated amounts are withheld, and said so.** On a document whose amount is
split across spend lines, re-extraction leaves `amount_total`, `currency` and
`amount_kind` alone — migration 0035's deferred trigger refuses an
`amount_total` write that would orphan the allocation, and the other two
denominate and interpret that number, so writing them while the amount stays
pinned to the lines makes the document disagree with itself (and
`amount_currency_coupling` cannot catch it, being an XOR on *presence*). The
skip withholds a **change**, never a fill: a document whose currency was never
extracted still gains one. Withheld fields are listed in `skipped_fields`, in
`extra["extraction"]` **and** in the `extraction_completed` event, which is
what the document timeline renders as its "Left unchanged" line.

**User edits win.** Re-extraction overwrites previous *extraction*
values but never user-edited ones: any field name listed in
`extra["user_edited_fields"]` (populated by the metadata-editing
surfaces) is skipped, and `fields_set` records which fields
the extractor actually wrote.

### Re-running extraction

`library.jobs.extract_document(document_id)` is a Procrastinate task
that re-runs extraction for one document (e.g. after a prompt upgrade),
independent of pipeline status. It is idempotent in the sense above:
extraction-owned fields are overwritten, user-edited fields and
existing tags are preserved.

```python
from library.jobs import defer_for_document, extract_document
await defer_for_document(extract_document, document_id=123)
```

### Backfill (stale prompt version)

`library backfill` re-enqueues the full `extract_document → markdown_document`
(→ embed) path for documents whose extraction `prompt_version` is **missing or
different** from the current `PROMPT_VERSION`, so an existing corpus picks up the
latest prompt, long-doc sampling, `topics`, and structure-preserving markdown
chunking.

Because re-extraction re-runs the current prompt, it is also how an existing
corpus picks up **recipient/sender/date** improvements: bumping `PROMPT_VERSION`
makes every older document "stale", and re-extraction now fills the
document-stated recipient (rung 1). To do the recipient-bearing kinds first
without re-paying for the whole archive, scope with `--kinds`:

```console
library backfill                              # general kinds on an old prompt version
library backfill --kinds letter,invoice,receipt   # recipient-bearing kinds first
library backfill --limit 100                  # throttle: first 100 matching ids only
library backfill --all-kinds                  # consider every kind, not just general
library backfill --include-current            # re-enqueue regardless of prompt version
library backfill --dry-run                    # count + scope only; enqueue nothing
```

- **`--general-only` (default) / `--all-kinds`.** By default only the
  general-reference kinds (`manual`, `reference`, `research`, `note`) are
  considered, so transactional documents (invoices, receipts, …) are **never
  re-paid for**. `--all-kinds` lifts that restriction.
- **`--kinds a,b,c`** restricts to the named kind slugs (overriding the
  general/all default) — e.g. `letter,invoice,receipt` to backfill
  recipient-bearing documents first for cost control. Pair with `--dry-run` to
  see counts before spending.
- **`--include-current`** re-enqueues documents already at the current prompt
  version too (e.g. to pick up a markdown-chunking change).
- **`--dry-run`** prints how many documents would be enqueued (with the kind +
  version scope) and enqueues nothing.

Like the other backfills it re-runs the same path new uploads use, so it honours
`extra["user_edited_fields"]` and the daily extraction budget — over-budget
documents are skipped worker-side (`extraction_skipped`, `reason: "budget"`) and
can be re-queued the next day. The CLI only enqueues; the worker must be running
to do the work.

### Backfill summaries

Documents ingested before extraction generated a summary have
`summary IS NULL`. `library backfill-summaries` enqueues an
`extract_document` task for each indexed, non-deleted document that still
lacks a summary, so they get one through the same path new uploads use —
under the current prompt that summary (and title) is in English regardless
of the document's language:

```console
library backfill-summaries              # all indexed docs with no summary
library backfill-summaries --limit 100  # first 100 only (throttle/budget)
```

Because it re-runs full extraction, it honours `extra["user_edited_fields"]`
and the daily extraction budget (`LIBRARY_EXTRACTION_DAILY_BUDGET_USD`):
documents beyond the budget are skipped with an `extraction_skipped`
(`reason: "budget"`) event and can be re-queued the next day. The worker
must be running to do the work; the command only enqueues the jobs.

## Extraction quality (`library.extraction.validation`, `library.extraction.judge`)

After the metadata is written, `apply_extraction` runs deterministic validation
and (separately) supports a batch eval harness for aggregate accuracy measurement.

### Validation rules

Pure, deterministic, zero API cost. `validate(document, ...)` returns a list of
`Finding(rule, field, severity, message)` dataclasses. All current findings have
`severity="warn"`.

| Rule | Field(s) | Fires when |
|---|---|---|
| `amount_grounding` | `amount_total` | Amount is set but its digit sequence is absent from `ocr_text` (normalised: strips currency symbols and separators, also checks the integer part), **and** it is not the sum of two distinct money figures printed in the text. The sum case is a dual-fuel energy statement, which prints the electricity total and the gas total but never their sum. Distinct, because an email prints each figure twice. **Only fires when extraction read the OCR text** (`extra.extraction.input_mode == "text"`, or a legacy doc with no recorded mode): when the model read the page *image* instead (`input_mode` `document`/`image` — the vision fallback or born-unusable-OCR path), the amount was grounded in the image, so its absence from thin OCR is expected and the rule is suppressed. |
| `date_plausibility` | `document_date`, `due_date`, `expiry_date` | `document_date` is in the future or before 1990-01-01; or `due_date`/`expiry_date` is before `document_date`. When `document_date` is absent, a `due_date`/`expiry_date` before 1990-01-01 still fires ("implausibly old"). |
| `due_expiry_grounding` | `due_date`, `expiry_date` | A date is set but the OCR text shows **only** the opposite kind of cue word — bilingual (Dutch/English) sets in `validation.py`: due (`vervaldatum`, `te betalen voor`, `due by`, …) vs expiry (`geldig tot`, `verloopt`, `valid until`, …). Catches the model mislabeling a due date as expiry (classically a Dutch "vervaldatum") and vice-versa. |
| `amount_currency_coupling` | `currency` | Exactly one of amount/currency is set (the rule checks both fields; the finding's `field` attribute is `currency`) |
| `ocr_confidence_gate` | (document) | `ocr_confidence` is below `LIBRARY_EXTRACTION_VALIDATION_OCR_FLOOR` (default 50.0). **Suppressed when extraction read the page image** (`input_mode` `document`/`image`): the accepted result did not consume the OCR text, so its confidence says nothing about the extraction — same image-vs-text gate as `amount_grounding`. |
| `no_text_extracted` | (document) | `ocr_text` is empty or whitespace-only **and** extraction did not read the page image (`input_mode` `document`/`image` — the same guard as `amount_grounding`, so a vision-rescued photo is not nagged for the case the fallback exists to handle). The document still reaches `indexed` — that invariant is deliberate, the original is stored and OCR can be re-run — but with no text it is invisible to search and to Ask, so it must not pass silently. **Also seeded at the OCR stage** (`jobs.run_ocr` → `flag_textless_document`, plus an `ocr_empty` event), because a textless document normally takes extraction's `ExtractionSkipped("input_unusable")` branch and every skip path returns before validation runs — so relying on extraction's validation would leave the one document that most needs flagging unflagged. The OCR-stage seed is a floor: it is skipped when a `validation` payload already exists, so a pipeline resume cannot overwrite a richer finding set with this single one. |
| `decoration_image` | (document) | The document is an `image/*` whose OCR text has fewer than **20 non-whitespace characters** (`_DECORATION_IMAGE_MAX_CHARS`, mirroring the extractor's `MIN_TEXT_CHARS`) **and** whose extraction grounded nothing: no `amount_total`, no `document_date`, no sender. Thin OCR alone is deliberately not enough — below `MIN_TEXT_CHARS` the extractor reads the image itself (vision fallback), which rescues real photographed receipts; those come back with an amount/date/sender and stay quiet here. A logo grounds none of the three (titles/summaries don't count — the model happily invents "Company X logo"). Names the real cause so it doesn't hide behind the generic `empty_extraction`/`missing_*` reasons in the review queue. Same name as the email selection rule, different layer: this one runs at extraction over documents already filed. |
| `empty_extraction` | (document) | Kind is `other` or unset **and** no sender, no `document_date`, no `amount_total`, **and** no `title` and no `summary`. A clean general document (reference/research/note) that has a real title/summary but no sender/amount/date is therefore **not** flagged. |
| `missing_sender` | `sender_id` | `sender_id` is unset **and** either `amount_total` is set (a bill/receipt whose payee we couldn't identify) **or** the document is signed — a sign-off cue (`met vriendelijke groet`, `best regards`, …) or a stored `signer_raw` — but no sender was resolved. |
| `missing_recipient` | `recipient_id` | `recipient_id` is unset but the document appears to name an addressee — a stored `addressee_raw`, or a salutation cue (`dear`, `beste`, `geachte`, `t.a.v.`, …) in the OCR text. Surfaces the "a personally-addressed document has a recipient" expectation. |
| `missing_amount` | `amount_total` | `amount_total` is null but the OCR text carries a payment/due cue (`te betalen`, `vervaldatum`, `due by`, …) **and the kind is monetary** (invoice/receipt/utility-bill/quote/tax). The classic thin-OCR image-PDF miss — the letterhead's payment line was OCR'd but the body's total was not. Scoped to monetary kinds so a passport's "vervaldatum" (expiry) doesn't spuriously flag. A safety net for the confident-but-wrong case the vision escalation (low-confidence only) does not catch. **A tax filing letter is exempt:** kind `tax`, no printed amount in the text (a currency sign or code beside a digit, or a figure written as money such as `1.234,00`, because OCR often drops the euro sign), and either the tax office's filing-letter title word or three or more filing-period mentions. It says when to file and pay and never how much, so there is no amount to have missed (#311). An assessment names its period once or twice and stays flagged. |
| `missing_date` | `document_date` | `amount_total` is set but `document_date` is null **and the kind is monetary** (invoice/receipt/utility-bill/quote/tax). The date analogue of `missing_amount` for the confident-but-wrong thin-OCR case: a receipt/invoice whose total was read but whose printed date was not — a bill or receipt always carries one. |
| `generic_sender` | `sender` | The resolved sender's **name** case-insensitively equals — full-string, never substring — one of the bilingual (Dutch/English) category words in `_GENERIC_SENDER_NAMES` (`restaurant`, `café`, `shop`, `winkel`, `supermarkt`, `garage`, `apotheek`, …). A category word is not a merchant name, so the extraction is effectively useless for finding the document later. A real name that merely *contains* a category word ("Garage Spaarndam") does **not** fire, and a null sender does not fire (that is `missing_sender`'s job). Requires the caller to thread the resolved sender name into `validate(..., sender_name=…)`. |
| `self_reported_low` | (document) | `extra["extraction"]["confidence"] == "low"`. The message carries the model's own one-line `reasoning_note` when present (e.g. "the extractor was unsure: two candidate totals on page 2"), falling back to a generic line otherwise. |
| `email_attachments_dropped` | (document) | The document came from an email whose *other* attachments could not be added (`extra["email_siblings_dropped"]` is non-empty). The message lists the dropped filenames. See "Email-in". |
| `email_item_ambiguous` | (document) | The email item was flagged `probably_noise` during selection — `extra["email_selection"]["verdict"]`, set by the optional LLM label pass (the only verdict it ever writes for a flagged item). The message carries the flag's reason. See "Email item selection". |

**The two email rules also run at ingest.** `email_attachments_dropped` and
`email_item_ambiguous` read only `Document.extra` (hints the email channel
stamps at creation), so they live in the pure `email_findings` helper that
`ingest_file` runs when the document is created — the flag and its
`needs_review` status are visible **immediately**, without waiting for (or
depending on) extraction. A later successful extraction re-derives the status
via the full `validate()` (which includes the same rules), so the flag
survives; extraction's early-return paths leave the ingest-time status
untouched.

**Repairable findings.** `missing_date`, `missing_sender`, and
`generic_sender` do double duty: besides flagging the document for review,
they arm the fill-only repair pass that runs at the tail of the markdown stage
and reads the missing value off `pages_markdown` — see "Fill-only extraction
repair" under the Markdown layer.

**Cue-word grounding, not date-format parsing.** The recipient/sender/date
cross-checks (`due_expiry_grounding`, `missing_recipient`, `missing_sender`
sign-off branch) match bilingual **cue words** in the OCR text, not localized
date formats — the fiddly locale date-format matching is still out of scope.
Per-field and "multiple candidate value" confidence (e.g. "ambiguous sender")
are also out of scope — `ExtractedMetadata` carries one global `confidence` and
one value per field, so those reasons would need a schema change, not just a new
rule.

### `review_status` lifecycle

`documents.review_status` is a Postgres enum (`verified` / `needs_review` /
`unreviewed`), added in **migration 0006** (default `unreviewed`, indexed).

- Any open finding ⇒ `needs_review`; none ⇒ `unreviewed`.
- `POST /api/documents/{id}/verify` ⇒ `verified`, resolving every open finding;
  `POST …/findings/resolve` resolves one, and the last one sets `verified`;
  `POST …/findings/reopen` clears every resolution ([api.md](api.md) §1.8.3).
- Re-extraction (or backfill) re-derives the status from fresh findings.
- A resolution carries forward through every revalidation while its finding
  fires on the value it was resolved at; a change to that field drops it
  (`validation.apply_resolutions`).

### `extra["validation"]` shape

Written by `revalidate_document` in `apply.py`, which extraction, edits,
repair and `library backfill-validation` all run:

```json
{
  "prompt_version": "2026-12-07.1",
  "findings": [
    {"rule": "amount_grounding", "field": "amount_total", "severity": "warn",
     "message": "214.60 does not appear anywhere in the document's text"}
  ],
  "resolved": [
    {"rule": "missing_recipient", "field": "recipient_id", "value": null,
     "resolved_at": "2026-06-21T10:05:00Z", "resolved_by": 3}
  ],
  "validated_at": "2026-06-21T10:00:00Z"
}
```

`findings` holds the open findings, an empty list when none fire; `resolved`
holds the findings a person accepted, each with its field's value then. The `validation` key on the
detail API response (`GET /api/documents/{id}`) exposes this blob directly.

### `extra["corrections"]` shape

Every field edited via `PATCH /api/documents/{id}` appends a record to
`extra["corrections"]` (the corrections flywheel). This is both a ground-truth
label source for the eval harness and a mining-ready shape for later few-shot
improvement:

```json
{
  "field": "amount_total",
  "original_value": "120.00",
  "corrected_value": "12.00",
  "source_excerpt": "…Totaal € 12,00…",
  "prompt_version": "2026-12-07.1",
  "model": "claude-haiku-4-5",
  "corrected_at": "2026-06-21T10:00:00Z"
}
```

`source_excerpt` is a best-effort ±40-character window from `ocr_text` around
the original value (empty string when not locatable — never blocks the edit).

### Backfill

To seed `review_status` for an existing corpus (the migration itself does not
backfill — fast and reversible):

```console
library backfill-validation              # all non-deleted documents
library backfill-validation --limit 100  # first 100 only (throttle)
```

Idempotent: re-running recomputes from current field values using the current
rule set. Useful after deploying new validation rules.

**Post-deploy sweep (2026-07-14 receipt hardening).** After deploying the
`missing_date`/`generic_sender` rules, the density trigger, and the repair
pass, sweep the existing corpus:

1. `library backfill-validation` — flags every existing dateless monetary
   document and generic-named sender (`missing_date`/`generic_sender`) so
   they surface in the review queue. Zero API cost.
2. Re-extract the flagged documents: per document via
   `POST /api/documents/{id}/extract` (the re-run now benefits from the
   thin-scan density trigger), or in bulk with
   `library backfill --kinds receipt` — the `PROMPT_VERSION` bump to
   `2026-07-14.1` makes every pre-hardening document stale, so the backfill
   picks them all up. Note the difference in what gets re-run:
   `POST …/extract` queues the extraction task only, while the bulk
   backfill enqueues the markdown task per document as well — whose tail
   now includes the fill-only repair pass (its `already_repaired` guard
   keeps repeated backfills from re-spending).
3. **Prod document 150** (the scanned restaurant receipt that motivated this
   work) is the canary: after the sweep it should carry a real merchant name
   and `document_date` — or a `needs_review` flag if recovery failed.
4. Repair re-points documents away from a generic sender but never deletes
   the row, so the prod sender **"Restaurant"** needs a one-off manual
   merge/delete afterwards (admin Metadata tab: rename-or-merge, or
   reassign-then-delete).

### Eval harness — `library eval-extractions`

Combines two ground-truth sources to produce per-field accuracy numbers:

- **Flywheel accuracy** — over every document with `extra["corrections"]`:
  fields the extraction got right vs. total fields set.
- **Judge agreement** — LLM-as-judge (`judge.py`) grades each sampled
  document's extracted fields against its OCR text, returning
  `correct`/`wrong`/`unsupported` per field. Runs on the configured judge model
  (default `claude-sonnet-4-6`). **Batch-only** — never called from the live
  pipeline.

Results are printed as a per-field table and persisted to the `eval_runs` table
(migration 0006) with `prompt_version`, `model`, `version_mix` (full
prompt/model distribution so a mixed-version sample is visible, not misleading),
`sample_size`, `per_field` (JSONB), and `overall`.

```console
library eval-extractions --sample 50   # judge 50 documents (deterministic head-slice)
library eval-extractions --all          # judge all documents with OCR text
```

Sampling is currently a deterministic head-slice (`eligible[:N]`). Random
seeded sampling is a documented follow-up.

### Failure, skip, and cost handling

| Condition | Event | Document |
| --- | --- | --- |
| `LIBRARY_EXTRACTION_ENABLED=false` | `extraction_skipped` `{reason: "disabled"}` | continues to `indexed` |
| No `LIBRARY_ANTHROPIC_API_KEY` | `extraction_skipped` `{reason: "missing_api_key"}` | continues to `indexed` |
| Already extracted at the current `PROMPT_VERSION` (pipeline resume) | `extraction_skipped` `{reason: "already_extracted", prompt_version}` | continues to `indexed`, metadata untouched |
| Daily budget spent | `extraction_skipped` `{reason: "budget", spent_usd, budget_usd}` | continues to `indexed` |
| The household's monthly AI cap is used up | `extraction_skipped` `{reason: "household_budget", spent_usd, cap_usd}` | continues to `indexed` |
| The cap refuses the escalation after a usable low-confidence first call | `extraction_escalation_skipped` `{reason: "household_budget", spent_usd, cap_usd}`, then `extraction_completed` with `escalation_refused` | the first call's metadata applied, `review_status: needs_review` |
| Unusable/oversized input | `extraction_skipped` `{reason: "input_unusable" \| "file_too_large"}` | continues to `indexed` |
| API error after SDK retries, double parse failure | `extraction_failed` `{error, prompt_version}` | continues to `indexed` |
| Success | `extraction_completed` `{model, prompt_version, confidence, input_tokens, output_tokens, cost_usd, escalated, input_mode}` | metadata populated |

`already_extracted` guards the **pipeline** only — it is what stops a resume in
the post-hook window (see "`process_document` — pipeline") from paying twice.
The `extract_document` task passes `force=True`, so the re-extract endpoint, the
note-edit reprocess, the importer, and `library backfill` (including
`--include-current`) all re-extract exactly as before.

**Cost guard:** every completed call stores its estimated cost
(`cost_usd`, from the pricing constants above) in the event detail, and every
model call is a row of the AI spend ledger
([llm-backends.md §9](llm-backends.md)). Before each extraction, one query sums
today's spend in the ledger, across every household, on the surfaces
`extraction` **and** `extraction_repair` (the fill-only repair pass draws on
this same budget; see "Fill-only extraction repair" under the Markdown layer);
at or over `LIBRARY_EXTRACTION_DAILY_BUDGET_USD` (default 5.0) extraction is
skipped with `reason: "budget"` until the next UTC day. The markdown, email
label and matter classification budgets read the ledger the same way, each on
its own surface.

The household's **monthly AI cap** is checked at each call: over it, the call
is not made, and extraction, repair and markdown record their `*_skipped`
event with `reason: "household_budget"` (facet labelling records
`facet_labelling_skipped`, matter classification
`matter_classification_skipped`). The document continues to `indexed`.

**Budget-skip visibility & recovery.** A burst that exhausts the daily budget
leaves documents `indexed` but without LLM metadata. These are surfaced so they
are not lost silently: the admin **System** view reports
`stats.documents_budget_skipped` — the count of documents whose *latest*
extraction or markdown outcome was a budget skip, for the daily budget or the
household's monthly cap (a later success clears it), computed by
`library.budget_backfill`. Recover them by running `library
backfill` (see "Backfill" above), or set `LIBRARY_BUDGET_BACKFILL_ENABLED=true`
to let the daily `backfill_budget_skipped` task (03:17 UTC, after the budget
resets) re-enqueue them automatically; a document its household's cap skipped
is re-queued only once that household is under its cap again. The auto-backfill is **off by default**
because it spends money.

Every configured `*_model` knob (extraction, escalation, judge, markdown,
ask) must have a row in `MODEL_PRICING_USD_PER_MTOK`
(`library.extraction.pricing`); a `Settings` with an unpriced model fails
at startup rather than silently recording cost 0 and defeating the budget gate.

## Matter classification (`library.matter_classifier`)

A **business matter** is an evergreen subject category (car insurance, health
insurance, subscriptions) a document may belong to any number of. Each household
has its own vocabulary: members add matters and the household's admins curate
them (see [admin.md](admin.md) §1.2.7 and [api.md](api.md) §1.22). The pass
offers the model only the document's household's matters.
Documents are filed into matters by a **separate, standalone LLM pass**, not by
the main extraction call.

**Why a separate pass.** Keeping classification out of extraction lets the matter
vocabulary evolve — a matter added, renamed, or its `hint` reworded — and the
existing corpus be re-filed cheaply with one small call per document, without
re-running the expensive full extraction. It reads only the document's
already-extracted title, summary, and sender.

**Where it runs.** Deferred as its own best-effort job at the tail of the
`extract` stage (`classify_document_matters`, wired in `library.jobs`): the job
is queued right after extraction commits and runs in parallel with the later
pipeline stages. A queue error never propagates — matter classification can
**never** block, fail, or stall a document's ingest — but it is not silent
either: `_defer_best_effort` records a `job_defer_failed` ingestion event on
the document, so a follow-up job that was never enqueued is visible rather
than lost.

The pipeline's defer carries `skip_if_classified=True`, so if a resume re-runs
the `extract` branch and queues the job a *second* time, that duplicate returns
without calling Anthropic once the document is stamped with the current
classifier `prompt_version`. The guard deliberately lives on the **job**, not in
`apply_matter_classification`: `sweep-matters --all` re-runs merge mode over
already-classified documents on purpose (to pick up a new or re-hinted matter),
and a guard inside the classifier would silently turn that into a no-op. It is
evaluated when the job runs, not when it is deferred, so a duplicate queued
behind the original still sees the original's stamp.

**Contract** (`apply_matter_classification`): one Anthropic structured-output
call (`matter_classifier_model`, default `claude-sonnet-4-6` — the
"car-related-but-not-car-*insurance*" judgement rewards nuance, and the call is
infrequent) is given the document's title/summary/sender plus the current matter
vocabulary (each shown as `slug: name — hint`) and returns the subset of
**existing** slugs that clearly apply. The prompt biases toward **precision**:
match the document's *primary subject*, honour a hint's exclusions, and leave a
document unfiled rather than force a weak match. Disciplines mirror the
extraction/email-label passes:

- **Two write modes.** *Merge* (the ingest default) only adds slugs that are in
  the vocabulary and not already attached — it never removes, so a re-run can
  only add. *Replace* (the `--reclassify` sweep) sets the document's matters to
  exactly the fresh prediction, correcting earlier mis-filing. In **both** modes
  a document with `matters` in `extra["user_edited_fields"]` (a manual edit via
  `PATCH /api/documents/{id}`) is **skipped entirely** before any write, so
  replace only ever touches auto-assigned memberships and hand-curation is never
  overwritten. Hallucinated/unknown slugs are ignored; the pass never invents a
  matter.
- **Fail-open + budget-gated.** A disabled/blown budget, an empty vocabulary, a
  missing API key, an API error, or an unparseable response all return with no
  write. Spend is capped by `matter_classification_daily_budget_usd` (default
  \$3), summed from today's `matter_classifier` rows of the AI spend ledger
  across every household, like extraction. A household over its monthly AI cap
  records `matter_classification_skipped` and makes no call.

Provenance is stamped onto `extra["matter_classification"]` (model,
`prompt_version`, `mode`, `cost_usd`, the matched / newly-attached / removed
slugs, token counts).

**Backfill — `library sweep-matters`.** Because the pass only runs at ingest,
re-file an existing corpus after a vocabulary change with the CLI:

- default: enqueues only never-classified documents (no
  `extra["matter_classification"]` provenance), in merge mode.
- `--all`: every non-deleted document, still merge mode (add-only).
- `--reclassify`: every non-deleted document in **replace** mode — clears each
  document's auto-assigned matters and re-predicts. This is the flag to use after
  sharpening a hint or adding a category, because merge mode alone cannot undo an
  earlier wrong membership.

`--dry-run` reports the candidate count without enqueuing and `--limit N` caps the
batch. The worker must be running to do the work. See [admin.md](admin.md) §1.2.7
for the operator workflow.

## Markdown layer (`library.markdown`)

The `markdown` pipeline stage renders each document page as clean
GitHub-flavored markdown using Claude vision, grounded on the OCR text.
This produces a structured, layout-aware representation: real tables
(including borderless/columnar tables reconstructed from the page image),
headings, lists, and emphasis. The markdown feeds the embed stage (richer
semantic retrieval) and the detail-view markdown tab; it also supplies
page provenance for Ask citations (see [ask.md](ask.md)).

**Full-text search reads the markdown layer too.** The concatenated per-page
markdown is denormalized onto `documents.pages_markdown` (a generated column
can only read same-row columns, so it cannot reach `document_pages`), and the
two generated FTS tsvector columns index `coalesce(pages_markdown, ocr_text)` —
preferring the markdown, falling back to raw OCR when a document has no pages
(migration `0025_fts_page_markdown`). So a thin-OCR image PDF is findable by
body text OCR never captured, and search snippets (`ts_headline`) are drawn
from the same source. `pages_markdown` is a search-only mirror kept in sync by
the app wherever page rows are written — `apply_markdown` (both the vision and
born-digital passthrough paths) and `notes_service.apply_body` — via
`markdown.apply.document_markdown_text`; `document_pages` remains the source of
truth for page content. Born-digital docs and notes have
`pages_markdown == ocr_text`, so the `coalesce` indexes the body once.

### Generation

Module `library.markdown` mirrors the shape of `library.extraction`:
`renderer.py` rasterizes pages, `schema.py` defines the structured-output
schema, `generator.py` calls the vision model, and `apply.py` handles
guards and persistence.

**Rasterization.** Pages are rasterized with pypdfium2 (the same library
used by thumbnails and the OCR confidence probe). The rendering scale is
`min(_PDF_RENDER_SCALE, long_side_px / long_side_pt)`, so a large-point
page never produces a bitmap much larger than the intended output — PDF
pages are rendered close to the target size, capped at the 2.0× upper
bound (~144 dpi). For Pillow-decoded images (JPEG/PNG/HEIC), a pixel-count
budget (~40 MP) is enforced before decoding; `DecompressionBombError` is
caught and treated identically — both result in `[]` (the document is
skipped with `reason: "input_unusable"`).

| Input type | Pages rendered |
|---|---|
| `application/pdf` | each page (capped at `LIBRARY_MARKDOWN_MAX_PAGES`) |
| `image/tiff` | the OCR-produced `searchable.pdf`'s pages |
| `image/jpeg`, `image/png` | the single image → one page |
| `image/heic`, `image/heif` | the derived `converted.jpg` → one page |
| `text/markdown`, `text/plain`, `.docx` | **no vision call** — born-digital text is its own markdown layer (see below) |

**Model call.** One `client.messages.parse()` call (async SDK, structured
outputs) per page-image batch, with content `[page images…] + [one text
block: ocr_text as grounding, truncated to `MAX_GROUNDING_CHARS` = 12,000
characters, followed by the instruction]` and schema `DocumentMarkdown
{pages: list[PageMarkdown]}` where `PageMarkdown = {page_number: int,
markdown: str}`. Pages are sent in batches of
`LIBRARY_MARKDOWN_PAGE_BATCH` (default 10); the per-batch results are
concatenated. `PROMPT_VERSION` is recorded with every run (currently
`"2026-06-21.1"`).

**Page numbering.** Returned pages are sorted by their reported
`page_number`, then re-assigned absolute positions (`offset + 1`,
`offset + 2`, …) clamped to the batch's image count. This means a
mis-numbered or short model response can never invent a page that has no
image.

**Coverage.** A batch yielding zero pages contributes nothing; if the
whole document yields zero pages, generation raises `MarkdownSkipped
("input_unusable")`. A document over `LIBRARY_MARKDOWN_MAX_PAGES` renders
only its first N pages (logged); pages beyond the cap have no markdown row
and their chunks fall back to `ocr_text`-style page-less embedding.

### `document_pages` storage (migration 0007)

Each rendered page is stored as one row in `document_pages`:

| Column | Type | Notes |
|---|---|---|
| `document_id` | FK `documents.id` ON DELETE CASCADE | |
| `page_number` | `int` | 1-based, part of PK |
| `markdown` | `text` | the page's rendered markdown |
| `char_count` | `int` | `len(markdown)` — cheap diagnostics |
| `created_at` | `timestamptz` | server default `now()` |

Primary key is `(document_id, page_number)`. The `Document.pages`
relationship uses `lazy="raise"` + `passive_deletes=True`, mirroring
`chunks` — per-page markdown is never wanted on a normal document load.
`apply_markdown` deletes and replaces a document's pages on each run,
making re-generation idempotent.

Migration 0007 also adds `document_chunks.page_number int | NULL`. `NULL`
means "no page provenance" — the document had no markdown layer (skipped,
failed, or text-only), or the chunk came from a page past the render cap.

### Pipeline stage (`markdown`) and best-effort contract

`run_markdown(session, document)` in `library.jobs` is the stage hook,
placed between `run_extraction` and `run_embed`. It calls
`apply_markdown(session, document, settings)` from `library.markdown.apply`,
then hands the document to the fill-only extraction repair pass
(`maybe_repair_extraction` — see "Fill-only extraction repair" below), which
is equally best-effort and never fails the stage.

**Born-digital text bypass.** For `text/markdown` and `text/plain` the raw
file content is already the authoritative text layer (captured verbatim as
`ocr_text` by the OCR passthrough), so `apply_markdown` short-circuits to
`_apply_born_digital_markdown`: it writes that body as a single
`DocumentPage` (page 1) with **no Anthropic call, no budget spend, and no
`markdown_max_pages` cap**, and records `markdown_completed` with
`{engine: "passthrough", model: null, pages: 1, cost_usd: 0.0}` (or
`markdown_skipped {reason: "no_text"}` for an empty body). Markdown documents
thus get a clean per-page layer (and page-aware embedding) for free; only
PDFs and images reach the vision model.

**Best-effort, identical contract to extraction.** For the remaining
(non-text) inputs, any of the following
causes `apply_markdown` to record a skip/failed event and return normally;
the document continues to `embed` and reaches `indexed`:

| Condition | Event |
|---|---|
| `LIBRARY_MARKDOWN_ENABLED=false` | `markdown_skipped` `{reason: "disabled"}` |
| No `LIBRARY_ANTHROPIC_API_KEY` | `markdown_skipped` `{reason: "missing_api_key"}` |
| Pages already generated at the current `PROMPT_VERSION` (pipeline resume) | `markdown_skipped` `{reason: "already_generated", prompt_version}` |
| Daily budget spent | `markdown_skipped` `{reason: "budget", spent_usd, budget_usd}` |
| The household's monthly AI cap is used up | `markdown_skipped` `{reason: "household_budget", spent_usd, cap_usd}` |
| Renderer returns no images (oversized, corrupt) | `markdown_skipped` `{reason: "input_unusable", mime \| error}` |
| Born-digital `text/markdown`/`text/plain` with content | `markdown_completed` `{engine: "passthrough", model: null, pages: 1, cost_usd: 0.0}` |
| Born-digital text with empty body | `markdown_skipped` `{reason: "no_text"}` |
| Generation yields no pages | `markdown_skipped` `{reason: "input_unusable", detail}` |
| API error after SDK retries | `markdown_failed` `{error, prompt_version}` |
| Success | `markdown_completed` `{model, prompt_version, pages, input_tokens, output_tokens, cost_usd}` |

`already_generated` is checked against the `markdown_completed` events, which
carry the generator's `prompt_version` and are committed together with the page
rows they describe. It guards the **pipeline** only: `markdown_document`
(`library backfill`, `backfill-markdown`, the budget backfill) passes
`force=True` and always regenerates. The born-digital passthrough writes no
`prompt_version`, so it is never guarded — re-running it costs nothing.

The accepted limitation: a final DB-commit failure after the API call can
fail the document — the same edge case exists in extraction.

### Fill-only extraction repair (`library.extraction.repair`)

A narrow second chance for the scanned-receipt failure shape (prod doc 150):
extraction left `document_date` NULL and/or the sender a generic category word
("Restaurant"), while the markdown stage's **vision** output plainly contains
the real merchant name and printed date. At the **tail of the markdown stage**
— `run_markdown` in `library.jobs`, and the `markdown_document` backfill task —
`maybe_repair_extraction` gets one look at `pages_markdown` and asks
`LIBRARY_EXTRACTION_MODEL` (structured output, single call, no escalation, own
`REPAIR_PROMPT_VERSION`) to read **only** `sender_name`, `document_date`,
`amount_total`, and `currency` off it — no kind, title, or summary: repair
fills gaps in an extraction that already ran, it never re-describes the
document. There is no new pipeline status; the pass is part of the markdown
stage and shares its best-effort contract (a repair failure is logged, gets an
`extraction_repair_skipped {reason: "error"}` event, and never fails the
stage).

**Trigger.** Repair runs only when *all* of these hold, otherwise it records
an `extraction_repair_skipped` event with the first matching reason (checked
in this order; no API call is made on any skip path):

| Skip reason | Condition |
|---|---|
| `disabled` / `missing_api_key` | Repair is **extraction** spend, so extraction's own switches govern it (`LIBRARY_EXTRACTION_ENABLED`, `LIBRARY_ANTHROPIC_API_KEY`) |
| `no_markdown` | `pages_markdown` is empty — nothing to read |
| `no_extraction` | `extra["extraction"]` is absent (extraction never ran/was skipped) — without it repair would become a covert extraction pass for disabled/skipped documents |
| `already_repaired` | `extra["extraction_repair"]["prompt_version"]` equals the current `REPAIR_PROMPT_VERSION` — the idempotency guard; backfills and markdown re-runs never re-spend on the same document |
| `no_gaps` | Re-running `validate()` yields none of the repairable findings `missing_date` / `missing_sender` / `generic_sender` |
| `budget` | Today's **extraction** spend is at/over `LIBRARY_EXTRACTION_DAILY_BUDGET_USD` (checked last so a clean document is never mislabelled a budget skip) |
| `household_budget` | The household's monthly AI cap refused the call (`{reason, spent_usd, cap_usd}`) |

**Fill-only apply semantics (the safety property).** Scalars
(`document_date`, `amount_total`, `currency`) are written **only when
currently NULL** and not listed in `extra["user_edited_fields"]`. The sender
is filled when unset; additionally, an existing sender whose name is itself on
the `_GENERIC_SENDER_NAMES` blocklist (full-string casefold match) **may be
replaced** by a non-generic repair result — the one deliberate carve-out,
since a bare "Restaurant" is useless for finding the document. A non-generic
or user-edited sender is never touched, a repair result that is itself a
generic word is never written, and the old generic `senders` row is re-pointed
away from, not deleted. Sender resolution reuses `upsert_sender`
(case-insensitive match-or-create).

**Provenance, revalidation, budget.** A successful call stamps
`extra["extraction_repair"]` = `{prompt_version, model, input: "markdown",
confidence, input_tokens, output_tokens, cost_usd, fields_filled}` (also the
idempotency marker — it is written even when nothing qualified to fill) and
records `extraction_repair_completed` with the same detail plus the `gaps`
that triggered it. Validation and `derive_review_status` are then re-run
(via `revalidate_document`), so a fully repaired document leaves
`needs_review` while a still-incomplete one stays flagged. Repair spend counts
toward the **extraction** daily budget, not the markdown one: both gates sum
today's AI spend ledger rows on the `extraction` **and** `extraction_repair`
surfaces (`EXTRACTION_SPEND_SURFACES` in `extraction/apply.py`), so each sees
the combined total. The call also counts against the household's monthly AI
cap.

### Page-aware embedding

After the markdown stage, `run_embed` picks a chunker by MIME type and
checks for `document_pages`:

- **Chunker.** `text/markdown` documents use `chunk_markdown` (structure
  preserving — packs whole blank-line-delimited blocks, so headings, list
  items and tables survive; a single oversized block falls back to the
  word-packer). Every other type uses `chunk_text` (greedy word packing).
  Note this keys on the document's MIME type, so vision-generated markdown
  pages on a PDF are still chunked with `chunk_text`; only born-digital
  markdown gets `chunk_markdown`.
- **If pages exist:** chunk each page's markdown, carrying `chunk_index`
  continuously across pages, and tag every `DocumentChunk` with its
  `page_number`.
- **Else (no pages):** chunk `ocr_text`, with `page_number = NULL`.

The `embedded` event gains a `page_aware: bool` field so it is clear which
path ran.

### Backfill

```console
library backfill-markdown              # all documents without pages
library backfill-markdown --limit 100  # first 100 only (throttle)
library backfill-markdown --include-existing  # re-render all documents
```

Enqueues a `markdown_document` Procrastinate task per document. That task
runs `apply_markdown`, then the fill-only extraction repair pass (see
"Fill-only extraction repair" above — its `already_repaired` guard keeps
re-runs from re-spending), then `run_embed` so the chunks are replaced from
the new pages. Idempotent; the worker must be running.

### `GET /api/documents/{id}/markdown`

Returns the assembled per-page markdown ordered by page number:
`{page_count: int, pages: [{page_number: int, markdown: str}]}`. Returns
an empty `pages` list (not 404) when the document has no markdown layer.
Backs the detail-view markdown tab.

## Inbox folder (`library.inbox`)

A watched drop directory: anything placed there is ingested through the
same `ingest_file` service as an upload (`source=inbox`), in the household
`LIBRARY_INBOX_HOUSEHOLD_ID` names (see "Household" below). This is the primary
scanner flow — iOS Notes scan exports land in a Syncthing-synced folder that is
(or is mounted at) the inbox dir. An inbox file has no inherent uploader, so
set `LIBRARY_IMPORT_DEFAULT_OWNER` to a username to attribute scans to an owner —
that lets the owner-as-recipient fallback (rung 3) fire when a scan states no
recipient of its own. Unset = the document stays unowned and relies on the
recipient named in the document itself. The owner must be a member of the
inbox folder's household: otherwise the watcher logs a warning and files the
document with no uploader.

An unowned document's push goes to every member of the household who asked for
one, and so does the push for a file the watcher refuses
([jobs-and-notifications.md](jobs-and-notifications.md) §1.5.2).

**Renamed on 2026-12-23.** This was the "consume folder". The old setting names
(`LIBRARY_CONSUME_*`, and `LIBRARY_CONSUMED_DIR` for `LIBRARY_PROCESSED_DIR`)
still work: the new name wins when both are set, and the worker logs a warning
for each old one in use. Stored documents changed from source `consume` to
`inbox` in migration 0098; their ingestion events keep the source they
recorded. An archive that relied on the old default folder (`consumed`, beside
the inbox) is not moved: rename it to `processed-documents`, or point
`LIBRARY_PROCESSED_DIR` at it. The compose default folder moved from
`/data/consume` to `/data/inbox`. A scan folder still mounted over the old one is
not read, and the worker logs a warning at startup while files wait in it: move
the mount, or set `LIBRARY_INBOX_DIR=/data/consume`.

The watcher runs **inside the worker process**: when
`LIBRARY_INBOX_DIR` is set, `python -m library.worker` starts a
`InboxWatcher` task alongside the Procrastinate worker (same event
loop, clean shutdown together). Unset (the default) the feature is off
and the worker behaves exactly as before.

### Flow

```
file appears in {LIBRARY_INBOX_DIR}
  │
  ├─ candidate? (extension in EXTENSION_TO_MIME; not a dotfile / Syncthing
  │   temp / *.part; not under the configured processed/failed archive
  │   dirs) ── no ─► ignored entirely
  ├─ stability wait: size+mtime must be unchanged for
  │   LIBRARY_INBOX_STABILITY_S (re-sampled until stable, up to a
  │   5-minute cap) ── still changing at the cap ─► skipped; retried on
  │   the next filesystem event (or the next startup sweep)
  ├─ ingest_file(content, filename, source=inbox)
  │    ├─ new document ─► row + "received" event + process_document job
  │    └─ duplicate    ─► "duplicate_upload" event on the existing row
  ├─ success (incl. duplicate) ─► move to {LIBRARY_PROCESSED_DIR}/YYYY/MM/
  │   (or unlink when LIBRARY_INBOX_ON_SUCCESS=delete)
  └─ rejected (unsupported MIME, oversize, soft-deleted duplicate,
      household storage full, household gone or being erased)
      ─► move to {LIBRARY_FAILED_DIR}/ + warning log
```

Details and decisions:

- **The extension filter is a pre-filter, not the type decision.**
  `inbox.EXTENSION_TO_MIME` maps each accepted extension to the MIME type it
  is expected to sniff as; its only job is to avoid reading files that cannot
  possibly be ingestible. The authoritative decision is still `detect_mime` on
  the content inside `ingest_file`. It is a map rather than a bare set of
  extensions so the invariant `set(EXTENSION_TO_MIME.values()) ==
  ALLOWED_MIME_TYPES` is testable — and that equality is what keeps the two
  sides from drifting. They had drifted: `.docx` upload support shipped
  2026-07-07 and every other surface was threaded through, but this filter was
  not, so a `.docx` dropped in the inbox folder was ignored without a trace
  (it is not even moved to `failed/` — a non-candidate is never read).
- **Stability before ingest.** iOS Notes/Syncthing copies arrive
  incrementally. The watcher samples `(size, mtime)` and only ingests
  once two samples `LIBRARY_INBOX_STABILITY_S` apart match. A file
  still growing after ~5 minutes is **skipped, not force-ingested**:
  ingesting a partial copy would store truncated bytes under their own
  content hash (a junk document that dedup can never repair, since the
  complete file hashes differently). Skipping is safe — the writer's
  next write emits another event, and the startup sweep catches
  anything that completed while nobody was watching.
- **Startup sweep.** Before watching, the watcher recursively processes
  every candidate file already present — files dropped while the worker
  was down are not lost.
- **Single-flight.** An in-flight set keyed on path makes duplicate
  events for the same file (watchfiles emits add *and* modify during a
  copy) result in one ingest. Events arriving for a path already being
  processed are dropped; the stability wait inside the in-flight
  processing observes any further writes anyway.
- **Ignored names.** Dotfiles (any path component starting with `.`,
  which covers Syncthing's `.syncthing.<name>.tmp` temps), Syncthing's
  legacy `~syncthing~<name>.tmp` pattern, `*.part` partial downloads,
  and everything under the configured processed/failed archive dirs
  (relevant when an override places an archive dir within the inbox
  tree).
  Syncthing writes to a temp name and renames into place, so the
  finished file appears atomically as a single `added` event.
- **Duplicates are archived too.** A file whose content already exists gets
  a `duplicate_upload` event on the existing document and is archived
  like a success — the document is in the household, so the drop is done.
- **Failures.** Unsupported MIME, content over
  `LIBRARY_MAX_UPLOAD_BYTES`, a soft-deleted-duplicate collision, or a
  household at its storage quota
  move the file to `{LIBRARY_FAILED_DIR}/` with a warning log. No
  ingestion event is written — these paths never create a document row,
  and `ingestion_events.document_id` is non-nullable, so the failed dir
  plus the log *is* the audit trail. Transient errors (database down,
  I/O) do **not** go to `{LIBRARY_FAILED_DIR}/`: the file stays in
  place and is retried on a later event or the next sweep.
- **Per-file isolation.** All per-file exceptions are caught and logged
  inside the watcher loop; nothing a dropped file does can take down
  the Procrastinate worker sharing the process.
- **Watch failures are retried.** When the folder preparation, the sweep or
  the watch itself fails, the watcher logs it and starts over after a pause:
  5 seconds, doubling with each failure in a row, up to 60 seconds. Each
  retry begins with a sweep, so files dropped while the watch was down are
  filed as soon as it is back. The first failure logs
  `inbox: watching <dir> failed; retrying in 5s` with its traceback; later
  ones in the same run log one line each (`failed again (N in a row: ...)`).
  A watch that ran at least 60 seconds before failing starts a fresh run of
  retries. The case this exists for: the inbox folder is an NFS mount, and
  a NAS reboot leaves its handle stale (`Stale file handle`, errno 116). The
  mount recovers by itself, but until 2026-12-18 the watcher stopped on that
  first error, the worker kept running without it, and every later scan
  waited in the folder until someone restarted the worker. A missing
  household is the one failure that still stops it (see "Household" below).
- **Household.** Every file is ingested in the household
  `LIBRARY_INBOX_HOUSEHOLD_ID` names (default 1): its document, events and
  jobs belong to that household, and the session that writes them hands it
  to Postgres. One folder files into one household. Before it sweeps or
  watches anything, the watcher checks that the household exists. When it
  does not, the watcher stops with `the inbox folder is not watched:
  LIBRARY_INBOX_HOUSEHOLD_ID is N, and there is no household N. Set it to
  the id of an existing household and restart the worker.`, logged by the
  worker, which carries on processing jobs. Files dropped meanwhile wait in
  the folder for the next start. The watcher also checks the household
  before each file: when it is gone or being erased, the file is moved to
  `{LIBRARY_FAILED_DIR}/` with the warning `inbox: <path> not filed:
  household N is being erased; moved to <target>` (or `is gone`), and
  nothing is filed.

### Archive layout

Successful files are moved to
`{LIBRARY_PROCESSED_DIR}/YYYY/MM/<original name>` — year/month of
filing, so the archive stays browsable. Failures go to
`{LIBRARY_FAILED_DIR}/<original name>`. Both dirs default to
**siblings of the inbox dir** (`<parent-of-inbox-dir>/processed-documents` and
`<parent-of-inbox-dir>/failed`) and are created at worker startup, so
the inbox dir itself holds only pending items. Moves are EXDEV-safe:
`os.replace` on the same filesystem, with a copy-based fallback when
the archive dir sits on a different mount. Name collisions get a
numeric suffix (`scan-1.pdf`). Set `LIBRARY_INBOX_ON_SUCCESS=delete`
to unlink instead of archiving.

Earlier releases kept both archive dirs *within* the inbox dir
(`consumed/` and `failed/` directly under it). On startup the
worker runs a one-time migration: any legacy trees found there are
moved into the configured locations (collision-safe merge, EXDEV-safe)
and the emptied legacy dirs are removed. Subsequent startups are
no-ops.

### Supported extensions

`.pdf .jpg .jpeg .png .heic .heif .tif .tiff .txt .md .markdown .docx`
(case-insensitive).
Anything else is ignored in place — extensionless or unknown files are
*not* moved to `{LIBRARY_FAILED_DIR}/`, because Syncthing folders routinely contain
foreign files (e.g. `.stfolder`) that are not ours to touch. Content
validation still happens at ingest: a `.pdf` that is not actually a PDF
is rejected by MIME sniffing and lands in `{LIBRARY_FAILED_DIR}/`.

### Syncthing / NAS notes

- The compose worker sets `LIBRARY_INBOX_DIR=/data/inbox` inside
  the shared `/data` volume. In production, bind-mount your
  Syncthing-synced folder over it (e.g.
  `- /srv/syncthing/scans:/data/inbox`).
- **Archive dirs must live on a persistent mount.** The sibling
  defaults (`<parent-of-inbox-dir>/processed-documents` and `…/failed`) are
  right when the inbox dir sits inside a persistent volume (the
  compose default resolves to `/data/processed-documents` and `/data/failed`). But
  when the inbox dir is its **own mount root** — as in production,
  where the NFS export is bind-mounted directly at `/inbox` — the
  parent is the ephemeral container root and the archive would be lost
  on container replacement. Production must set
  `LIBRARY_PROCESSED_DIR=/data/processed-documents` and
  `LIBRARY_FAILED_DIR=/data/failed` explicitly (in the proxmox-setup
  compose) before deploying an image with this behavior.
- Archived files no longer sync back to the device that dropped them:
  the archive dirs sit outside the Syncthing-synced inbox folder by
  design, so `/inbox` holds only pending items.
- **inotify does not cross NFS/SMB.** If the inbox dir is a network
  mount (NAS export, SMB share), file events never reach the container —
  set `LIBRARY_INBOX_FORCE_POLLING=true` so watchfiles polls instead
  (`LIBRARY_INBOX_POLL_INTERVAL_S` controls the poll cadence). A
  local bind mount synced by a Syncthing *on the same host* does not
  need polling.

## Email-in (`library.email_ingest`)

A periodic Procrastinate task (`library.jobs.poll_email_inbox`) polls an
IMAP mailbox and ingests every supported attachment through the same
`ingest_file` service as an upload (`source=email`; the uploader is
resolved from the sender — see "Sender → owner attribution" below). When a
message has no ingestable attachment, the email body itself is ingested
instead (see "Body ingestion" below), so a mail that *is* the invoice works
too. The
feature is off until `LIBRARY_EMAIL_HOST` is set — the schedule still
ticks (cron built from `LIBRARY_EMAIL_POLL_MINUTES`, default
`*/10 * * * *`), but the task returns immediately.

### Flow

```
poll_email_inbox fires (every LIBRARY_EMAIL_POLL_MINUTES minutes;
    overlap-guarded — the task's queueing_lock/lock keep at most one poll
    queued and at most one running, so a slow IMAP round-trip cannot pile
    up concurrent runs)
  │
  ├─ LIBRARY_EMAIL_HOST unset ─► instant no-op
  ├─ connect (IMAP over TLS, port 993; every socket op bounded by
  │   LIBRARY_EMAIL_IMAP_TIMEOUT_SECONDS) and select LIBRARY_EMAIL_FOLDER;
  │   create LIBRARY_EMAIL_PROCESSED_FOLDER if missing
  └─ for every message in the folder (ALL, seen flags untouched):
       ├─ LIBRARY_EMAIL_ADDRESS set: route it by the token in the address it
       │   was delivered to (Delivered-To, then X-Original-To, then To/Cc;
       │   never From). An unknown, expired or ambiguous token, the bare
       │   dropbox, or a household being erased ─► moved to
       │   LIBRARY_EMAIL_REJECTED_FOLDER, before any model call. Unset
       │   (deprecated): every message goes to LIBRARY_EMAIL_HOUSEHOLD_ID
       ├─ sender not on the household's allowlist (routed: its own list, its
       │   members' verified account emails and, for the operator's household
       │   alone, LIBRARY_EMAIL_ALLOWED_SENDERS; it denies by default;
       │   unrouted: LIBRARY_EMAIL_ALLOWED_SENDERS, empty lets anyone in)
       │   ─► HELD for review (verdict sender_unknown) when
       │   LIBRARY_EMAIL_HOLD_ENABLED + LIBRARY_EMAIL_HOLD_UNKNOWN_SENDERS
       │   (both default true); with either off ─► skipped, left in place
       ├─ classify EVERY attachment (two-pass): sniff MIME, then the
       │   deterministic noise gate (inline signature images, tiny pixels/icons,
       │   decoration images — ≥ 2 of the filename/size/shape signals —
       │   calendar/vCard/PKCS7/TNEF parts ─► a quiet `filtered` drop); in the
       │   allowed set and within LIBRARY_MAX_UPLOAD_BYTES ─► an ingestable
       │   candidate; otherwise a recorded drop (oversize / unsupported_type)
       ├─ the message's files (its attachments, else its body) would take the
       │   household past its storage quota ─► HELD (verdict quota_exceeded),
       │   before the label pass, whatever the hold switches say
       ├─ (optional) LLM label pass: one Anthropic call per email judges the
       │   surviving attachments AND the body, each keep|probably_noise, plus
       │   the WHOLE email (email_verdict file|hold); probably_noise ─► ingest
       │   AND flag needs_review — unless the item is an image with ≥ 1
       │   decoration signal, which skips quietly (llm_noise_corroborated);
       │   email_verdict=hold ─► the
       │   message is HELD (verdict llm_hold) before anything is ingested.
       │   OFF by default; fail-open (any failure ⇒ file, never a hold)
       ├─ per candidate: ingest_file(source=email) — new document or
       │   `duplicate_upload`; a per-attachment error is recorded as a drop
       │   and the NEXT candidate still runs (one bad file never aborts siblings)
       ├─ every surviving document is stamped with the email's dropped siblings
       │   under extra["email_siblings_dropped"], so validation surfaces an
       │   `email_attachments_dropped` review reason ("N other attachments
       │   could not be added: …") — the files are never lost silently
       ├─ if no attachment produced a document ─► ingest the email BODY when it
       │   clears the substance gate (quoted replies / signatures / footers
       │   stripped); HTML→Markdown (text/markdown), else plain text (text/plain);
       │   a body-only mail BELOW the gate ─► HELD (verdict below_substance,
       │   with LIBRARY_EMAIL_HOLD_BELOW_SUBSTANCE, default true) instead of
       │   being quietly filed away
       ├─ nothing ingested (no new document, no duplicate) and there were
       │   user-facing drops ─► HELD (verdict nothing_ingested); all-duplicate
       │   mail still files to Processed
       ├─ a HELD message: durable held_emails row FIRST (row-before-move), then
       │   moved to LIBRARY_EMAIL_HELD_FOLDER; it skips the Processed move and
       │   the attachments-dropped push, and fires an opt-in `email_held` push
       │   instead — see "Held for review" below
       ├─ emit the one-line decision trace (one per processed or held message)
       │   and persist it as an `email_selection` event on each new document;
       │   a processed email with ≥ 1 skipped item also writes one durable
       │   email_selection_traces row (see "Email item selection" below)
       ├─ any dropped attachment ─► a per-message WARNING summary and a
       │   best-effort "Attachments not added" push to the resolved owner
       │   (reuses the processing_error opt-in), sent only AFTER a successful
       │   Processed move (at-most-once per message); quiet `filtered` noise is
       │   NOT surfaced (it never flags a real document)
       ├─ move the message to LIBRARY_EMAIL_PROCESSED_FOLDER (also for
       │   empty-bodied mails)
       └─ any per-message error ─► logged, message left in place for
           the next poll; the run continues with the next message
```

**Multiple attachments, only some relevant.** One email becomes **up to N
documents**, one per *useful* attachment. Every supported attachment is still
ingested by default — the loop is exhaustive, never "pick one" — but two gates
now remove the noise a forwarded mail carries (signature logos, tracking
pixels, calendar invites) and a third (optional) gate flags the ambiguous
middle. The full rules and config live in **"Email item selection"**
immediately below; how to debug an individual decision lives in the
[email-triage runbook](runbooks/email-triage.md). The guiding invariant is unchanged: **never
lose a real document.** A rejected-but-real file is still surfaced (recorded on
every sibling's `extra["email_siblings_dropped"]`, shown as the
`email_attachments_dropped` review reason, and pushed to the owner); only
unambiguous noise is dropped quietly (`filtered`), and even that is recorded in
the decision trace and recoverable from the IMAP `Processed` folder.

Details and decisions:

- **Idempotency is folder-based.** The move to the processed folder is
  what stops a message being scanned twice — not the IMAP seen flag,
  which a human reading the same mailbox would clobber. Content dedup
  in `ingest_file` (sha256, within the message's household) backs this up:
  if the same attachment arrives in a different mail for the same
  household, the existing document gets a `duplicate_upload` event and the
  new mail is still filed away. The same attachment sent to another
  household becomes that household's own document.
- **Sender hint for extraction/audit.** The recorded
  `received`/`duplicate_upload` event carries `email_from`,
  `email_subject`, and `email_message_id` alongside the standard keys
  (via `ingest_file`'s `extra_event_detail` parameter).
- **Household: each has its own address** (`library.email_routing`,
  `library.households.email_in`, migration 0061). One mailbox serves every
  household. `LIBRARY_EMAIL_ADDRESS` is its plain address, `local@domain`;
  a household's own address is `local+<token>@domain`, where the token is 128
  random bits written as 26 lowercase base32 characters. Every member can
  read it, and an admin replaces it (`GET /api/household/email` and
  `POST /api/household/email/rotate`, [api.md](api.md) §1.26.8). The token
  is the only thing that picks a household:
  - The recipients are read from the headers the receiving server wrote
    first, `Delivered-To`, then `X-Original-To`, and only then from `To:` and
    `Cc:`, which the sender wrote. The first of those that names a
    household's address on the dropbox decides. A header that names only the
    bare dropbox does not: some servers write the delivered address there
    with its `+tag` stripped, so the next header is read. `From:` is never
    read for routing: anyone can write any `From:`.
  - Two different tokens in the deciding header, or the bare dropbox beside a
    token there, make the message ambiguous. Ambiguous mail, mail with only
    the bare dropbox in every header, an unknown token, a token past
    its grace period, and mail for a household being erased or gone are all
    moved to `LIBRARY_EMAIL_REJECTED_FOLDER` (default `Library/Rejected`,
    created on first use). That happens before the allowlist and before any
    model call. Nothing is filed in another household, and nothing is dropped:
    the message stays in that folder.
  - A token is stored twice: as its sha256, which incoming mail is looked up
    by, and encrypted with `LIBRARY_SECRET_KEY`, so the address can be shown
    again. A household gets its address the first time a member reads that
    route. Rotating makes a new one, and the old one keeps routing for 7 days.
    The operator gives the operator's household the address it used before
    households with `library household email-token --household N --adopt
    <tag>` ([admin.md](admin.md)). Until the operator's household
    (`LIBRARY_EMAIL_HOUSEHOLD_ID`) has its address, the poll does not run:
    the mailbox is left untouched, so mail to an address about to be adopted
    waits rather than being rejected ([deployment.md](deployment.md) §1.7.7).
    A token rotated out stays stored after its grace ends, routing nothing,
    so held mail it routed can still be ingested. Routing reads only the
    hash. Issuing or showing an address needs `LIBRARY_SECRET_KEY`; after the
    key changes, the stored addresses cannot be decrypted and
    `GET /api/household/email` returns no address until an admin rotates it.
  - The same message delivered to two households' addresses arrives twice,
    once per address, and each copy is handled in its own household.
  - Logs name a message by its IMAP uid, with the reason it was rejected, the
    header that decided, the household id and the id of the token's row. They
    never contain the subject, the sender, the token or any hash of it: an
    adopted tag is chosen by a person, so a hash of it could be guessed back.
  - Every message's documents, events, held row, skip trace, notifications
    and label pass belong to its household, and so do the jobs it queues. The
    poll itself runs on system sessions, like the other periodic tasks; each
    message's writes run inside its household.
  - **Without `LIBRARY_EMAIL_ADDRESS` (deprecated).** This fallback is removed
    in the release after multi-household mail ships. Every message is filed in
    the household `LIBRARY_EMAIL_HOUSEHOLD_ID` names (default 1), as before
    households, and the worker warns at each poll. Before it connects, the
    poll checks that the household exists and is not being erased. When it is
    not, it logs `email poll skipped: LIBRARY_EMAIL_HOUSEHOLD_ID is N, and
    there is no household N. Set it to the id of an existing household.` (or
    that it is being erased) at error level and leaves the mailbox untouched.
- **Sender → owner attribution.** Before ingesting, the poller resolves
  the sender address to a user (`resolve_sender_owner`): the document is
  owned by (`uploader_id`) the member of the message's household whose
  `preferences.notifications.email_forward_addresses` contains the
  lowercased sender, the lowest user id when several do. On no match it
  falls back to the user named by `LIBRARY_EMAIL_DEFAULT_OWNER`, only in the
  operator's household (`LIBRARY_EMAIL_HOUSEHOLD_ID`) and only if that user
  is a member of it; otherwise the document stays unowned (the pre-feature
  behaviour). A sender only another household's member forwards from owns
  nothing here. The message's household is settled before this, by its
  address, and passed in. Ownership is what routes the
  success/error **Pushover notification** to the right person — see
  [jobs-and-notifications.md](jobs-and-notifications.md) §1.5. Note: if
  you forward from your own mail client the `From:` header becomes *your*
  address, so list the addresses you forward *from* in your settings.
- **Recipient auto-fill from `To:`.** The message's `To:` address(es) are
  captured onto `document.extra["email_to"]` (`_to_addresses` / `_event_detail`
  in `email_ingest.py`, seeded into `Document.extra` via `ingest_file`'s
  `extra_document` parameter). This is **rung 2** of the recipient ladder (see
  "Applying results" above): it fills the recipient only when the document itself
  named nobody usable. On a **forwarded** message the outer `To:` is the library
  dropbox, so `_event_detail` also parses the **original** `To:`/`Aan:` header out
  of the forwarded body (`_forwarded_to_addresses`) and lists it **first**, so the
  person the mail was really sent to — the earliest known recipient in the chain —
  is chosen over the dropbox. Each address is matched against the
  `email_forward_addresses` of the household's members (case-insensitive) and,
  on a hit, sets that member's recipient in the household. If none match, the **owner (uploader) fallback (rung 3)**
  attributes the document to whoever forwarded it (resolved from `From:`). Net
  effect for emails: the recipient comes from the document's own salutation first,
  else the earliest known email `To:` user, else the forwarding owner. It is
  **fill-only** (a document-stated recipient or a user's manual edit always wins)
  and reuses the same `email_forward_addresses` as sender→owner attribution.
- **Allowlist: each household's own, and it denies by default.** With
  `LIBRARY_EMAIL_ADDRESS` set, a message passes when its `From:` is on the
  household's list of allowed senders (an admin sets it with
  `PUT /api/household/email/senders`, at most 100), or is the account email of
  one of the household's members who may file documents (not a viewer), once
  that member has verified it ([accounts.md](accounts.md)) and while the
  account is active. The forwarding addresses a member types into their
  notification settings do not pass: anyone can type any address there. With
  no senders on the list and no such member, no one gets in. `LIBRARY_EMAIL_ALLOWED_SENDERS`, the
  instance-wide list from before, still passes for the operator's household
  (`LIBRARY_EMAIL_HOUSEHOLD_ID`) alone, until the release after
  multi-household mail ships; `library household import-email-senders
  --household N` moves it into that household's list. Without
  `LIBRARY_EMAIL_ADDRESS` the old rule holds: the env list is comma-separated
  and case-insensitive, and empty accepts mail from anyone. Rejected mail is **held for review**
  (verdict `sender_unknown` — see "Held for review" below) when
  `LIBRARY_EMAIL_HOLD_ENABLED` and `LIBRARY_EMAIL_HOLD_UNKNOWN_SENDERS` are on
  (both default); with either off it reverts to the old behaviour — left in
  the inbox with a warning log per poll until it is dealt with.
- **Body ingestion when there's no attachment.** When a message yields no
  attachment document — nothing attached, or nothing of a supported type —
  the email body itself is ingested as a document. The **HTML** body is
  preferred and **converted to Markdown** (stored as `text/markdown`) so
  invoice tables/formatting survive extraction, chunking (`chunk_markdown`),
  and the viewer, which renders Markdown; `script`/`style` subtrees are
  dropped first. When there is no HTML part, the **plain-text** body is stored
  as `text/plain`. (Storing raw `text/html` was rejected: the OCR router and
  markdown passthrough only handle `text/plain`/`text/markdown`, so a
  `text/html` document would fail extraction — see `run_ocr`.) The synthetic
  filename is the subject with a `.md`/`.txt` suffix (the suffix is what
  `detect_mime` reads to classify the body — see `_body_filename`). Body
  ingestion only fires when attachments produced *zero* documents, so an
  invoice PDF with a "see attached" cover note does not also spawn a body
  document. The body must also clear the **substance gate** (see "Email item
  selection" below): quoted replies, signatures, and mobile footers are
  stripped, and the remainder must reach `BODY_MIN_WORDS`/`BODY_MIN_CHARS`,
  so a contentless cover note ("FYI see attached") with no attachment files
  nothing. A genuinely empty-bodied mail also creates nothing and is filed away.
- **Sync IMAP off the worker loop.** imap-tools is synchronous; the
  poll runs in a thread (`asyncio.to_thread`) while each ingest call is
  marshalled back onto the worker's event loop, so the database session
  and job-queue connector stay on their home loop.

### Email item selection

A forwarded email is a list of candidates — `[body, attachment 1 … attachment N]`
— of which only some are worth filing. Selection decides each one's fate in three
layers, all in `library.email_ingest` (plus `library.email_label` for the LLM
layer). Overriding rule: **never lose a real document.** Nothing is deleted; an
item is either ingested, ingested-and-flagged, held for a human decision, or
recorded as a quiet/surfaced drop — and the original mail always survives in an
IMAP folder (`Processed`, or `Held` for a held email).

**Where each item is decided:**

| Item | Deciding stage | Possible verdicts |
| --- | --- | --- |
| Whole email | `email_verdict` (the LLM label pass, Layer 3) plus the deterministic hold triggers | `file` (proceed to the per-item verdicts below — the default and every failure path), or `held` (`llm_hold` / `below_substance` / `nothing_ingested` / `sender_unknown` / `quota_exceeded` — nothing is ingested; see "Held for review" below) |
| Attachment | `classify` (deterministic gate) | `ingested`, `duplicate`, `dropped` (oversize/unsupported/error — surfaced), `filtered` (signature_image / tiny_image / decoration_image / non_document_type — quiet) |
| Attachment | `llm_label` (optional, if enabled) | `flagged_ambiguous` (ingested **and** flagged needs_review), `filtered` (llm_noise_corroborated — quiet, when ≥ 1 decoration signal corroborates the verdict), or falls through to `ingested` |
| Body | `body_substance` | `ingested`, `duplicate`, `dropped` (rejected), `filtered` (blank / below_substance / not_needed / oversize); a body-only mail below substance is *held* instead when the hold switches are on |

**Layer 1 — deterministic noise gate** (`_noise_reason`, always on unless
`LIBRARY_EMAIL_FILTER_NOISE_ENABLED=false`). Runs in `_classify_attachments`,
*before* the allowed-type check, and drops only unambiguous noise:

- `signature_image` — an `image/*` part that is `Content-Disposition: inline`
  **or** whose `Content-ID` is referenced (`cid:…`) by the HTML body. This is
  the shape of a signature logo or embedded banner.
- `tiny_image` — an image whose longest edge ≤
  `LIBRARY_EMAIL_FILTER_TINY_IMAGE_MAX_EDGE_PX` (default 64), i.e. an icon or
  tracking pixel. Dimensions are authoritative for any image Pillow can decode:
  a decodable image is judged on its pixels alone, however few bytes it weighs
  (a small-but-normal-sized image is kept). The byte floor (`…MAX_BYTES`,
  default 4096) applies **only** to an image that cannot be decoded; an
  undecodable image at/above the floor is kept (bias to ingest).
- `decoration_image` — the doc-159 gate: a **non-inline, decodable** image
  (inline/CID ones were already taken by `signature_image`; an undecodable one
  cannot claim a shape and falls to the tiny-image byte floor) that at least
  **two of three** independent decoration signals (`_decoration_signals`)
  agree is decoration, not a document:
  - *filename* — the stem contains a decoration word (`logo`, `signature`,
    `banner`, `footer`, `icon`) or is exactly an Outlook auto-embed name
    (`image` + 2–3 digits, e.g. `image001` — full-stem match, so `image1` and
    `image1234` don't count);
  - *size* — payload at/under `LIBRARY_EMAIL_FILTER_DECORATION_MAX_BYTES`
    (default 65536);
  - *shape* — longest edge at/under `LIBRARY_EMAIL_FILTER_DECORATION_MAX_EDGE_PX`
    (default 384), **or** banner-shaped: aspect ratio ≥ 4:1 with a short edge
    ≤ 128 px (the header/footer strips mail clients paste above signatures).

  Each signal is weak alone — a real scan can be named `logo.png`, a receipt
  photo can compress small — so **one signal never skips**: not byte size
  alone, not a decoration-style filename alone. Unlike its hard siblings above,
  this rule is a *heuristic*, so the held-email "ingest anyway" override
  bypasses it (see "Held for review").
- `non_document_type` — a part whose **declared** `Content-Type` is
  `text/calendar`, `text/vcard`/`text/x-vcard`,
  `application/(x-)pkcs7-signature`, or `application/ms-tnef`. The declared type
  is matched because calendar/vCard bytes sniff as the allowed `text/plain`, so
  they would otherwise be filed as junk text.

These drops are **quiet**: recorded in the decision trace and counted
(`attachments_filtered`) but not surfaced as `needs_review` and not pushed —
otherwise every footer logo would flag its real sibling. Thresholds are
deliberately conservative; when in doubt the gate keeps the file.

**Layer 2 — body substance gate** (`_body_substance` + `_body_candidate`). The
body is ingested only as a fallback (no attachment produced a document) *and*
only when it carries real prose: quoted-reply chains (`> …`, `On … wrote:`,
forwarded-message banners), signature blocks (`--`), and mobile footers ("Sent
from my iPhone") are stripped, and the remainder must reach `BODY_MIN_WORDS`
(40) **or** `BODY_MIN_CHARS` (240). The cleaned body is what gets filed, so a
document is never padded with a reply chain it merely quoted.

**Layer 3 — optional LLM label pass** (`library.email_label`, **OFF by
default**, prompt version `email-label-v2`). When
`LIBRARY_EMAIL_LABEL_ENABLED=true` and `LIBRARY_ANTHROPIC_API_KEY` is set (the
same key extraction uses), one Anthropic call per email
(`LIBRARY_EMAIL_LABEL_MODEL`, default `claude-haiku-4-5`) judges the **whole
message**: the *surviving* attachments **and the body as an item of its own**
(so a body-only email is judged too), given the subject, sender, and a cleaned
body excerpt (`…BODY_SNIPPET_CHARS`). It returns two things:

- a per-item verdict, `keep` or `probably_noise`. A `probably_noise` verdict
  **never drops on its own** — but when the item is an image and at least
  **one** deterministic decoration signal (`_decoration_signals` above) agrees,
  two independent judges calling it decoration make it a quiet
  `llm_noise_corroborated` skip (stage `llm_label`, counted in
  `attachments_filtered` like the Layer 1 reasons; the corroboration check
  rides the same `LIBRARY_EMAIL_FILTER_NOISE_ENABLED` flag as the
  deterministic gate). With zero corroborating signals, a non-image item, or
  the noise gate off, the pre-existing disposition holds: the item is ingested
  and its document is flagged `needs_review` via `extra["email_selection"]`,
  which fires the `email_item_ambiguous` validation finding. The flag is
  applied **at ingest**
  (`ingest_file` runs the pure `email_findings` rules over `Document.extra` at
  document creation), so a flagged document shows `needs_review` immediately —
  even when extraction is disabled, budget-skipped, or hasn't run yet.
- a whole-email verdict, `email_verdict`: `file` (proceed with normal
  ingestion) or `hold` (the entire email is judged not library material —
  it is **held for review** before anything is ingested; see "Held for
  review" below).

The pass is **fail-open**, schema-enforced: a disabled feature, an exhausted
daily budget (`LIBRARY_EMAIL_LABEL_DAILY_BUDGET_USD`, default \$2), an API
error, or a malformed/incomplete/index-mismatched response all keep every item
**and force `email_verdict="file"`** — degrading to exactly the pre-verdict
ingest behaviour; a label failure can never hold an email. A household over
its monthly AI cap gets no call and the same fail-open result (skip reason
`household_budget`). The budget gate sums today's `email_label` rows of the
AI spend ledger across every household; every billed call is a ledger row,
whether its email was filed, held or neither, so a stream of held newsletters
counts like any other. For the audit trail, an email that *filed* also records
an `email_label_completed` event on the first document it **produced — new or
duplicate**, and a *held* email keeps its usage in
`held_emails.trace["label_usage"]`.

#### Held for review

An email the pipeline judges *not library-worthy* is **held** — a durable
`held_emails` row (migration 0026) plus a move to the Held IMAP folder
(`LIBRARY_EMAIL_HELD_FOLDER`, default `Library/Held`, created on first use) —
rather than silently processed or silently left in the inbox. Nothing from a
held email is ingested until a human decides. Four triggers hold, each named
by the row's `verdict`, and a fifth is not a judgement at all:

| Trigger (`verdict`) | Fires when | Switch (besides the master) |
| --- | --- | --- |
| `llm_hold` | The label pass returned `email_verdict="hold"` — the whole email is judged not library material (newsletter, marketing, automated notification) | `LIBRARY_EMAIL_LABEL_ENABLED` (the pass itself must be on) |
| `below_substance` | A body-only email (no ingestable attachment) fell below the body-substance gate | `LIBRARY_EMAIL_HOLD_BELOW_SUBSTANCE` |
| `nothing_ingested` | The email had user-facing drops and produced nothing at all — no new document *and* no duplicate (all-duplicate mail still files to Processed) | — (master switch only) |
| `sender_unknown` | The sender is not on the household's allowlist (see "Allowlist" above) | `LIBRARY_EMAIL_HOLD_UNKNOWN_SENDERS` |
| `quota_exceeded` | The message's documents (its attachments, or its body when it has none) would take the household past its storage quota ([admin.md §1.1.7](admin.md)). Checked before the label pass, so the message costs no model call | none: held even with the master switch off |

The first four also require the master switch `LIBRARY_EMAIL_HOLD_ENABLED` (default
`true` — holding is strictly safer than a silent drop); setting it `false` is
the rollback lever and restores the pre-hold behaviour exactly. `quota_exceeded`
does not: a message the household has no room for would otherwise go to
Processed with nothing filed. If the household's storage cannot be read, the
message is read as usual and each file is weighed again as it is filed.

- **Row before move; Message-ID is the authoritative pointer.** The
  `held_emails` row is committed *first* (raising on failure, so the message
  stays in the inbox for the next idempotent poll), then the message is moved
  to the Held folder. A failed move retries against the existing row (one open
  row per Message-ID in a household, enforced by a partial unique index). The
  "already held?" check looks only in the household the message is filed
  into: the same message held by another household is not a reason to skip
  it. IMAP UIDs are
  folder-scoped and change on move, so the stored `imap_uid` is only a hint —
  resolution re-fetches by `Message-ID` header search. With routing on, the
  Held folder can hold one copy of a message per household it was delivered
  to, so *ingest anyway* takes only the copy delivered to one of the row's
  household's addresses, never another household's copy.
- ***Held* is not `needs_review`.** They answer different doubts:
  `needs_review` marks a **filed document** whose *metadata* is in doubt; a
  held email has **no document at all** — its *library-worthiness* is in
  doubt. A hold never touches `Document.review_status` and never appears in
  the review queue; it lives in its own queue (`/held-emails`).
- **Resolutions.** *Ingest anyway* (`POST /api/held-emails/{id}/ingest` →
  the `library.jobs.ingest_held_email` task) re-fetches the message from the
  Held folder by Message-ID and ingests it with **override semantics**: the
  *hard* deterministic gates still apply (signature/CID images, tiny images,
  non-document parts, oversize, unsupported types), but the decoration
  heuristics are bypassed — `_classify_attachments` runs with
  `override=True`, so the `decoration_image` rule yields to the human's
  intent; the LLM label pass is **not** consulted (the human already overruled
  it — and with no label call, `llm_noise_corroborated` cannot fire either);
  and the body-substance gate is bypassed
  when the attachments produce nothing — so overriding a `below_substance`
  hold files its body. The row is resolved (`ingested` + the created
  `document_ids`) before the message moves Held → Processed. *Dismiss*
  (`POST /api/held-emails/{id}/dismiss`) is **DB-only**: an instant status
  flip — the record is kept as an audit trail and the bytes stay in the Held
  folder forever, so a wrong dismiss never loses a real document. Both are
  exposed in the web app's `/held-emails` view and documented in
  [api.md](api.md) §1.21. Each household sees only its own held mail: every
  member, viewers included, can read the queue, a member or higher can ingest
  or dismiss, and another household's held email answers `404`. The ingest job
  carries the row's household.
- **Push.** A fresh hold fires a best-effort `email_held` Pushover event to
  the resolved owner — **opt-in** like every notification event (see
  [jobs-and-notifications.md](jobs-and-notifications.md) §1.5.2), deep-linked
  to `/held-emails`, at-most-once per hold, and never able to fail the poll.

Two behaviour changes versus the pre-hold pipeline, both reverted by the
master switch: **unknown senders are held** instead of left in the inbox
(when the trigger is on), and a drops-only
email that is held does **not** fire the attachments-dropped push — the held
queue and the `email_held` push are its surface (the dropped push fires only
after a successful Processed move, which a held message never makes).

#### Debugging & triage: the decision trace

Every processed **and every held** message emits one `email-selection` decision
trace log line — the primary surface for "what happened to this email and why".
When a document was produced, the same trace is persisted as an
`email_selection` event on each new document (with LLM billing as
`email_label_completed`); a held email keeps it in its `held_emails` row. A
processed email whose trace contains **any skipped item** (quiet noise skips
included) additionally writes one durable `email_selection_traces` row — the
audit for the zero-document case, surfaced as the last 20 on Settings → Email
triage (`GET /api/settings/email-triage/recent-skips`).
The line format, grep/Loki queries, the no-trace cases, and the full
action-per-reason table live in the
[email-triage runbook](runbooks/email-triage.md).

### Sweeping junk that already got in — `library sweep-junk`

The gates above stop decoration images at the door; `library sweep-junk` is
the maintenance broom for junk that is **already filed** (the pre-gate backlog
— doc 159 and friends — or anything that slips a heuristic). It lives beside
the other CLI maintenance commands (`backfill`, `backfill-summaries`,
`eval-extractions`, …).

Candidates are non-deleted `image/*` documents whose OCR text is under **100**
characters **or** whose original upload was under **20 000 bytes** (constants
`JUNK_OCR_CHARS_MAX` / `JUNK_IMAGE_BYTES_MAX` in `cli.py`, not settings). A
real photographed/scanned page fails both tests: dense OCR output and a file
comfortably over 20 kB. Size is read from the first `received` ingestion
event's `detail["size"]`; some
paperless-imported documents lack it, in which case only the OCR branch can
match them.

```sh
library sweep-junk                       # DRY RUN: list candidates (id, filename, mime, size, OCR chars, source)
library sweep-junk --apply --ids 12,34   # soft-delete exactly these ids
```

The default is a **dry run** that only lists (and prints the ready-to-paste
`--apply --ids …` line). `--apply` requires an explicit `--ids` list, refuses
any id that is not a current candidate, and is **all-or-nothing**: one
unknown/non-candidate id aborts the whole batch before anything is touched
(already-deleted ids are merely skipped). It never hard-deletes — it mirrors
`DELETE /api/documents/{id}` (sets `deleted_at` and records a `deleted`
event), so a swept document is restorable until the retention purge.

### Unlocking encrypted PDFs that failed before — `library sweep-encrypted`

Ingest-time [PDF unlock](#pdf-unlock-librarypdf_unlock) only helps documents
uploaded *after* the feature shipped. `library sweep-encrypted` is the backfill
for encrypted PDFs already filed: an encrypted PDF cannot be OCR'd (pypdfium2
cannot read it without the password), so it always landed in `failed`. The
command re-examines each with its own household's PDF passwords (and, for
household 1, `LIBRARY_PDF_UNLOCK_PASSWORDS`).

Candidates are non-deleted `application/pdf` documents in `failed` whose stored
original is encrypted; each is classified `unlockable` (one of its household's
passwords opens it) or `locked` (none do). Passwords are never printed.

```sh
library sweep-encrypted                     # DRY RUN: list encrypted candidates + totals
library sweep-encrypted --apply --ids 12,34 # unlock exactly these ids in place
```

The default is a **dry run** (nothing written; prints the ready-to-paste
`--apply --ids …` line for the unlockable set). `--apply` requires an explicit
`--ids` list and refuses any id that is not a current *unlockable* candidate
(whole batch, before any write). For each accepted id it unlocks **in place**:
stores the decrypted PDF as the new content-addressed original, points the row
at the new `sha256`, resets it to `received` (clearing the stale OCR fields),
records a `pdf_unlocked_backfill` event `{old_sha256, new_sha256}`, removes the
old encrypted original, and re-queues `process_document`. The **worker must be
running** for the re-queued documents to actually reprocess. A document whose
decrypted content already exists elsewhere (a `sha256` collision) is skipped and
reported rather than merged.

### Provider setup

| Provider | Host | Notes |
| --- | --- | --- |
| Gmail | `imap.gmail.com` | Requires 2-Step Verification + an **app password** (myaccount.google.com → Security → App passwords); the account password will not work. IMAP must be enabled in Gmail settings. Folder names are labels — `Library/Processed` shows up as a nested label. |
| Fastmail | `imap.fastmail.com` | App password required (Settings → Privacy & Security → Integrations). |
| Outlook.com | `outlook.office365.com` | App password with 2FA; plain passwords are being phased out for IMAP. |
| Self-hosted (Dovecot etc.) | your host | Any account works; consider a dedicated `library@` address so the folder layout stays clean. |

Use a dedicated mailbox: the households' plus-addresses
(`local+<token>@domain`) all land in it, and the poller moves every message
it reads. Example:

```sh
LIBRARY_EMAIL_HOST=imap.gmail.com
LIBRARY_EMAIL_USERNAME=library-intake@example.com
LIBRARY_EMAIL_PASSWORD=abcd efgh ijkl mnop   # Gmail app password
LIBRARY_EMAIL_ADDRESS=library-intake@example.com   # households get library-intake+<token>@…
LIBRARY_EMAIL_POLL_MINUTES=10
```

The provider must deliver plus-addressed mail (`local+tag@domain`) to the
mailbox, and should record the address it delivered to in `Delivered-To`
or `X-Original-To`. Without those headers the poll falls back to `To:` and
`Cc:`, which the sender wrote.

## Notes (in-app authoring, `library.notes_service`)

A **note** is a born-digital `text/markdown` document composed inside Library
rather than uploaded — an additional ingestion channel (`source=note`) alongside
the existing sources (`upload`, `inbox`, `email`, `api`, `mcp`, `import`).
Notes flow through the normal pipeline (one
`DocumentPage`, no OCR/vision call — the markdown body is its own text layer via
the born-digital passthrough; metadata is still auto-extracted), but they differ
from an upload in two ways: they are **edited in place** with a version history,
and they **bypass content dedup**.

The wire contract (POST / PATCH / versions / restore) is in
[api.md §1.17](api.md); this section covers the storage and processing
mechanics.

### Dedup bypass via a salted sha

Notes are authored through `notes_service.create_note` (behind the `/api/notes`
router and the MCP `create_note` tool), **not** `ingest_file`, so the
content-dedup check never runs for them. A note's `sha256` is a **salted digest**
— `sha256(body + uuid4())` — computed once at creation and fixed for the note's
life. The body is written **directly** to its original path (bypassing
`storage.store`, which would re-hash the content and file it under a different
name). Two consequences:

- Two notes with identical bodies, or a note edited back to an earlier body,
  coexist as distinct documents instead of colliding on the unique `sha256`.
- Because the sha is fixed, an **in-place edit overwrites the same file** rather
  than creating a new content-addressed original.

The file sits under the note's household's root
(`original_path(sha256, household_id=…)`). Notes count toward the household's
storage quota: a new note is weighed with its body, and an edit only when the
body grows; over the quota the request is refused with `StorageFullError`
(`403`, `household_storage_full`) before anything is written. Creating a note
counts toward the uploads' rate limit (see "Upload request").

### In-place edit, version history, re-processing

Because a note's body is born-digital, the **displayable layer is materialized
synchronously** on create/edit/restore — the on-disk file, `ocr_text`, and the
single `DocumentPage` (`page_count=1`) are written inside the request. The reader
is therefore correct the instant the call returns, independent of when (or
whether) the worker picks up the deferred job. The pipeline still runs
asynchronously for the *derived* layers only: metadata extraction and embeddings.

- **Create** (`POST /api/notes`, or MCP `create_note`): inserts the document
  (`status=received`, `extra.user_edited_fields=["title"]` so the title is locked
  against re-extraction), materializes the body (file + `ocr_text` + page +
  the `pages_markdown` search mirror),
  records a `received` event, and defers `process_document` — the same pipeline a
  new upload runs (re-OCR/markdown are idempotent no-ops over the materialized
  layer; it adds metadata + embeddings and advances to `indexed`).
- **Edit** (`PATCH /api/notes/{id}`): snapshots the note's *previous*
  `(title, body)` into a new `note_versions` row, overwrites the title and/or
  body in place (file + `ocr_text` + page rewritten synchronously), records a
  `note_edited` event, and — when the body changed — re-defers `extract_document`
  and `embed_document`. The current body for snapshotting is the document's
  `ocr_text` (the authoritative born-digital layer). A PATCH that supplies **no
  fields at all** is a no-op: no snapshot, no event. (An explicit empty-string
  body is a real edit — it snapshots and rewrites.)
- **Version history** (`GET /api/notes/{id}/versions`): every prior snapshot,
  newest first.
- **Restore** (`POST /api/notes/{id}/versions/{n}/restore`): snapshots the
  current state first (so a restore is undoable), then re-applies the chosen
  version's title + body, records a `note_restored` event, and re-processes.

`note_versions` (migration 0013) is append-only and mirrors `ingestion_events`:
`(id, document_id FK CASCADE, version_no, title, body, created_at)`, `version_no`
monotonic per document from 1. Migration 0013 also adds `'note'` to the
`document_source` CHECK constraint.

## HTTP API

### `POST /api/documents`

Multipart upload, field name `file`.

| Status | Meaning | Body |
| --- | --- | --- |
| 201 | New document ingested | `{id, sha256, status, duplicate: false}` |
| 200 | Duplicate of an existing document in the household | `{id, sha256, status, duplicate: true}` — **200, not 201**, because no resource was created; the body points at the existing one |
| 403 | A viewer; or the household's storage quota is full | error detail; the quota refusal adds `code: "household_storage_full"` |
| 409 | Same content as a soft-deleted document in the household | error detail |
| 413 | Larger than `LIBRARY_MAX_UPLOAD_BYTES` (default 104857600) | error detail |
| 415 | MIME type not in the allowed set | error detail |
| 429 | Over the uploads-and-notes rate limit | error detail, `Retry-After` |

### `GET /api/jobs?limit=N`

Reads the `procrastinate_jobs` table directly and lists the request's
household's jobs; system jobs, which name no household, are listed for the
operator alone ([jobs-and-notifications.md §1.2.4](jobs-and-notifications.md)).
By default it **collapses to
one row per document** (not a flat "most recent jobs" list) and hides
document-less system jobs unless they are failed or running; `include_system=1`
shows them, `document_id=N` switches to that document's uncollapsed history,
and `task_name=…` filters by task. Rows are
`[{id, status, task_name, attempts, scheduled_at, started_at, finished_at,
active, document_id, document_title, document_status, error, cost_usd,
tokens}]`, with `document_id` pulled from the job's JSON args when present.
`limit` defaults to 50 (max 500). The task names available for the filter come
from `GET /api/jobs/task-names`.

## Ingestion events

Append-only audit trail in `ingestion_events`:

| event | written by | detail |
| --- | --- | --- |
| `received` | ingest | `{filename, size, mime_type, source, pdf_unlocked}`; email adds `{email_from, email_subject, email_message_id}`; a note records `{source: "note", size}` |
| `duplicate_upload` | ingest | `{filename, source}`; email adds the same `email_*` keys |
| `email_selection` | email poller | Per-item decision trace, persisted on each new document the email produced: `{email_from, email_subject, email_message_id, email_to?, items}` where each item is `{kind, filename, mime, size, stage, verdict, reason}` (see "Email item selection"). A *held* email produced no document, so its trace is snapshotted on the `held_emails` row instead — no ingestion event |
| `email_label_completed` | email poller | `{cost_usd, model, input_tokens, output_tokens, prompt_version, items}` — one per billed LLM label pass whose email filed, written on the first produced document (new or duplicate); the label budget gate reads the AI spend ledger, not these events |
| `note_edited` | notes router | `{fields}` — the note fields changed by a `PATCH /api/notes/{id}` |
| `note_restored` | notes router | `{restored_version_no, restored_at}` |
| `status_changed` | pipeline | `{from, to}` |
| `ocr_completed` | OCR stage | `{engine, confidence, pages, characters}`; plus `gate: {tesseract_confidence, rapidocr_confidence}` when the confidence gate retried |
| `ocr_failed` | OCR stage | `{error}` |
| `extraction_completed` | extraction stage | `{model, prompt_version, confidence, input_tokens, output_tokens, cost_usd, escalated, input_mode, fields_set}`, plus `skipped_fields` when a write was withheld (see "Allocated amounts are withheld"), and `escalation_refused` when the household's monthly AI cap refused the escalation |
| `extraction_escalation_skipped` | extraction stage | `{reason: "household_budget", spent_usd, cap_usd}`: the first call's result was applied for review instead ([llm-backends.md §9.3](llm-backends.md)) |
| `extraction_skipped` | extraction stage | `{reason, ...}` — `disabled`, `missing_api_key`, `already_extracted`, `budget`, `household_budget`, `input_unusable`, `file_too_large` |
| `extraction_failed` | extraction stage | `{error, prompt_version}` |
| `markdown_completed` | markdown stage | `{model, prompt_version, pages, input_tokens, output_tokens, cost_usd}`; born-digital text instead records `{engine: "passthrough", model: null, pages: 1, cost_usd: 0.0}` |
| `markdown_skipped` | markdown stage | `{reason, ...}` — `disabled`, `missing_api_key`, `already_generated`, `budget`, `household_budget`, `input_unusable`, `no_text` |
| `markdown_failed` | markdown stage | `{error, prompt_version}` |
| `extraction_repair_completed` | markdown stage (repair pass) | `{model, prompt_version, input: "markdown", confidence, input_tokens, output_tokens, cost_usd, fields_filled, gaps}` — counts toward the **extraction** daily budget (see "Fill-only extraction repair") |
| `extraction_repair_skipped` | markdown stage (repair pass) | `{reason, ...}` — `disabled`, `missing_api_key`, `no_markdown`, `no_extraction`, `already_repaired`, `no_gaps`, `budget`, `household_budget`, `error` |
| `matter_changed` | documents service | `{matters}` — the new full matter-slug list after a manual `PATCH /api/documents/{id}` edit of `matters` (also locks the field in `user_edited_fields`) |
| `matter_classification_completed` | matter classifier | the best-effort classification pass that runs after extract |
| `matter_classification_skipped` | matter classifier | `{reason: "household_budget", spent_usd, cap_usd}`: the household's monthly AI cap refused the call |
| `ocr_empty` | OCR stage | the stage produced no text |
| `embedded` / `embedding_skipped` / `embedding_failed` | embed stage | the embed stage's three outcomes |
| `thumbnail_generated` / `thumbnail_skipped` | thumbnail task | best-effort, never retried |
| `pdf_unlocked_backfill` | `library sweep-encrypted` | an already-failed encrypted PDF unlocked in place |
| `job_defer_failed` | pipeline | a best-effort `_defer_best_effort` enqueue that raised — recorded rather than swallowed, so a lost follow-up job is visible on the document |
| `failed` | pipeline | `{error, status}` |

## Characterisation tests over the real corpus

The pipeline's synthetic fixtures (`tests/ocr_fixtures.py`) generate every PDF
and image on the fly, which keeps the suite hermetic but means the routing
thresholds were only ever tested against documents *we* produced. Real scanner
exports and real government PDFs behave differently, and that is where the
thresholds actually get decided.

**The corpus is fetched, never committed** — and so are the recorded baselines.
The documents are real financial and personal records and this repository is
public, so both live in the private `johnmathews/library-golden-corpus`. CI checks
them out into `samples/`, which is gitignored and where a developer already keeps
them, so no test needs to know the difference. Point
`LIBRARY_GOLDEN_CORPUS_DIR` elsewhere when working in a git worktree, where
`samples/` does not exist.

**Ordering constraint, because the two repos are not versioned together.** The
corpus is checked out at its **default-branch HEAD**, not at a ref pinned by this
repository, so a change here and a baseline update there are independent pushes.
Land the baseline update in the corpus repo *first*, then push the library change
— otherwise CI fetches a corpus without the new baselines and the golden tests
fail with "no recorded snapshot", which reads like a missing recording rather than
a race. That happened once, with 90 seconds between the two pushes.

The baselines belong there for the same reason the documents do, which is easy to
get wrong: the extraction snapshots carry **every document's full OCR text**
(~153,000 characters across the corpus), the cassettes carry the model's titles,
summaries, senders and amounts — some of it medical — and even the snapshot
*keys* are the real filenames, which name the owner's insurer, bank and tax
advisor. Text is not safer than bytes; it is worse, because it is readable and
indexable. So the rule is deliberately blunt, leaving no per-field judgement call
to get wrong later: **anything derived from the corpus lives with the corpus.**
This repository holds the test code and nothing else.

Honest cost: **pull requests from forks cannot run these tests** — no secret, no
corpus. The mitigation matters more than it looks: when `LIBRARY_GOLDEN_CORPUS=1`
is set (CI sets it only when the fetch succeeded), a missing corpus is a **hard
error, not a skip**. A characterisation suite that silently skips is worse than
none, because it reports green while measuring nothing.

### Two tiers, split by what is deterministic

**Tier 1 — extraction (`golden_extraction`, every PR, no API key).** Replays
`extractor._attempt` from recorded cassettes, so `build_user_content`,
`_thin_scan_prefers_vision` and both escalation switches all run for real while
the LLM is deterministic. Pins `(input_mode, escalated, kind_slug, review_status,
sorted(rules))` — categorical facts that are ours. Amounts, dates, senders and
summaries are **not** pinned: those are the model's judgement, they move with any
prompt change, and asserting them would make the suite flaky and therefore
deleted.

The cassette key is `(model, sha256(content))`, where `content` is the user
message (the OCR text or the page images). A change to that content **misses**
the cassette and raises rather than replaying an answer to a question no longer
being asked. The key does not include the system prompt or the output schema, so
a change to the prompt text does not miss: re-record after one, or the replay
keeps answering the old prompt. Both stand-ins for `_attempt` live in
`tests/golden_cassette.py` (`replay`, and `recording` for the script), and
`tests/test_golden_cassette.py` calls them with every argument `_attempt`
declares, with no corpus needed. Re-record with
`scripts/record_golden_extractions.py` — the one step that
needs an API key and real spend (~$0.12 for the whole corpus at the current
models). It refuses to run when tesseract lacks the configured language packs,
because without them OCR silently falls back to each PDF's embedded text layer
and leaves `ocr_confidence` unset, which stops the vision trigger and the
`ocr_confidence_gate` rule from ever firing — a baseline that looks fine and
characterises a pipeline nobody runs.

This tier **does need the corpus**, despite needing no API key: `extract` runs
`build_user_content` for real, which is what makes `input_mode` a characterised
decision rather than a replayed constant, and a thin scan therefore reads its
original file. As recorded, 14 of the 16 documents extract from text and 2 take
the vision path.

**Tier 2 — routing (`tests/test_golden_corpus_routing.py`, every PR, no
binaries).** Snapshots what `_route_pdf` *decides* from `analyze_pdf`: page
count, image-backed pages, `scan_like`, and therefore which branch. `analyze_pdf`
is pure pypdfium2 parsing, so it answers identically on a laptop and in CI.

It deliberately stops at the decision rather than running the engines. An
engine-level snapshot depends on `tesseract-ocr-nld`, which CI installs and a dev
machine typically lacks — recorded locally it would encode a missing language
pack as expected behaviour and go red in CI for the wrong reason. Regenerate with
`scripts/record_golden_routing.py`, which prints the diff and refuses to write
without `--accept`, because a snapshot regenerated without reading the diff
records the regression instead of catching it.

### What the corpus revealed

Recording Tier 2 corrected an assumption worth writing down: **6 of the 16 files
route to the text layer and 10 to OCR**, and the Belastingdienst PDFs — genuine
born-digital government exports with ~2,470 characters per page — are among the
*OCR* ten, because their pages are image-backed and `scan_like` is therefore
true. A plausible reading of the routing rule ("plenty of text means born-digital,
trust the layer") is wrong for exactly these documents, and 10 of the 16 are
scan-like *with* a usable text layer — the redo-OCR path. That combination is
what `tests/test_golden_corpus_routing.py::test_scan_like_is_not_merely_a_text_length_proxy`
now pins.

## Configuration

Ingestion-related settings (the full environment reference, covering
every `LIBRARY_*` variable, is [`.env.example`](../.env.example)):

| Env var | Default | Used for |
| --- | --- | --- |
| `LIBRARY_DATA_DIR` | `/data` | Root of every household's files, `households/<h>/originals/` and `households/<h>/derived/` |
| `LIBRARY_MAX_UPLOAD_BYTES` | `104857600` (100 MB) | Upload size cap |
| `LIBRARY_INGEST_PER_USER_PER_HOUR` | `300` | Uploads and new notes one person may make an hour; over it, `429` |
| `LIBRARY_INGEST_PER_HOUSEHOLD_PER_HOUR` | `600` | Uploads and new notes one household may take an hour; over it, `429` |
| `LIBRARY_HOUSEHOLD_STORAGE_QUOTA_BYTES` | `5000000000` (5 GB) | Bytes of originals a household may hold, the trash included, unless the household has its own limit; `0` is no limit. Household 1 has no limit ([admin.md §1.1.7](admin.md)) |
| `LIBRARY_HOUSEHOLD_DOCUMENT_QUOTA` | `10000` | Documents a household may hold, the trash and notes included, on the same terms |
| `LIBRARY_PDF_UNLOCK_PASSWORDS` | *(empty)* | Comma-separated passwords tried, after household 1's own, on household 1's encrypted PDFs, for one more release; move them with `library household import-pdf-passwords --household 1` |
| `LIBRARY_SECRET_KEY` | *(unset)* | The Fernet key that encrypts each household's PDF passwords; make one with `library secret-key`. Unset: no household can store a password ([deployment.md §1.7.6](deployment.md)) |
| `LIBRARY_DATABASE_URL` | (see `config.py`) | Database + job queue (translated for psycopg) |
| `LIBRARY_OCR_LANGUAGES` | `nld+eng` | Tesseract language pack(s) (`-l` value) |
| `LIBRARY_OCR_CONFIDENCE_THRESHOLD` | `65.0` | Below this mean word confidence, retry via the photo path |
| `LIBRARY_TEXT_LAYER_MIN_CHARS_PER_PAGE` | `50` | Avg chars/page for a PDF's text layer to be usable (born-digital route when not scan-like; failure fallback otherwise) |
| `LIBRARY_ANTHROPIC_API_KEY` | unset | Anthropic API key; extraction is skipped when absent |
| `LIBRARY_EXTRACTION_ENABLED` | `true` | Master switch for the extraction stage |
| `LIBRARY_EXTRACTION_MODEL` | `claude-haiku-4-5` | Primary extraction model |
| `LIBRARY_EXTRACTION_ESCALATION_MODEL` | `claude-sonnet-4-6` | Retry model on low confidence / parse failure |
| `LIBRARY_EXTRACTION_VISION_MIN_CHARS_PER_PAGE` | `800` | Thin-scan density trigger: when OCR ran (`ocr_confidence` set) and the OCR text averages fewer chars/page than this, the primary extraction call sends the original file (vision) instead of the text; `0` disables |
| `LIBRARY_EXTRACTION_DAILY_BUDGET_USD` | `5.0` | The instance's daily extraction spend cap, across every household (extraction and repair together, from the AI spend ledger); over budget → skip with `reason: "budget"` |
| `LIBRARY_HOUSEHOLD_MONTHLY_AI_CAP_USD` | `5.0` | Each household's AI spend cap per calendar month (Amsterdam time, migration 0092), unless the household has its own; over it → skip with `reason: "household_budget"` ([llm-backends.md §9.3](llm-backends.md)) |
| `LIBRARY_EXTRACTION_VALIDATION_OCR_FLOOR` | `50.0` | OCR-confidence threshold for the `ocr_confidence_gate` validation rule |
| `LIBRARY_EXTRACTION_JUDGE_MODEL` | `claude-sonnet-4-6` | Model used by `library eval-extractions` to judge extraction quality |
| `LIBRARY_EXTRACTION_JUDGE_INLINE` | `false` | Reserved; per-extraction judging hook (batch-only this phase) |
| `LIBRARY_MARKDOWN_ENABLED` | `true` | Master switch for the markdown stage |
| `LIBRARY_MARKDOWN_MODEL` | `claude-haiku-4-5` | Vision model for markdown generation |
| `LIBRARY_MARKDOWN_DAILY_BUDGET_USD` | `5.0` | Daily spend cap for markdown (independent of the extraction budget; over budget → skip with `reason: "budget"`) |
| `LIBRARY_MARKDOWN_MAX_PAGES` | `20` | Max pages rendered/sent per document |
| `LIBRARY_MARKDOWN_PAGE_BATCH` | `10` | Pages per vision call (batched with page-number offset) |
| `LIBRARY_MARKDOWN_IMAGE_LONG_SIDE_PX` | `1600` | Long-side cap for rendered page images sent to the model |
| `LIBRARY_MATTER_CLASSIFIER_MODEL` | `claude-sonnet-4-6` | Model for the standalone matter-classification pass (see "Matter classification"); sonnet for classification nuance |
| `LIBRARY_MATTER_CLASSIFICATION_DAILY_BUDGET_USD` | `3.0` | Daily spend cap for the matter classifier (its `matter_classifier` rows in the AI spend ledger, across every household); over budget → skip, matters unchanged. Headroom for iterative `--reclassify` tuning sweeps. The pass also self-skips when no matters are defined or no `LIBRARY_ANTHROPIC_API_KEY` is set |
| `LIBRARY_WORKER_CONCURRENCY` | `1` | Documents the worker processes at once; raise only with RAM headroom |
| `LIBRARY_STALLED_JOB_SWEEP_MINUTES` | `5` | Cadence of the crash-recovery sweep; `0` disables it |
| `LIBRARY_STALLED_JOB_HEARTBEAT_SECONDS` | `60.0` | Worker-heartbeat age before an in-flight job is deemed stalled and re-enqueued |
| `LIBRARY_STALLED_WORKER_PRUNE_SECONDS` | `86400.0` | How long a dead worker's row survives before startup-prune; kept high so the sweep can still see stranded jobs after a redeploy |
| `LIBRARY_BUDGET_BACKFILL_ENABLED` | `false` | Daily 03:17 UTC re-enqueue of budget-skipped documents (spends; off by default) |
| `LIBRARY_INBOX_DIR` | unset | Inbox folder to watch; unset disables the watcher |
| `LIBRARY_PROCESSED_DIR` | `<parent-of-inbox-dir>/processed-documents` | Archive dir for successful files (`YYYY/MM` subtree); created at worker startup. Default only applies when `LIBRARY_INBOX_DIR` is set |
| `LIBRARY_FAILED_DIR` | `<parent-of-inbox-dir>/failed` | Archive dir for rejected files; created at worker startup. Default only applies when `LIBRARY_INBOX_DIR` is set |
| `LIBRARY_INBOX_FORCE_POLLING` | `false` | Poll instead of inotify — required for NFS/SMB-mounted inbox dirs |
| `LIBRARY_INBOX_POLL_INTERVAL_S` | `2.0` | Poll cadence when force-polling |
| `LIBRARY_INBOX_STABILITY_S` | `3.0` | A file's size+mtime must be unchanged this long before ingest |
| `LIBRARY_INBOX_ON_SUCCESS` | `archive` | `archive` → move to `{LIBRARY_PROCESSED_DIR}/YYYY/MM/`; `delete` → unlink |
| `LIBRARY_INBOX_HOUSEHOLD_ID` | `1` | Household every inbox file is filed in; the watcher refuses to start when no household has this id, and parks a file in the failed dir while the household is being erased |
| `LIBRARY_IMPORT_DEFAULT_OWNER` | unset | Username that owns inbox-folder and paperless-import documents (they have no inherent uploader); enables the owner-as-recipient fallback for them. Must be a member of the household filed into. Unset = unowned |
| `LIBRARY_EMAIL_HOST` | unset | IMAP host; unset disables the email poller |
| `LIBRARY_EMAIL_PORT` | `993` | IMAP TLS port |
| `LIBRARY_EMAIL_IMAP_TIMEOUT_SECONDS` | `60.0` | IMAP socket timeout; bounds connect and every subsequent command so a wedged server aborts the poll instead of hanging it |
| `LIBRARY_EMAIL_USERNAME` | unset | Mailbox login |
| `LIBRARY_EMAIL_PASSWORD` | unset | Mailbox password (use an app password — see provider table) |
| `LIBRARY_EMAIL_FOLDER` | `INBOX` | Folder polled for new mail |
| `LIBRARY_EMAIL_PROCESSED_FOLDER` | `Library/Processed` | Where handled messages are moved (created if missing) |
| `LIBRARY_EMAIL_POLL_MINUTES` | `10` | Poll cadence (cron step; clamped to 1–59) |
| `LIBRARY_EMAIL_ADDRESS` | unset | The mailbox's plain address, `local@domain` (no `+tag`). Set: each household gets `local+<token>@domain` and mail is routed by token. Unset (deprecated): every message is filed in `LIBRARY_EMAIL_HOUSEHOLD_ID` |
| `LIBRARY_EMAIL_REJECTED_FOLDER` | `Library/Rejected` | Where mail with no usable household token goes, before any model call; created if missing |
| `LIBRARY_EMAIL_HOUSEHOLD_ID` | `1` | The operator's household. With `LIBRARY_EMAIL_ADDRESS` set: the household the env allowlist and default owner apply to, and the poll waits until it has its address. Unset address: the household every message is filed in; the poll skips, leaving the mailbox untouched, when no household has this id or it is being erased |
| `LIBRARY_EMAIL_ALLOWED_SENDERS` | empty | Deprecated. With `LIBRARY_EMAIL_ADDRESS` set: extra allowed senders for the operator's household alone (move them with `library household import-email-senders`). Unset address: the instance's comma-separated allowlist, empty accepts anyone |
| `LIBRARY_EMAIL_DEFAULT_OWNER` | unset | Username owning email documents in the operator's household whose sender matches no member's forwarding addresses; must be a member of it. Unset leaves them unowned |
| `LIBRARY_EMAIL_FILTER_NOISE_ENABLED` | `true` | Deterministic noise gate for email attachments (signature logos, tiny images, decoration images, calendar/vCard/PKCS7/TNEF parts) — also gates the `llm_noise_corroborated` skip; `false` ingests every attachment as before |
| `LIBRARY_EMAIL_FILTER_TINY_IMAGE_MAX_BYTES` | `4096` | Byte-size fallback for the tiny-image filter, used only when an image cannot be decoded |
| `LIBRARY_EMAIL_FILTER_TINY_IMAGE_MAX_EDGE_PX` | `64` | Images whose longest edge is ≤ this are filtered as icons/tracking pixels |
| `LIBRARY_EMAIL_FILTER_DECORATION_MAX_BYTES` | `65536` | Decoration **size** signal: image payload at/under this fires it (a skip needs ≥ 2 of the filename/size/shape signals) |
| `LIBRARY_EMAIL_FILTER_DECORATION_MAX_EDGE_PX` | `384` | Decoration **shape** signal: longest edge at/under this (a ≥ 4:1 banner with a ≤ 128 px short edge also fires it) |
| `LIBRARY_EMAIL_LABEL_ENABLED` | `false` | Optional per-email LLM label pass; flags probable noise `needs_review` (drops only when ≥ 1 decoration signal corroborates — the `llm_noise_corroborated` skip). Spends money and needs `LIBRARY_ANTHROPIC_API_KEY` |
| `LIBRARY_EMAIL_LABEL_MODEL` | `claude-haiku-4-5` | Model used by the label pass |
| `LIBRARY_EMAIL_LABEL_DAILY_BUDGET_USD` | `2.0` | Daily spend cap for the label pass (its `email_label` rows in the AI spend ledger, across every household); over budget → skip, all attachments kept |
| `LIBRARY_EMAIL_LABEL_BODY_SNIPPET_CHARS` | `1000` | Length of the cleaned body excerpt sent to the labeller |
| `LIBRARY_EMAIL_HOLD_ENABLED` | `true` | Master switch for hold-for-review (see "Held for review"); `false` is the rollback lever — every trigger reverts to the pre-hold behaviour exactly |
| `LIBRARY_EMAIL_HELD_FOLDER` | `Library/Held` | Where held messages are moved (created if missing); dismissed mail stays here forever, so the bytes remain recoverable |
| `LIBRARY_EMAIL_HOLD_BELOW_SUBSTANCE` | `true` | Hold a body-only email that fails the substance gate instead of quietly filing it to Processed |
| `LIBRARY_EMAIL_HOLD_UNKNOWN_SENDERS` | `true` | Hold allowlist-rejected mail instead of leaving it in the inbox |
