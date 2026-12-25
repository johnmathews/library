# Architecture

**Status:** active. **Last updated:** 2026-12-25 (wording: the demo's "nightly reset" is now the "daily reset"). Before that, 2026-12-23 (`consume.py` is now `inbox.py`, the source value `consume` is now `inbox`, migration 0098). Before that, 2026-12-12 (the `kinds` bullet gains the hint, migration 0097). Before that, 2026-12-11 (the `kinds` bullet gains `tax`, migration 0096). Before that, 2026-12-07 (§1.5.1's list of system-session commands gains `repair-receipt-references`, #296). Earlier the same day (the `structured_query.py` module row and §1.5.2's MCP paragraph: the documents-over-time series). Before that, 2026-12-05 (§1.5.1, "Demo accounts": the demo refusal in `enforce_route_policy`, `DEMO_DENIED` and `DEMO_ALLOWED`, and the MCP server's own refusal; §1.5: signup's terms and privacy pages are optional, all or none; earlier the same day, §1.6: the `src/library/demo/` row). Before that, 2026-12-04 (§1.5.2 and §1.5.3: the api holds no system role). Earlier entries are in this file's history.
**Last verified:** 2026-12-25 — method: partial, the `demo/` row's reset wording read against `jobs.py`. Before that, 2026-12-23 — method: partial, the inbox lines read against `inbox.py`, `worker.py` and `models.py`. Before that, 2026-12-12 — method: partial, the `kinds` bullet's hint sentence read against `models.py`, migration 0097 and `extraction/kinds.py`. Before that, 2026-12-11 — method: partial, the `kinds` bullet read against `households/seed.py` and migration 0096. Before that, 2026-12-07 — method: partial, the system-session command list read against `cli.py` (`repair-receipt-references` runs through `_run_system`). Earlier the same day, the `structured_query.py` row and the MCP household paragraph read against `structured_query.py` (`count_over_time` filters by `household_conditions`), `mcp_server.py` and `api/stats.py`. Before that, 2026-12-05 — method: partial, the "Demo accounts" paragraph read against `auth/deps.py` (`enforce_route_policy`: the `DEMO_DENIED` check before the access check), `auth/route_policy.py` (`DEMO_DENIED`, `DEMO_ALLOWED`) and `mcp_server.py` (`_household_for_call`), with `tests/test_route_policy.py` and `tests/test_demo_lockdown.py` passing; the rest of the route-classes text re-read against the same `deps.py`, unchanged otherwise; §1.5's signup bullet against `accounts/signup.py` (`static_refusals`, `terms_apply`, `legal_refusals`). Earlier the same day, §1.6's `src/library/demo/` row against the package's five modules, with `tests/test_check_docs.py::TestModuleMap` green. The rest carries its earlier verifications forward (in this file's history).
**Covers:** src/library/auth/deps.py, src/library/tenancy.py

Library is a self-hosted document archive for one or more households. This document
describes the system design. The original decision record (with research and
rejected alternatives) is archived at
[archive/260610-project-inception-decisions.md](archive/260610-project-inception-decisions.md)
and [archive/260610-greenfield-build-plan.md](archive/260610-greenfield-build-plan.md)
— both are historical and describe the system as *planned*, not as built.
Per-feature design specs and plans live in [superpowers/](superpowers/), and the
development journal in [../journal/](../journal/).

## 1.1 System overview

Long-running services — `api`, `worker`, a Postgres (`db`) and a local
`embedder` sidecar — plus two one-shot jobs, `db-roles` and `migrate`, over
one shared data volume. `migrate` runs as the database owner; `api` and
`worker` connect as `library_app`, a role that is not a superuser
([deployment.md](deployment.md) §1.1.1):

```
                ┌────────────────────────────────────────┐
 iOS Notes ──┐  │ worker: OCR, Claude extraction,        │
 scanner   ──┼─▶│ inbox watcher, email poller   │──┐
 email     ──┘  │ (Procrastinate jobs)                   │  │
                └────────────────────────────────────────┘  │
                                                            ▼
 Vue SPA ─────▶ ┌────────────────────────────────────────┐ ┌──────────────┐
 REST clients ▶ │ api: FastAPI + mounted MCP server      │ │ PostgreSQL 17 │
 MCP clients ─▶ │ (/api, /mcp, /healthz)                 │▶│ + FTS (nl/en) │
                └────────────────────────────────────────┘ │ + job queue   │
                            │                              └──────────────┘
                            ▼
                /data/households/<h>: each household's originals + derived artifacts
```

- **api** — FastAPI app. Serves the REST API under `/api`, the MCP server
  mounted at `/mcp` (FastMCP, streamable HTTP), and `/healthz`. In
  production it also serves the built Vue frontend (baked into the image;
  hashed assets cached immutable, SPA fallback to `index.html` — see
  [deployment.md](deployment.md) §1.3). In dev the Vite server proxies
  `/api` instead.

  > **Naming note.** This service is deployed as **`library-webserver`**
  > on the home server (matching the `paperless-webserver` convention of
  > that stack). There is no separate frontend container and no separate
  > MCP container: the web app, REST API and MCP server are one process
  > on one port. "Webserver" describes the role — the HTTP-facing half
  > of the app, beside `worker` and `db` — not what it speaks.
- **worker** — same image, different entrypoint: a Procrastinate worker
  consuming jobs from Postgres (OCR, metadata extraction, thumbnails),
  plus the inbox watcher and periodic email poll. No Redis —
  Procrastinate queues jobs in Postgres via LISTEN/NOTIFY.
- **db** — PostgreSQL 17 with **pgvector**. Documents metadata, full-text
  search (generated tsvector columns in both `dutch` and `english` configs,
  accent-folded through `unaccent` so `Skoda` finds `Škoda`),
  chunk embeddings (`document_chunks`, HNSW), users/sessions/API tokens, and
  the job queue.
- **embedder** — a local [text-embeddings-inference](https://github.com/huggingface/text-embeddings-inference)
  sidecar serving **bge-m3** (multilingual, 1024-dim) over HTTP. Used by the
  `worker` (indexing) and the `api` (query-time `/ask`). Document text never
  leaves the host for embedding. See [ask.md](ask.md).

## 1.2 Document pipeline

Every ingested file follows the same lifecycle, recorded on the document
row: `received → ocr → extract → markdown → embed → indexed` (or `failed`
at any stage, with the reason in `ingestion_events`).

1. **Ingest** (any channel: web upload, inbox folder, email, REST, MCP).
   The file is hashed (SHA-256) and stored content-addressed under its
   household's root, `/data/households/<h>/originals/ab/cd/<sha256>`.
   Duplicate content is detected by hash within the household and not
   re-ingested; another household holding the same bytes gets a document and a
   file of its own (§1.3.2). HEIC is converted to JPEG (original kept).
2. **OCR** — routed by input type:
   - Born-digital `text/plain`/`text/markdown` → passthrough read, no OCR
     (the file content becomes the text layer directly).
   - PDF with a text layer → direct extraction (pypdfium2), no OCR.
   - Scans / image-only PDFs (the primary path — iOS Notes scan exports
     land here) → OCRmyPDF + Tesseract `nld+eng` with deskew/clean/
     oversample; also produces a searchable-PDF artifact.
   - Raw photos → OpenCV perspective correction + RapidOCR (PP-OCRv5
     latin model, CPU). One model covers Dutch and English together. Its
     ONNX weights are vendored in `models/ocr/` and copied into the
     image, so no OCR path reaches the network at run time.
   - Confidence gate: a low-confidence Tesseract result is retried via
     the neural path and the better result kept.
3. **Extract** — Claude (Haiku 4.5, structured outputs via
   `messages.parse()`) turns the document — normally its OCR text; for a
   thin scan (average OCR text below
   `LIBRARY_EXTRACTION_VISION_MIN_CHARS_PER_PAGE` chars/page) or
   unusable OCR, the original file itself (vision) — into metadata: kind, sender, title,
   summary, document date, amounts, expiry, language, suggested tags, and —
   for general-reference material — `topics`. The prompt spans both
   transactional paperwork and general material (manuals, reference docs,
   research papers, notes); long documents are **window-sampled** (head +
   evenly-spaced middles + tail, joined by `[...]`) rather than truncated, so
   signal from a whole manual reaches the model within a fixed token budget.
   Low-confidence documents escalate to Sonnet 4.6. Extraction is
   idempotent and re-runnable; a document whose extraction fails stays
   searchable by its OCR text. As the final step inside `apply_extraction`,
   deterministic validation rules run against the extracted values and OCR
   text: they set `review_status` (`verified`/`needs_review`/`unreviewed`)
   on the document row and write findings to `extra["validation"]`. A batch
   eval harness (`library eval-extractions`) combines the corrections
   flywheel with an LLM-as-judge to produce per-field accuracy numbers;
   see [ingestion.md](ingestion.md) "Extraction quality". Once extraction
   lands, a **separate best-effort matter-classification pass** is deferred as
   its own job (never blocking the pipeline): a second, cheap Anthropic call
   auto-files the document into 0..n existing **business matters** (evergreen
   subject categories) — kept out of the main extraction call so the vocabulary
   can change and the corpus be re-filed cheaply without re-running full
   extraction. Merge-only, budget-gated, and skipped for user-curated matters;
   see [ingestion.md](ingestion.md) "Matter classification".
4. **Markdown** — Claude vision (Haiku 4.5 by default) rasterizes each
   page and renders a clean GitHub-flavored markdown representation,
   grounded on the OCR text. One `messages.parse()` call per page-image
   batch; results are stored per page in `document_pages`. **Born-digital
   `text/markdown`/`text/plain` bypass the vision model entirely**: the raw
   content is already the text layer, so it is written as a single
   `document_pages` row with no API call or budget spend. Best-effort,
   exactly like extraction: disabled feature, missing API key, blown
   budget, unusable input, or an API error all produce a skip/failed event
   and the document continues to `embed`. At the tail of this stage a
   **fill-only extraction repair pass** (`library.extraction.repair`) gets one
   look at the fresh page markdown: when validation still reports
   `missing_date`/`missing_sender`/`generic_sender`, a single cheap call fills
   only the null fields (or replaces a generic-named sender) and revalidates —
   equally best-effort, audited via `extraction_repair_completed`/`_skipped`
   events. See [ingestion.md](ingestion.md) "Markdown layer" and
   "Fill-only extraction repair".
5. **Embed** — the document's text is chunked and embedded (bge-m3, 1024-dim)
   by the local `embedder` sidecar; vectors land in `document_chunks` (HNSW
   index) for semantic retrieval. When `document_pages` exist the embed
   stage chunks each page's markdown and tags every chunk with its
   `page_number`; otherwise it falls back to `ocr_text` with
   `page_number = NULL`. Best-effort: a document that fails to embed still
   reaches `indexed` and stays searchable by full-text. See [ask.md](ask.md).
6. **Index** — metadata and text become searchable (Postgres FTS, both
   Dutch and English stemming; semantic retrieval via `document_chunks`) and
   visible in the UI. The two STORED generated tsvector columns fold in
   `title`, `summary`, `coalesce(pages_markdown, ocr_text)` — preferring the
   vision "understood layer" and falling back to raw OCR (migration
   `0025_fts_page_markdown`) — **and `topics`** (the auto-extracted subject
   phrases, via an immutable `topics::text` cast; migration `0012_topics_fts`),
   so a document is findable by its topics and by body text OCR never captured.

## 1.3 Data model (summary)

The central table is `documents`; everything else hangs off it. Originals on
disk are immutable — every other table (embeddings, page markdown, etc.) is a
re-derivable artifact.

**`documents`** — one row per ingested file. Key columns:

- Identity & lifecycle: `hash`, `mime`, lifecycle `status`, `review_status`
  enum, uploader, source channel.
- Extracted metadata: `title`, `summary`, `document_date`, `language`,
  `amounts`/`expiry`, OCR text + confidence.
- `topics` — JSONB list of human-readable subject phrases (general-reference
  material).
- `extra` — JSONB for kind-specific fields, plus `extra["validation"]` and
  `extra["corrections"]`.

**Lookup tables** (FKs from `documents`):

- `senders` — who a document is from.
- `recipients` — who it is addressed to (mirrors `senders`, nullable FK;
  migration 0016 seeds a "John" recipient and backfills existing docs). An
  optional `recipients.user_id` (migration 0020) links a recipient to a user:
  creating a user auto-links a recipient named by their display name. Ingestion
  fills the recipient via a priority ladder — the recipient **named in the
  document** (salutation) first, then the email `To:` user, then the uploader/
  owner — creating a plain recipient from a high-confidence document-stated name
  when it matches no known person (see ingestion.md, "Applying results", and
  admin.md §1.2.4).
- `kinds` — document type. Seeded in every household: invoice, receipt,
  certificate, utility bill, parking ticket, warranty, manual, reference,
  research, note, letter, contract, ticket, other (general-reference kinds added in migration 0010
  alongside `topics`), `quote` (migration 0017) and `tax` (migration 0096: a letter from a tax
  authority about tax, which `utility-bill` no longer covers). Users can add kinds
  inline via `POST /api/kinds` (slugified, case-insensitively deduped, with a
  near-duplicate guard). Each kind has an optional `hint` (migration 0097, 300
  characters at most) that extraction reads when it offers the household's kinds
  to the model (see ingestion.md, "A household's own kinds"). Quotes are estimates, **not** real expenditure, so
  they are excluded from spend totals (see [ask.md](ask.md)).

**Per household.** The lookup tables (`senders`, `recipients`, `kinds`), the
collections below (`tags`, `projects`, `matters`) and the facet vocabulary
(§1.3.1) belong to a household, like the documents that point at them. A name,
slug or facet key is unique within its household (migration 0052 dropped the
instance-wide uniques; 0047's per-household ones stay), so two households can
each have a sender or a kind of the same name, and every lookup, list and
write names its household. A new household gets the default kinds and the
shipped facet vocabulary from `library.households.seed.seed_household`;
household 1 has them from its migrations. A user belongs to no household of
their own (`users` has no `household_id`): matching a name or an address to a
user looks only at the members of the household (`household_memberships`),
and a member's recipient is per household, at most one each (migration
0053), so a user in two households has a recipient in each. Seeding a
household with its founding member creates that member's recipient too
([ingestion.md](ingestion.md), "Applying results").

**Collections:**

- `tags` — many-to-many.
- `projects` — first-class collections (`projects` + `document_projects`,
  migration 0011). Soft-archived via `archived_at`; documents survive a
  project delete.
- `matters` — evergreen business-subject categories (`matters` +
  `document_matters`, migration 0028), each with a `hint` the LLM matter
  classifier reads. Also soft-archivable via `archived_at`; documents survive a
  matter delete. Populated automatically (see §1.2 step 3) but hand-editable.

### 1.3.1 Facet labels

`facets` / `facet_values` / `facet_value_aliases` / `document_labels` /
`facet_value_suggestions` — the controlled label vocabulary that replaced 771
drifted free-form tags (migration 0032; module `src/library/facets/`, §1.6;
full design in [facets.md](facets.md)). A facet (`category`, `scope`,
`cost_type`, …) is a closed set of values; **labels live on the document**,
one row per `(document_id, facet_id)` in `document_labels`.

That composite **primary key** — `(document_id, facet_id)` — is what
guarantees at most one value per facet per document: a second `INSERT` for a
facet the document already has a value for is a primary-key conflict, not a
second row, so the labelling code upserts rather than needing an application-
level check. A composite **foreign key** on `document_labels(facet_value_id,
facet_id)` referencing `facet_values(id, facet_id)` — backed by a redundant
`UNIQUE (id, facet_id)` on `facet_values` — is what stops a label pointing at
another facet's value: without it, nothing in the schema would prevent a row
claiming facet `scope` while its `facet_value_id` actually names a `category`
value, which would silently corrupt any `GROUP BY` over labels.

**Derived artifacts** (rebuildable from the original):

- `document_pages` — per-page markdown renderings, PK `(document_id, page_number)`.
- `document_chunks` — per-chunk embeddings (pgvector + HNSW). Each chunk carries
  `page_number` when generated from `document_pages`, `NULL` when falling back
  to `ocr_text`.
- `ingestion_events` — append-only audit trail.
- `held_emails` — lifecycle records for emails the email-in triage held for
  review instead of filing (`held` → `ingested`/`dismissed`, migration 0026);
  snapshots the per-item decision trace and points at the message in the Held
  IMAP folder by Message-ID. See [ingestion.md](ingestion.md), "Held for
  review".
- `email_selection_traces` — append-only per-email skip audit (migration 0027):
  one row (with the full decision list) per processed email whose selection
  filtered or dropped at least one item, so an email whose items were all
  skipped still leaves a durable record. Read via
  `GET /api/settings/email-triage/recent-skips`. See the
  [email-triage runbook](runbooks/email-triage.md) §6.
- `note_versions` — append-only; one (title, body) snapshot per edit/restore of
  an in-app note (`source = note`, migration 0013, which also adds `note` to the
  `document_source` CHECK).

**Ask:**

- `ask_threads` — one conversation per owner.
- `ask_turns` — one Q&A turn per thread; stores cost/provenance (including
  which backend answered, the input-token split and the model-call count, see
  [ask.md §1.4](ask.md)) and the serialized Anthropic message blocks replayed
  into follow-up questions.
- `fx_rates` — small reference FX snapshot (USD base, date-aware) for
  converting cross-currency amounts ([charts.md](charts.md), [admin.md](admin.md)
  §1.2.6).

**Seven dropped series tables.** The legacy series stack — the emergent and
authored series that `/charts` used to draw — was deleted on 2026-08-31 (see
[charts.md](charts.md) for what replaced it, and
[archive/smart-groups.md](archive/smart-groups.md) for the semantic variant). It
shipped in two halves: the code first, and then **migration 0038**, which drops
the seven tables the code used to read. The gap between the two deploys existed
so that a revert of the first still had its rows to come back to; it is closed,
and the tables are gone from the schema. Nothing here is a live table any more,
so this list is a map for reading old migrations, not part of the data model:

`series_insights` (created 0009), `series_membership_overrides` (0015),
`series_meta_overrides` (0018), `authored_series` and `authored_series_members`
(0019), `authored_series_suggestions` (0021), `authored_series_exclusions`
(0029) — all seven dropped by 0038.

0038's `downgrade` recreates the seven **empty**, mirroring those six
migrations' `create_table` calls (including the three columns 0029 added later,
and the `NULLS NOT DISTINCT` uniques). It restores the schema so an older image
can boot, never the rows: those are gone, and only a database backup returns
them.

**Auth:** `users`, `sessions`, `api_tokens`, plus five tables for the OAuth
authorization server that lets MCP connectors sign in as a Library user
(migration 0040, `library.auth.oauth_provider`). Request ids, codes and tokens
are stored as SHA-256 digests only:

- `oauth_clients` — dynamically registered clients (RFC 7591); redirect URIs are
  allow-listed at registration (`LIBRARY_OAUTH_REDIRECT_ALLOWLIST`).
- `oauth_grants` — one row per user and client consent; revoking it kills every
  code and token under it.
- `oauth_authorization_requests` — a pending `/authorize` waiting on the consent
  page (10 minutes).
- `oauth_authorization_codes` — single-use codes bound to the grant, PKCE
  challenge, redirect URI and resource (5 minutes).
- `oauth_tokens` — access (1 hour) and refresh (30 days, rotated) tokens;
  `family_id` links a rotation chain so a replayed refresh token revokes it.

**Instance configuration:**

- `instance_settings` — key/value (JSONB) store for instance-wide operational
  settings an admin can change at runtime, without a redeploy or restart
  (migration 0030). Currently holds only `llm_backend.<surface>`, selecting the
  metered API or a Claude subscription per LLM surface — see
  [llm-backends.md](llm-backends.md). Deliberately an **override layer**: a
  missing row means "use the environment value", so an empty table behaves
  exactly as the deployed configuration says, and reverting a setting is
  deleting its row. This is the third kind of configuration in the system,
  alongside per-user display preferences (`users.preferences`) and startup
  environment variables (`Settings`); it exists because a value that is both
  instance-wide *and* mutable at runtime fits neither.

**Households** (migration 0046):

- `households` — one row per household. The existing library is household 1.
- `household_memberships` — which users belong to which household, keyed by
  `(household_id, user_id)`, each with a role: `owner`, `admin`, `member` or
  `viewer`. 0046 made every existing user a member of household 1: `owner` if
  `users.is_admin`, otherwise `member`. A user joins a household when it is
  made for them (`library user add --new-household`, `POST /api/households`,
  `POST /api/admin/users` with `new_household_name`), when the operator adds
  them (`library user add`, `library household add-member`,
  `POST /api/admin/users`), or by accepting an invite. Every household keeps
  at least one owner (admin.md §1.1.4).
- `household_invites` (migration 0055) — a household's pending and spent
  invites: the invitee's email, the role, the SHA-256 of the token, who
  invited, and when it expires, was accepted (and by whom) or was withdrawn.
  A household's own rows, under row-level security like the others.
- `household_settings` — one row per household, keyed by `household_id`. It
  has no setting columns yet.
- `household_pdf_passwords` (migration 0059) — a household's PDF passwords,
  one row each, encrypted with `LIBRARY_SECRET_KEY` (`secret_box.py`), with
  the order to try them in. A household's own rows, under row-level
  security; never exported, kept by a reset, deleted by erasure.
- `household_email_tokens` and `household_email_senders` (migration 0061) —
  a household's mail-in address token and the senders it takes mail from.
  A token row holds the token's SHA-256, which incoming mail is looked up by,
  its ciphertext under `LIBRARY_SECRET_KEY`, and its state: `active`, or
  `grace` with the time a rotated-out token stops routing. A household's own
  rows, under row-level security; the tokens are never exported and the
  senders are; a reset keeps both, erasure deletes both
  ([ingestion.md](ingestion.md), "Household: each has its own address").

Every table that holds a household's data has a `household_id` column:
`NOT NULL`, `DEFAULT app_household_id()` (the household of the transaction,
migration 0082), and a foreign key to `households` with
`ON DELETE RESTRICT`. `TENANT_TABLES` in `src/library/models.py` lists them, and
`tests/test_migrations.py` checks that list against the database in both
directions. The twelve tables other rows point at (documents, the lookup and
collection tables, facets and facet values, spend lines, document comments and
Ask threads) also carry `UNIQUE (household_id, id)`, and `document_chunks` has
a btree index on `(household_id, document_id)`. Users, credentials, OAuth
clients, `fx_rates`, `instance_settings` and `eval_runs` stay instance-wide.

A household-owned row references its parent by `(household_id, id)` (migration
0047): `documents (household_id, sender_id)` references
`senders (household_id, id)`, and the same holds for every reference between
two household-owned tables. A row therefore cannot point into another
household, whatever the application code does. Each composite key keeps the
`ON DELETE` of the single-column reference it replaced, which migration 0082
dropped. Where that is `SET NULL` (a document's sender, recipient and kind),
it clears only the reference column (`ON DELETE SET NULL (sender_id)`) and
leaves `household_id`. The ORM relationships write only the reference column,
never `household_id`. A link row the ORM writes for a document's tags,
projects or matters gets its `household_id` from the column default.

Names are unique per household (also migration 0047): sender and recipient
names, the tag, kind, project and matter slugs, facet keys, chart names, a
document's `sha256` and `paperless_id`, and the one open held email per
Message-ID. Migration 0050 dropped the instance-wide uniques on the last three,
so two households can hold the same file, the same paperless id and the same
open Message-ID (§1.3.2), and 0051 and 0052 dropped the rest, so no name is
unique across the whole instance. Signup refuses to start while any of the
eleven is back (`GLOBAL_UNIQUES` in `accounts/signup.py`).

`sessions.active_household_id`, `api_tokens.household_id` and
`oauth_grants.household_id` are nullable. 0046 set them to 1 on existing rows,
and every token and grant created since names its household (§1.5.2). One
left with none, made by an older image, is tied to its user's household the
first time it is used, when the user has exactly one. Deleting a household
clears a session's active household and deletes the API tokens and OAuth
grants bound to it.

A new row's `household_id` comes from the household the code is working in
(§1.5.2), through the database default on every `household_id` column, the
link tables' included: `app_household_id()`, the household `library.tenancy`
hands the transaction. Every path that writes rows sets one: requests, the
worker's jobs, the CLI, MCP tool calls, the inbox folder and the email
poll. A row written where none is set is refused (`NOT NULL`), never filed
into household 1. A session with no household of its own (a system session,
or one opened in a job) hands Postgres the context's household when its
transaction begins, and again before a flush or an ORM `INSERT` when the
context has changed since, so the email poll's system sessions file each
message's rows in its household.

Every query a request makes is limited to its household twice: row-level
security in the database (§1.5.3), and an explicit `household_id` filter
in the app.

### 1.3.2 Files and duplicates per household

Each household has a storage root of its own, `{data_dir}/households/<h>/`,
with the same two trees the store has always had:

```
{data_dir}/households/<h>/originals/<sha[0:2]>/<sha[2:4]>/<sha256>
{data_dir}/households/<h>/derived/<sha[0:2]>/<sha[2:4]>/<sha256>/<artifact>
```

Every function in `library.storage` takes a required `household_id`, and every
caller passes the household of the row it works on: the document's, or, at
ingest, the household the new row is written in. So the same bytes uploaded in
two households are two files, and deleting one never touches the other. The
alternative, one shared tree with a count of the documents using each file,
was rejected: one missed decrement deletes another household's file, and
erasing a household could not be a directory removal.

Duplicates are detected per household. Ingest looks for a document with the
same `sha256` in the household it is filing into, and so does its fallback
when two ingests race. The paperless importer's "already imported?" lookup is
scoped the same way, and so is the email poll's "is this message already held
for review?" check. B uploading a file A holds gets a new document, exactly as
for a file no household holds: A's document gets no event and A's uploader no
notification.

**The legacy layout.** Before households had roots, files lived at
`{data_dir}/originals/...` and `{data_dir}/derived/...`. Those files are
household 1's. `library storage adopt-legacy` moves them into household 1's
root ([deployment.md §1.7.4](deployment.md)). Nothing reads or deletes them
there any more: the api and the worker refuse to start while a file is left
in the legacy layout, rather than answer 404 for household 1's documents.

### 1.3.3 Exporting and erasing a household

**Export** (`households/export.py`). A job on the app role, in the
household (`tenancy.household_session`), reads every table in
`TENANT_TABLES` with an explicit `household_id` predicate on top of
row-level security, so two layers keep another household's rows out (§1.5.3).
It writes one JSON object per row into a zip with the household's stored
files and its member list. Rows that belong to one user (Ask threads and
turns, saved views) are only the exporter's. `export.NOT_EXPORTED` leaves
out the list of exports itself and the PDF passwords. The zip is written under the
household's own root, `households/<h>/exports/`, as a `.part` file renamed
when complete. The export's row (`household_exports`, a household table under
the policy) records who asked, its state and its expiry, seven days after it
finished; the download route serves it only to that owner. A daily job
(`purge_expired_exports`) deletes expired exports, and export files whose row
is gone (their exporter's account was deleted).

**The erasing state.** `households.erasing_at` is set when an owner erases
the household, or when its last member deletes their account. From then on
nothing new lands in it, because every entry point stops at one of these:

- `auth.deps.memberships_of`, which every household request, switch and
  household list reads, leaves it out, so for its members it is as if they
  had left it;
- the MCP server's household choice leaves it out the same way;
- `households.service.add_member` refuses it, so neither an invite nor
  `library household add-member` joins it;
- the email poll skips a mailbox that files into it;
- a job refuses to start work in it (`jobs._in_household_of`), and fails at
  once.

**Erasure** (`households/erase.py`, job `erase_household`). It runs on the
app role in the household, like the export, and each step is idempotent, so
a job that dies is run again and finishes. An hourly job
(`resume_household_erasures`) requeues an erasure that has no job. The steps:
delete the household's queued jobs and wait for its running ones (up to 30
minutes after the erasure was asked for, then go on); revoke each member's
credentials for it (`auth.service.revoke_household_credentials`); delete
each household table's rows, children first; remove the storage root; then,
in one transaction that locks the household's row `FOR UPDATE`, delete
whatever rows arrived meanwhile, the tokens and grants bound to it, the
memberships and the household. That lock conflicts with the `FOR KEY SHARE`
lock every insert's foreign key takes on its household, so a write that got
past the erasing check before it was set either commits first and is
deleted, or waits and then fails on the missing household. The storage root
is removed again after that commit, in case a straggler wrote a file. Then
one log line with the household's id and counts, nothing else.

The storage root is removed by `storage.remove_household_root`: the one path
`{data_dir}/households/<h>`, never a link, never the legacy layout. Household
1's legacy files cannot be told from a stray file in a shared tree, so
erasure refuses household 1 while any remain. Reset does not: it removes
each reset document's files by hash through `storage.remove`, which finds
them in the root or the legacy layout.

**Which tables.** `TENANT_TABLES` is the one list: erasure deletes those
tables' rows (in the order `Base.metadata.sorted_tables` gives, reversed),
then the three tables that tie a user or a credential to a household
(`api_tokens`, `oauth_grants`, `household_memberships`). Rows of a table in
`erase.SURVIVES_ERASURE` stay: that is the AI spend ledger, `llm_spend`,
whose rows keep the household id with no foreign key and hold no content
([llm-backends.md §9.1](llm-backends.md)).
`tests/test_household_erasure.py` reads every base table with a
`household_id` column from `information_schema` and fails when one is in none
of those three sets, so a new household table cannot be forgotten; another of
its tests erases a household that has a row in every one of them and checks
each is empty afterwards and every other household's rows and files are
unchanged.

**Reset** (`library household reset`) deletes the same content tables except
invites and settings, in one transaction holding the household's row, then
seeds the household again and keeps its members.

**Deleting an account** (`DELETE /api/auth/me`, `erase.delete_account`).
Under each household's membership lock it refuses when the user is the only
owner of a household with other members; otherwise it marks each household
where they are the only member for erasure, deletes the user, and queues
those erasures. Deleting the user row does the rest through foreign keys,
whose actions Postgres runs without row-level security, so they reach every
household: sessions, tokens, grants, devices, memberships, saved views,
exports and, since migration 0056, Ask threads cascade; documents' uploader,
comments' author, held mail's owner and a recipient's user are set to `NULL`,
leaving the household's content in the household.

## 1.4 Interfaces

- **REST API** (`/api`) — versioned, cookie- or bearer-authenticated,
  OpenAPI-documented. The full product surface: search, CRUD, downloads,
  ingestion, in-app **note authoring** (`/api/notes` — create / edit-in-place /
  version history / restore, see [api.md §1.17](api.md)), job status, and
  natural-language **Ask** (`POST /api/ask`, see [ask.md](ask.md)).
- **MCP server** (`/mcp`) — FastMCP over streamable HTTP, bearer tokens:
  static `library_…` tokens, and OAuth access tokens from Library's own
  authorization server when OAuth is on (see §1.5). Tools for searching (by
  keyword or by meaning), reading, totalling amounts, fetching files,
  ingesting, writing notes, editing and commenting on documents from LLM
  clients. See [mcp.md](mcp.md).
- **Web app** — Vue 3 SPA on Library's design system, "Quiet", shared with
  Family Finances: violet for actions, cards without outlines, light and dark
  themes from one set of tokens, Inter Variable self-hosted. The Mosaic
  (Cruip) sidebar shell stays, shared with journal insights. Content-first,
  responsive 320px-up, accessible. See [brand.md](brand.md) and
  [frontend.md](frontend.md); history in `journal/260613-mosaic-reskin.md` and
  `journal/261121-quiet-design-system.md`.

### 1.4.1 Live job events

Document processing runs in the **worker**, but the UI lives in the **api**
process. They are bridged by Postgres `LISTEN/NOTIFY`: as a document moves
through the pipeline, `library.jobs.notify_document_event` emits a `NOTIFY` on
the `library_doc_events` channel (best-effort — a notify failure never strands a
document). The api process runs a single process-wide events broker
(`library.events_broker`) that holds *one* `LISTEN` connection and hands each
notification, in-process, to every connected client of the household the
notification names (a `NOTIFY` reaches every listener, and row-level security
does not filter it); the Server-Sent Events endpoint (`GET /api/events`,
`library.api.events`) just drains a per-client queue. SSE Postgres usage is
therefore capped at one connection per process regardless of how many browser
tabs are streaming. A notification that names no household reaches no one
([jobs-and-notifications.md](jobs-and-notifications.md) §1.2.4).

On the frontend, a Pinia `jobs` store opens one `EventSource`, tracks in-flight
documents (driving the navbar running-jobs indicator and the live `/jobs` view),
and raises a toast when a document reaches `indexed` or `failed`. The flow is
strictly one-way (server→client), which is why SSE is used rather than a
WebSocket. See [api.md](api.md) §1.8.5 and
[jobs-and-notifications.md](jobs-and-notifications.md).

## 1.5 Authentication

Each person has an account of their own, and each account is a member of one
or more households (§1.5.1). Each claim below names the test that holds it.

- **Browser.** A user signs in with a username or a verified email
  (`tests/accounts/test_account_email.py::test_a_verified_email_signs_in_and_an_unverified_one_does_not`).
  Passwords are Argon2 hashes (pwdlib). The session lives in Postgres, its
  token stored hashed (`tests/test_auth.py::test_session_token_stored_hashed`),
  in an httpOnly cookie
  (`tests/test_auth.py::test_login_sets_cookies_and_returns_user`). A write
  from a cookie session needs the CSRF header
  (`tests/test_auth.py::test_cookie_post_without_csrf_header_403`). Email
  verification, password reset and password change are in
  [accounts.md](accounts.md).
- **Automation (REST and MCP).** Opaque bearer tokens, one per integration,
  stored hashed and revocable one by one
  (`tests/test_auth.py::test_revoked_token_401`). Each is tied to one
  household (§1.5.2).
- **OAuth for MCP.** When `LIBRARY_PUBLIC_BASE_URL` is `https` (or `http`
  on `localhost`), Library is its own OAuth 2.1 authorization server for
  claude.ai, ChatGPT and Claude Code
  (`tests/test_mcp_oauth.py::test_full_flow_with_sdk_oauth_client`). A user
  approves a client on the consent page (`/oauth/consent`), and the grant
  names the household it works in. See [mcp.md](mcp.md).
- **Rate limits.** Failed logins and the OAuth endpoints are limited
  in-process, per client
  (`tests/test_ratelimit.py::test_login_throttled_per_client_key`,
  `tests/test_ratelimit.py::test_token_endpoint_throttled`). The client is
  the socket peer, or the header `LIBRARY_TRUSTED_CLIENT_IP_HEADER` names
  when the peer is inside `LIBRARY_TRUSTED_PROXY_CIDRS`
  (`tests/test_ratelimit.py::test_spoofed_header_from_a_peer_outside_the_proxy_networks_is_ignored`).
  A browser the user signed in on before has its own budget, so a stranger
  cannot lock the owner out
  (`tests/test_ratelimit.py::test_known_device_signs_in_after_strangers_lock_the_username`).
  See [deployment.md §1.5.1](deployment.md).
- **Signup is built and off.** `LIBRARY_SIGNUP_ENABLED` defaults to false,
  and while it is off every signup route answers `404`
  (`tests/accounts/test_signup.py::test_every_signup_route_is_404_while_the_flag_is_off`).
  With it on, the api refuses to start while any precondition is missing
  (`tests/accounts/test_signup_seams.py::test_the_app_refuses_to_start_with_signup_on_and_a_precondition_missing`):
  outbound mail, the ALTCHA secret, `Secure` cookies, the trusted proxy,
  the terms and privacy pages when any of them is set (they are optional,
  all or none), and no instance-wide unique left in the database
  (`tests/accounts/test_signup_seams.py::test_a_global_unique_still_in_the_catalog_is_a_reason_to_refuse`).
  Production runs with it off. [accounts.md §1.7](accounts.md) has the
  list, and [roadmap.md](roadmap.md) what switching it on still needs.

### 1.5.1 Authorization model

The decisions are in
[adr/0001-open-signup-multi-household.md](adr/0001-open-signup-multi-household.md).
The model they replace, one shared library with no per-user ownership, is
archived at
[archive/261202-shared-library-authorization-model.md](archive/261202-shared-library-authorization-model.md).

**The household worked in.** Every request to a household's data works in
exactly one household, picked per request (§1.5.2). A user in no household
gets `403` and can still sign out
(`tests/test_tenancy_context.py::test_a_user_with_no_household_is_refused_but_can_still_sign_out`).
A user in several households whose session has chosen none gets `409`
(`tests/test_tenancy_context.py::test_a_user_in_several_households_must_choose_one`).
A browser write from a page that still shows another household is refused
with `409` before any work
(`tests/isolation/test_expected_household.py::test_every_household_write_from_a_page_showing_another_household_is_refused`).

**Two kinds of authority, kept apart.**

- **The operator** runs the instance: `users.is_admin`, `is_operator` in
  the API. The flag is not a household role and gives none
  (`tests/test_route_policy.py::test_the_operator_flag_is_not_a_household_role`,
  `tests/isolation/test_self_and_operator.py::test_household_admin_role_is_not_the_operator_flag`).
  An operator in no household reaches the operator routes and no
  household's data
  (`tests/test_households_api.py::test_an_operator_in_no_household_reaches_operator_routes_and_no_household_data`).
- **A household role**, `household_memberships.role`, is the caller's role
  in the household the request works in, ordered viewer < member < admin <
  owner (`tests/test_route_policy.py::test_household_roles_are_ordered`).

**Route classes.** `auth/route_policy.py` gives every route one access
level in `ROUTE_POLICY`, keyed by method and path template
(`tests/test_route_policy.py::test_route_policy_covers_every_route`). One
dependency on the `/api` router, `enforce_route_policy`, checks it, and a
route the table does not list is refused
(`tests/test_route_policy.py::test_a_route_the_policy_does_not_list_is_refused`).
Every route answers every role as the table says
(`tests/test_route_policy.py::test_every_route_answers_every_role_as_the_policy_says`).

| Access | Who | For example |
| --- | --- | --- |
| `PUBLIC` | anyone | `/healthz`, sign-in, the signup routes, the legal pages |
| `SELF` | any signed-in user, in no household | their own sessions, tokens and preferences; listing, creating and switching households; accepting an invite |
| `VIEWER` | any member, a viewer included | reading documents and money; their own Ask threads and saved views; the mail-in address |
| `MEMBER` | member, admin or owner | uploading and editing; naming new vocabulary; AI spend and storage |
| `HOUSEHOLD_ADMIN` | admin or owner | renaming, merging and deleting vocabulary; permanent delete; members and invites; PDF passwords; a new mail-in address |
| `HOUSEHOLD_OWNER` | owner | exporting and erasing the household |
| `OPERATOR` | the operator | the instance: users, AI caps, storage quotas, LLM backends, FX seeding |

[admin.md §1.1.3](admin.md) lists every route's level
(`tests/test_route_policy.py::test_the_admin_doc_lists_the_route_policy`).
The MCP mount is one `VIEWER` entry. Its tools check the role themselves,
and a viewer is refused every write tool
(`tests/test_mcp_households.py::test_a_viewer_reads_and_is_refused_every_write_tool`).

**Demo accounts.** A throwaway account of the public demo (`users.is_demo`,
[ADR 0003](adr/0003-public-demo-throwaway-accounts.md)) is a viewer of the
demo household, so the table above already keeps it from writing. On top,
`enforce_route_policy` refuses it every route in `route_policy.DEMO_DENIED`
with `403` "Not available in the demo.", before the access check: creating a
household, accepting an invite, making tokens, approving an OAuth client,
changing a password, the notification and email-triage settings, the LLM
backend list and the mail-in address
(`tests/test_demo_lockdown.py::test_a_demo_viewer_is_refused_every_denied_route`).
Every `PUBLIC`, `SELF` and `VIEWER` route is in that set or in
`DEMO_ALLOWED`, so a new one needs a decision
(`tests/test_route_policy.py::test_every_route_a_demo_account_reaches_has_a_demo_decision`).
The MCP mount is in the set too, but the `/api` gate does not run on it, so
the MCP server refuses a demo account's token on every tool call itself
(`tests/test_demo_lockdown.py::test_mcp_refuses_a_demo_account_s_bearer`).

**Isolation: row-level security as the floor, app filters on top.**

- **The floor.** Postgres row-level security on every household table
  compares `household_id` with `app_household_id()`, the household the
  transaction was handed
  (`tests/test_rls.py::test_every_tenant_table_is_forced_with_the_household_policy`).
  With no household a session sees nothing
  (`tests/test_rls.py::test_with_no_household_the_app_role_sees_nothing`),
  and it cannot write into another household
  (`tests/test_rls.py::test_the_app_role_cannot_write_into_another_household`).
  It reaches raw SQL, Core statements and the money views, which no app
  filter can (§1.5.3).
- **The app filters.** App code loads a household's row by id through
  `tenancy.get_in_household`, which reads another household's row like an
  id no row has
  (`tests/test_get_in_household.py::test_another_households_row_reads_like_an_unknown_id`),
  and never through `session.get`
  (`tests/test_household_loads_guard.py::test_no_session_get_on_a_household_table`).
  Lists, aggregates and lookups by name carry an explicit `household_id`
  predicate (§1.5.2).
- **The proof.** The isolation suite runs twice in CI: as `library_app`,
  under row-level security, and as `library_system`, which bypasses it, so
  the app filters must isolate on their own
  ([testing.md §1.5](testing.md)). Both passes ledger nothing
  (`tests/isolation/test_route_classification.py::test_the_ledger_size_equals_its_baseline`,
  with a baseline of 0). `scripts/isolation_probe.py` checks the same from
  outside, over HTTP, against two households of a running server
  (`tests/test_isolation_probe.py::test_the_probe_passes_against_two_separate_households`,
  `tests/test_isolation_probe.py::test_the_probe_fails_on_a_leak_and_names_the_check`);
  see [deployment.md §1.5.6](deployment.md).

**The tenancy contract (migration 0082).** The households migration ran as
expand, code, contract. Migration 0082 is the contract step, and leaves
these rules:

- A household table points at another only through a composite key,
  `(household_id, x_id)` referencing the parent's `(household_id, id)`, so
  no row can point into another household
  (`tests/test_tenancy_schema.py::test_every_reference_between_household_tables_is_a_composite_key`,
  `tests/test_tenancy_schema.py::test_a_link_row_cannot_join_two_households`).
  The single-column keys are gone
  (`tests/test_migrations.py::test_0082_round_trip_drops_the_single_column_keys_and_the_default_1`).
- `household_id` defaults to `app_household_id()`. A row that names no
  household lands in the transaction's household, and with none it is
  refused, never filed in household 1
  (`tests/test_migrations.py::test_0082_a_row_naming_no_household_lands_in_the_transactions_or_is_refused`,
  `tests/test_tenancy_context.py::test_without_a_household_a_row_is_refused_not_filed_in_household_one`).
- Names, slugs and file hashes are unique per household, not across the
  instance
  (`tests/test_tenancy_schema.py::test_two_households_can_share_a_name_but_one_household_cannot_repeat_it`,
  `tests/test_migrations.py::test_at_head_no_instance_wide_unique_is_left_and_signup_may_start`).
- Every job that works on one household's data names its household, and the
  worker fails one that does not
  (`tests/test_job_households.py::test_every_task_on_one_households_data_takes_a_household`,
  `tests/test_job_households.py::test_the_worker_fails_a_job_that_names_no_household_and_runs_the_next`).
  The migration gave each waiting job its household, or cancelled it when
  its row was gone
  (`tests/test_migrations.py::test_0082_names_the_household_of_every_waiting_job_or_cancels_it`).
- Downgrading to 0063 puts back the single-column keys and `DEFAULT 1` at
  any time. Going back past 0052 recreates the instance-wide uniques, so it
  fails once two households hold the same name, and, being one transaction,
  changes nothing
  (`tests/test_migrations.py::test_0082_downgrade_is_one_way_once_two_households_hold_the_same_names`).
  Past that point, restore the pre-upgrade dump
  ([deployment.md §1.7.9](deployment.md)).

### 1.5.2 Household context

Every authenticated `/api` request works in one household, and
`library.tenancy` hands that household to the database.

**Resolving it.** The `current_household` dependency runs after
`current_user` on every `/api` route except the `/api/auth/*` routes (sign
in, sign out, the current user and API tokens) and the OAuth consent routes
under `/api/oauth`. Those work without a household, so a user who has none
can still sign out. It picks the household like this:

- **Browser session:** `sessions.active_household_id`, when it is set and the
  user is still a member of that household. Otherwise the user's only
  household.
- **API token:** `api_tokens.household_id`, set when the token is created to
  the household its creator was working in. The user must still be a member
  of it; a token bound to a household the user has left is refused rather
  than moved to another one. A token with no household, from before tokens
  named one, is tied to the user's only household at its first use
  (`auth.service.validate_api_token_record`); for a user in several it is
  refused with `409`.
- **OAuth access tokens** reach only `/mcp`, which this dependency does not
  cover. Their household is their grant's, `oauth_grants.household_id`, set
  on the consent page, and they carry it in their claims. An MCP tool call
  picks its household in a middleware of its own, by the same rules as for a
  static token ([mcp.md §1.4](mcp.md)).

The same dependency reads the user's role in the chosen household, for
the route policy (`current_household_access`); it is worked out once per
request. A user with no household gets `403`. A user in several households whose
session has not chosen one gets `409`. [api.md §1.9](api.md) gives the
messages. A successful JSON response carries the household's id in the
`X-Library-Household` header, so the web app can tell when another tab
switched household. Errors, files and event streams do not carry it.

**Handing it to the database.** Postgres reads the household from the
setting `app.household_id`. It is set with
`set_config('app.household_id', h, true)`, which lasts only until the
transaction ends. Two things set it:

1. An `after_begin` listener on SQLAlchemy's `Session` runs at the start of
   every transaction. It uses the session's own household
   (`session.info["household_id"]`), else the `current_household` context
   variable, else nothing. Sessions marked `session.info["system"]` are
   skipped.
2. `apply_household(session, h)` sets `session.info`, the context variable
   and, when the session already has a transaction open, runs `set_config`
   in it. This matters for the request's own session: `current_user` has
   already started its transaction, so the listener ran before anyone knew
   the household.

After a commit the setting is gone, and the next transaction's
`after_begin` sets it again. Any other session the request opens, through
`get_sessionmaker()`, inherits the context variable, because a dependency
that sets it is `async` and runs in the same task as the endpoint. A sync
dependency runs in a worker thread with a copy of the context, so a value it
set would never reach the endpoint. A plain `Connection` used without a
`Session` gets no listener and no setting.

`household_session(h)` opens a session bound to one household, and
`no_household_session()` one on the app role in no household, for the tables
with no policy (the account tables, Procrastinate's). `system_session()` opens
one on the system role, marked so the listener leaves it alone; only the
worker and the CLI may, and inside the api it raises (§1.5.3, "The api and
the system role"). `household_context(h)` sets the context variable for a
block of work without opening a session, and `system_sessionmaker()` is a
factory of system sessions for code that opens its own.
`require_household()` returns the current household or raises.
`household_of(session)` names the household an app filter should use: a
`transaction_in_household` block's first, then the session's own, then the
context's, the same order the listener hands Postgres
(`tests/test_tenancy_context.py`).

**Loading a household's row by id.** Row-level security (§1.5.3) is the
floor; the app filters by household on top of it, so that a query is
isolated even on a role that bypasses the policies. `session.get(Model, id)`
loads by primary key alone, so app code loads a household's row with
`get_in_household(session, Model, id)` instead:

- It returns the row only when its `household_id` is the session's
  household (`session.info["household_id"]`, else the `current_household`
  context variable), and `None` otherwise. A route answers that `None` with
  the same 404 as an id no row has, so a caller cannot tell another
  household's row from a missing one.
- It always queries. `session.get` answers from the session's identity map
  without a query when the row is already loaded, whatever its household.
- With no household set, it raises `NoHouseholdError` rather than load
  unfiltered. A model without a `household_id` column, or with a composite
  primary key, is a programming error and raises `TypeError`.
- It takes loader `options` and `with_for_update`, as `session.get` does. It
  costs one more condition on the primary-key lookup and no extra statement.

The documents, notes and comments routers and the services behind them
(`documents_service`, `notes_service`, `comments_service`, `document_reads`)
load household rows only this way, and their lists (the document list, the
trash, a note's versions, a document's comments) carry an explicit
`household_id` condition or go through a document already loaded this way.
So do the money routers: payments and spending (charts and spend lines), the
admin currency routes, and the modules behind them (`money/payments`,
`spend_lines`, `currencies`, `structured_query`'s money total). Their reads of
the money views need no condition of their own, since the views filter by
household themselves (§1.5.3). So do the taxonomy, projects, matters and
facets routers, the admin taxonomy routes and the services behind them
(`taxonomy`, `projects`, `matters`, `filter_vocabulary`, the `facets`
package, and the sender, recipient, tag and kind lookups in
`extraction/apply.py`): every select by name, slug or key carries the
household, and every row they create names it. So do search, Ask and saved
views: `search.py` names the household in the document list and search, in
both legs of the hybrid retrieval and in its coverage counts; `api/ask.py`
loads and lists a user's threads and turns in the household worked in, and
`ask/context.py` and `ask/engine.py` read its vocabulary, documents and
citations there; `api/saved_views.py` lists, edits and numbers a user's
views per household. A thread or saved view belongs to a user in one
household, and another household's reads like an id no row has. So do the
MCP tools (`mcp_server.py`): a document by id loads through
`get_in_household`, `library_stats` counts the household's documents, and
`structured_query`'s sender, list and documents-over-time answers, behind
`money_query`, `documents_over_time` and Ask's `query_documents`, name the
household as its total does. So do held mail and
the email triage: `api/held_emails.py` and `email_ingest.py` load a held email
through `get_in_household` and list them by household, the recent skips of
`api/settings.py` name it, and the email poll, on system sessions, names the
household in every held-mail and skip-trace read and write. The jobs list
(`api/jobs.py`) reads Procrastinate's tables, which have no row-level security
at all, and filters on the household in each job's arguments, and pushes
(`notifications.py`) go only to a current member of the household. The admin taxonomy and
currency routes take their advisory locks per household, through `lock_in_household`, as
`pg_advisory_xact_lock(key, household_id)`. Code that needs the household itself, for a
list or an aggregate, reads it with `household_of(session)`, which follows the
same rule as `get_in_household` and raises `NoHouseholdError` with none.
`tests/test_household_loads_guard.py` fails on any `session.get` on a
household table in those modules. Every route that serves a household's data
now has filters of its own, so the isolation suite's `bypass` pass, where
row-level security is out of the way, ledgers nothing that row-level security
closes ([testing.md §1.5](testing.md)).

**Jobs.** A job that works on one household's data carries `household_id`
in its arguments and runs its whole body inside `household_context(h)`, so
every session it opens gets the household as a request's do. A job queued
before that argument existed reads its document's household first. The
periodic tasks work across households on system sessions. Both are in
[ingestion.md](ingestion.md), "Households in jobs", and
[jobs-and-notifications.md](jobs-and-notifications.md) §1.2.3.

**Other entry points.**

- **CLI.** Each command is one of two kinds. A command that spans every
  household runs on a system session: an engine on the system role
  (`LIBRARY_SYSTEM_DATABASE_URL`) built for that one command and disposed
  at its end, never the process-wide one, because each command runs in an
  event loop of its own. These are `user add`, `set-admin`, `passwd`,
  `disable` and `list`, the whole-corpus backfills (`backfill`,
  `backfill-embeddings`, `backfill-markdown`, `backfill-summaries`,
  `backfill-validation`, `backfill-amounts`, `sweep-matters`), the sweeps
  (`sweep-junk`, `sweep-encrypted`), the repair
  `repair-receipt-references` and `eval-extractions`. A backfill
  queues each document's job with that document's household, and a row such
  a command writes names its household: the event a sweep records takes its
  document's, and `user add` puts the new member and their recipient in
  the household it is told (one of `--new-household`, `--household-of` and
  `--household` is required). A command that acts on one household's data runs on the app
  role in the household `--household` names, default 1: `import paperless`,
  `label-archive`, `recipients`, `eval-disclosure` and `eval-recall`. An id
  that is not a household stops it before it does anything. The two eval
  commands roll everything back, and their savepoints get the household
  too, through the `after_begin` listener. `storage adopt-legacy` is an
  operator command that opens no database connection at all: it only moves
  files (§1.3.2).
- **MCP.** A middleware next to the metrics one picks each tool call's
  household and runs the call inside `household_context(h)`; every session a
  tool opens is bound to it ([mcp.md §1.4](mcp.md)).
- **Inbox folder and email.** The inbox folder files into the household
  `LIBRARY_INBOX_HOUSEHOLD_ID` names (default 1). The email poll files each
  message into the household whose plus-address it was delivered to
  (`library.email_routing`), or, while `LIBRARY_EMAIL_ADDRESS` is unset
  (deprecated), into `LIBRARY_EMAIL_HOUSEHOLD_ID`'s
  ([ingestion.md](ingestion.md), "Inbox folder" and "Email-in").

**Logs.** A filter on the root handlers adds `household=<id>` to every log
line from the api and the worker, and `household=-` when there is none.

### 1.5.3 Row-level security

Postgres row-level security is the floor under the app's own household
filters: a query that forgets its household still sees only the session's
household, because the database filters it. It reaches what no app filter
can: raw SQL, Core statements, the link tables and the money views.

**The function.** `app_household_id()` returns the session's household:

```sql
SELECT nullif(current_setting('app.household_id', true), '')::bigint
```

It is `LANGUAGE sql STABLE`, so the planner inlines it. The `nullif` matters.
After a transaction that set the household commits, the same pooled
connection reads the setting back as `''`, and `''::bigint` is an error.
With `nullif` the function returns `NULL` instead.

**The policy.** Every table in `TENANT_TABLES` (`models.py`, 35 tables) has
row-level security enabled and forced, and one policy:

```sql
CREATE POLICY household_isolation ON <table> FOR ALL
  USING (household_id = app_household_id())
  WITH CHECK (household_id = app_household_id())
```

`USING` hides other households' rows from reads, updates and deletes.
`WITH CHECK` refuses to write a row into any household but the session's.
Foreign-key checks are not filtered.

The AI spend ledger, `llm_spend` (migration 0057), has the same policy but is
not in `TENANT_TABLES`: its `household_id` has no foreign key, so its rows can
outlive the household, and is `NULL` for the evaluation commands' rows, which
only the system role writes and reads. The instance's daily budgets read
today's total across households through `llm_spend_today(surfaces)`, a
`SECURITY DEFINER` function built as `household_invite_by_token` is.

**The views.** `payment_edges`, `payments` and `spend_facts` are
`security_invoker`. A view otherwise reads its tables with its owner's rights.
The owner is the superuser `library`, so the views would return every
household's rows to the app role. Their bodies also filter every table they
read on `household_id = app_household_id()` and match `household_id` on every
join, and each ends with a `household_id` column (migration 0051,
[money-facts.md §4.4](money-facts.md)). So they answer for the session's
household on any role, the system role included, and with no household they
return no rows on any role.

**With no household.** `app_household_id()` is `NULL`, which no row's
`household_id` equals. A session on `library_app` with no household sees no
rows in any household table, and any insert there fails with `new row
violates row-level security policy`. That is an outage, not a leak, and it
is what a path that forgets its household gets: a request, job or tool call
that sets one through §1.5.2 is unaffected. A plain `Connection` used
without a `Session` has no household, so it sees nothing on the app role.

**Who is not filtered.** Superusers and `BYPASSRLS` roles. The owner
`library` runs migrations, and `library_system` runs the work that spans
households in the worker and the CLI ([deployment.md §1.1.1](deployment.md)). Procrastinate's tables
and the account tables (`users`, `sessions`, `households`,
`household_memberships`, the token and OAuth tables) have no policy.

**The boot check.** Row-level security binds nothing if the app connects as
a superuser or a `BYPASSRLS` role, and the work that spans households finds
nothing if the system role lacks `BYPASSRLS`. The api therefore refuses to
start in the first case, and the worker in either
([deployment.md §1.1.3](deployment.md)).

**Cost.** Every query on a household table carries one more condition,
`household_id = app_household_id()`. Measured on 4,000 documents in one
household, the document list, document detail and money totals cost at most
1.2 times what they did. The vector index of semantic search is still used:
the household condition sits inside its nearest-neighbour prefetch
([ask.md §1.2](ask.md)). Full-text search needs the function below.

**Full-text search.** The `@@` operator is not `LEAKPROOF`, so Postgres
will not evaluate it in an index scan ahead of the policy. A plain search
reads every row of the household and tests each one. The cost does not
grow as households are added, but it grows with the household. Measured
with `EXPLAIN (ANALYZE, BUFFERS)` on the app role, a search's count query in
a household of 2,000 documents took 6.6 ms, 6.2 ms and 6.6 ms with 8,000,
32,000 and 50,000 documents in all; in a household of 20,000 it took
139 ms. With the index it takes 0.15 ms and 0.7 ms. The first page of
results took 9.5 ms and 141 ms.

So search matches through one function, `documents_matching(query_nl,
query_en)` (migration 0054). It returns the ids of the documents, in the
household `app_household_id()` names, whose Dutch or English search vector
matches. `search.py` keeps the rest: it asks the function which documents
match, and computes rank and snippet on those rows. On the same corpus the
count takes 0.3 ms in the household of 2,000 and 1.2 ms in the one of
20,000, and the first page 3.4 ms and 5.7 ms. Its safety rests on these
points:

- It is `SECURITY DEFINER`, owned by `library_system`, which bypasses
  row-level security but is not a superuser, so its query can use the GIN
  indexes. It applies the policy's own condition, `household_id =
  app_household_id()`, on the same setting. It can return no row the policy
  would hide, and nothing with no household.
- Only `library_app` (and its owner) may call it; `EXECUTE` is revoked from
  `PUBLIC`. Its `search_path` is `pg_catalog, pg_temp`, and every object of
  the schema is named with it.
- It takes two `tsquery` values and refuses one of more than 4,000 nodes
  with `statement_too_complex` before it reads a row. Evaluating a query
  recurses once per level of its tree and stops on `stack depth limit
  exceeded`. Inside the index scan that can happen on another household's
  rows, so whether it happens could depend on what they hold. The cap keeps
  every query far below that depth.
- `pg_dump` and `pg_upgrade` keep a function's owner, grants and settings.

Two other ways were measured and rejected. Marking `ts_match_vq` (the
function behind `@@`) `LEAKPROOF` gives back the index everywhere, but it is
a promise about every query on every table that the stack-depth error does
not keep, and an attribute changed on a built-in function is not carried by
`pg_dump` or `pg_upgrade`, so a restore would silently drop it. A
`btree_gin` index on `(household_id, search_vector)` changes nothing: the
planner still will not use `@@` as an index condition, and the count stayed
at 6.3 ms.

**Invites.** An invitee is not a member of the household yet, so the
policy hides its invites from their session. The invite is found through a
second function, `household_invite_by_token(token_hash)` (migration 0055),
built like `documents_matching`: `SECURITY DEFINER`, owned by
`library_system`, executable by `library_app` only, `search_path` pinned.
It returns, for the one SHA-256 it is given, the invite's id, household,
role, expiry and whether it was accepted or withdrawn, never its email or
inviter. Holding the token is what it takes to know the digest. Opening a
system session inside a request was the other way, and was rejected: it
would put a role that sees every household into the request path.

**Operator totals.** The operator's pages list every household's AI spend
this month and every household's storage, and set one household's cap or
quota. Two more functions of the same build answer them (migration 0083):
`llm_spend_by_household(since)` returns, for each household (and `NULL`,
the evaluation commands') and surface, the calls not released, the settled
cost and the open reservations since `since`; `document_storage_by_household()`
returns each household's bytes of originals and its documents, the trash
included. Each returns a household id and sums, never a row's own columns,
and only operator routes call them (`api/households.py`,
`households/quota.py`). `tests/test_definer_lookups.py` checks their owner,
grants and search path, that their totals equal the owner's own aggregation
over rows chosen to trip a wrong sum, and that the session calling them
still sees no other household's row.

**The api and the system role.** The api never uses `library_system`
([ADR 0002](adr/0002-api-holds-no-system-role.md)). The `RefuseSystemRole`
middleware runs every request, its background tasks and the lifespan inside
`db.refusing_system_role()`, where `get_system_engine()` and
`get_system_sessionmaker()` raise `SystemRoleRefusedError` and record the
caller (`tests/test_db_roles.py`). A caller with a broad `except` could
swallow the error, so `tests/conftest.py` fails any test after which the
record is not empty, and the isolation suite checks it across the operator
pages (`tests/isolation/test_db_role.py`). What the api reads across
households goes through the functions above; what it reads in tables with no
policy (signup, the account mails, the invite mail, the job backlog count)
uses `no_household_session()`. The worker and the CLI keep the system role.

**Writing into another household.** Accepting an invite, creating a
household and adding a member write rows in a household the request is not
working in. `tenancy.transaction_in_household(session, h)` sets
`app.household_id` to `h` within the request's own transaction for the
block (and the context variable new rows take their `household_id` from),
then puts it back, so those rows commit or roll back with the request and
the policy checks each of them against `h`. The session names `h` while the
block runs, so a savepoint begun inside it is handed `h` too, not the
session's own household. A `text()` `INSERT` is not handed the context's
household the way an ORM flush or `INSERT` is, so one into a household table
names `household_id` itself; `tests/test_household_raw_inserts.py` holds
`src/` to that.

## 1.6 Module map

Where things live under `src/library/`. Packages first, then the substantial
top-level modules.

| Package | What is in it |
| --- | --- |
| `src/library/api/` | HTTP API routers, mounted under `/api` by the application factory. The admin surface is the nested `api/admin/` package. |
| `src/library/ask/` | Natural-language question answering over the archive: retrieval, the agentic tool loop, citations. |
| `src/library/auth/` | Argon2 passwords, cookie sessions, bearer API tokens, the OAuth authorization server for MCP connectors (`oauth_provider.py`, `oauth_service.py`), the in-process sliding-window rate limiter for login and the OAuth endpoints (`ratelimit.py`), and the per-account limits on uploads, notes, AI requests, new households and invite links built on it (`usage_limits.py`). |
| `src/library/charts/` | The chart engine: rules, aggregate queries, footer accounting and question drafting. |
| `src/library/demo/` | The public demo (docs/admin.md §1.1.8). `content.py`: the made-up archive as data, 24 documents, two notes and two charts. `seed.py`: renders each document as a PDF with fpdf2 and files it into an empty household without a model call, then queues thumbnails and embeddings. `accounts.py`: the throwaway demo accounts "Try the demo" makes, with their per-client limit and ceiling. `setup.py`: `library demo setup`, `seed` and `remove`: the non-login owner and the demo household with its caps. `reset.py`: the daily reset the `demo_reset` task runs: deletes every demo account, waits for the household's jobs, resets it and seeds it again. |
| `src/library/embedding/` | Local embedding (bge-m3 via a text-embeddings-inference sidecar). |
| `src/library/extraction/` | Claude metadata extraction: schema, extractor, pricing, and pipeline glue. |
| `src/library/facets/` | Facet labelling: vocabulary management and LLM-driven label proposals. |
| `src/library/accounts/` | An account's email and its passwords (docs/accounts.md). `tokens.py`: single-use, expiring tokens kept as digests. `mail.py`: the SMTP, memory and disabled transports. `templates.py`: the plain-text mails. `service.py`: verifying an email, resetting and changing a password, setting an email. `tasks.py`: the job that mints a token and mails it, and the invite mail. `limits.py`: the rate limits on the account routes. `signup.py`: public signup, its proof of work, daily limits, startup refusal and nightly purge. `cli.py`: `library user set-email`. |
| `src/library/households/` | Households and their people. `seed.py`: what a household starts with (`seed_household` gives a new one the default kinds, the shipped facet vocabulary and, given a founding member, that member's recipient, idempotently). `service.py`: creating a household, adding members, changing roles, removing and leaving, with the last-owner lock and who may manage whom. `invites.py`: invites, their tokens and accepting them. `export.py`: exporting a household into a zip file, and deleting expired exports. `erase.py`: erasing a household, resetting one, deleting an account, and the tables erasure covers (§1.3.3). `pdf_passwords.py`: each household's PDF passwords, stored encrypted and tried at ingest on its own uploads only. `email_in.py`: each household's mail-in address token and allowed senders. `quota.py`: each household's storage quota, what it holds against it, and why a new file is refused. |
| `src/library/importer/` | paperless-ngx importer: REST client, payload mapper, batch runner. |
| `src/library/llm/` | The subscription LLM backend: Claude Agent SDK adapter and OAuth credential refresh; and `metering.py`, the one place a model is called from, which reserves, settles and releases each call in the AI spend ledger against the household's monthly cap, and its daily cap when it has one. See [`llm-backends.md`](llm-backends.md). |
| `src/library/markdown/` | Vision-model page-to-markdown conversion and its storage. |
| `src/library/money/` | Payment identity: which documents describe one real-world payment (`amount_kind`, `reference`, the `payment_edges`/`payments` SQL views, and the override write path). `statistics.py` runs `ANALYZE` on the money tables after a backfill or `library import paperless`. |
| `src/library/ocr/` | Routed OCR: text-layer extraction, OCRmyPDF/Tesseract, OpenCV+RapidOCR, and the pinned RapidOCR weights (`weights.py`). |

| Module | What it does |
| --- | --- |
| `src/library/email_ingest.py` | Email-in ingestion: poll an IMAP mailbox, route each message to its household, and ingest its attachments. |
| `src/library/email_routing.py` | Which household a mailed-in message belongs to: reading the plus-address it was delivered to, and making and hashing tokens. Pure; `households/email_in.py` keeps the tokens and allowed senders in the database. |
| `src/library/models.py` | SQLAlchemy 2.0 declarative models — the data model in §1.3. |
| `src/library/schemas.py` | Pydantic request/response schemas for the HTTP API. |
| `src/library/cli.py` | The `library` administration CLI (typer): accounts, imports, sweeps. |
| `src/library/jobs.py` | Procrastinate job queue wiring and the document-processing pipeline (§1.2). |
| `src/library/taxonomy.py` | Taxonomy listing: kinds, senders, recipients, tags, with counts. |
| `src/library/mcp_server.py` | The MCP server: FastMCP tools over the archive (§1.4). |
| `src/library/notifications.py` | Pushover push notifications (per-user, opt-in). |
| `src/library/search.py` | Shared document queries: the filter conditions, full-text search and ordering behind the REST list and MCP `search_documents` (`build_document_query`), and the hybrid vector + full-text retrieval with its coverage counts behind Ask's and MCP's `semantic_search` (`hybrid_search`). |
| `src/library/inbox.py` | Inbox watcher: ingest files dropped into a watched directory. |
| `src/library/ingest.py` | Ingestion service: bytes in, `Document` row + queued job out. |
| `src/library/storage.py` | Content-addressed file storage, one root per household under `households/<h>/`: every function takes the document's `household_id`; `adopt_legacy` moves the legacy layout into household 1's root, and `check_no_legacy_files` stops startup while a file is left there (§1.3.2). |
| `src/library/documents_service.py` | The one document-metadata edit path shared by the PATCH route, Ask and MCP (`edit_document`), and the edit preview (`preview_update`), which reads the stored values back from a rolled-back dry run. |
| `src/library/document_reads.py` | The one document-read path: a document's pages and comments (`load_pages`, `load_comments`), its readable text (`document_text`: page markdown, paged and capped, else OCR text), and the list-row fields (`list_item_fields`), shared by the REST list/detail/markdown routes, Ask's and MCP's `get_document`, MCP's `search_documents`, the comments list route, the embed stage, and the document link in notifications (`document_web_url`). |
| `src/library/config.py` | Settings, loaded from the environment with the `LIBRARY_` prefix. |
| `src/library/secret_box.py` | Encrypting the secrets kept for a household (its PDF passwords and mail-in token) with the Fernet key `LIBRARY_SECRET_KEY`; a ciphertext another key made reads as absent, never as an error. |
| `src/library/tenancy.py` | The household a request or job works in: the context variable, the `after_begin` listener that hands it to Postgres, household and system session factories, the `household_id` column default and the log filter (§1.5.2). |
| `src/library/app.py` | The FastAPI app factory: routers, the SPA fallback, `/metrics`, `/healthz`, and the `/mcp` slashless rewrite, and the lifespan (telemetry, the events broker, the scheduled Claude credential check, and disposing the shared DB engine on exit). |
| `src/library/spend_lines.py` | Manual allocation of a document's amount across spend lines: the replace-whole write path behind the `spend_lines`/`line_labels` tables, whose sum against `documents.amount_total` is enforced by the deferred constraint triggers of migration 0035. |
| `src/library/structured_query.py` | Structured aggregation over extracted metadata (`sum_amount`, `distinct_senders`, `list_documents`, and `count_over_time`, documents per month, week or day) behind the `/ask` `query_documents` tool, the MCP `money_query` and `documents_over_time` tools and `GET /api/stats/documents-over-time`, which also quote its model-facing wording on sign, dedup and coverage (`SUM_AMOUNT_GUIDE`, `COVERAGE_GUIDE`); each result carries a `Coverage` object reporting what the rows leave out. `sum_amount` builds its rows from the `spend_facts` view, so an Ask money total is signed, kind-filtered and payment-deduplicated like a chart's; coverage is still counted over `documents`. |

Everything else under `src/library/` is a single-purpose helper of under ~300
lines — storage, FX, matters, projects, PDF unlock, the events broker and
similar — named plainly enough to find by filename.

**This table is gated.** `scripts/check_docs.py` fails CI when a listed path
does not exist, and when a package or a top-level module of at least
`MODULE_MAP_LINE_FLOOR` lines is missing from it. The floor is **400**, not the
~300 boundary this table actually documents: module sizes cluster tightly below
372 lines (`email_label.py` sits at 299), so a floor down there would push
modules in and out of the mandatory set on single-line edits and red CI for no
real change. 400 sits in the middle of the one wide gap in the distribution
(512 → 372) — the one near the floor; the distribution has a wider one higher
up, at 1015 → 643 — so crossing it means a module genuinely grew. Listing **more** than
the floor requires is deliberate and always allowed — an entry is never a
violation for being small.
