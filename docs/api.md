# REST API

**Status:** active. **Last updated:** 2026-12-25 (wording: the demo's "nightly reset" is now the "daily reset"). Before that, 2026-12-23 (§1.10.5: a document with no owner is told to every member; the source value `consume` is now `inbox`). Before that, 2026-12-22 (§1.10.1 and §1.10.5: `include_image` in the notification settings). Before that, 2026-12-13 (§1.4, §1.5, §1.8.3, §1.8.3.1 and §1.8.3.2: resolve one validation finding, Undo, and verify recording a resolution for every open finding). Before that, 2026-12-12 (§1.8.4, §1.8.4.1 and §1.18.5: a kind carries a `hint`, set on create and with `PATCH /api/admin/kinds/{slug}`, #307). Before that, 2026-12-07 (§1.27, new: `GET /api/stats/documents-over-time`, the documents-added series; §1.1 lists it). Earlier entries are in this file's history.
**Last verified:** 2026-12-25 — method: partial, the reset wording only, read against `jobs.py`. Before that, 2026-12-23 — method: partial, §1.10.5 read against `_document_recipients` in `notifications.py`, and the source values against `DocumentSource` in `models.py` and migration 0098. Before that, 2026-12-22 — method: partial, §1.10.5's `include_image` read against `api/settings.py` and `schemas.py`, with `tests/test_settings_api.py` passing. Before that, 2026-12-13 — method: partial, §1.4 `validation`, §1.5 revalidation, §1.8.3, §1.8.3.1 and §1.8.3.2 read against `api/documents.py`, `documents_service.py` and `extraction/validation.py`, with `tests/test_finding_resolutions.py` passing. Before that, 2026-12-12 — method: partial, §1.8.4, §1.8.4.1 and §1.18.5 read against `api/taxonomy.py` and `api/admin/taxonomy.py`, with the kind tests in `tests/test_taxonomy_api.py` and `tests/test_admin_api.py` passing. Before that, 2026-12-07 — method: partial, §1.27 read against `api/stats.py` and `schemas.py`, with `tests/test_api_stats.py` and `tests/test_route_policy.py` passing and the example body taken from a real call. The rest carries its 2026-12-04 verification forward (in this file's history).
**Covers:** src/library/api/auth.py, src/library/api/demo.py, src/library/api/households.py, src/library/api/stats.py

The REST API is a first-class product surface: everything the web app can
do is available to scripts, shortcuts, and other tools over plain HTTP.
Interactive OpenAPI documentation is served at `/docs` and `/redoc` (schema
at `/openapi.json`), to the operator only: signed out these answer `404`, and
a member gets `403`. Swagger UI has no OAuth redirect page, because the API
declares no OAuth2 scheme to try from it. Sign in to the web app first, and
the docs' requests carry that session.

All endpoints live under the `/api` prefix and exchange JSON unless noted.
Decimal money values (`amount_total`) are serialized as JSON **strings**
(e.g. `"123.45"`) to preserve precision.

**Every `/api` endpoint requires authentication** (session cookie or
bearer token — see 1.9) except those marked "no auth required" in §1.1:
login, the four anonymous email and password routes, the three signup routes,
the two demo routes and the two legal pages. `/healthz` is open (container healthcheck, no
database access). Unauthenticated requests get `401` with the generic body
`{"detail": "not authenticated"}`.

## 1.1 Endpoint summary

| Method | Path | Purpose |
|--------|------|---------|
| POST   | `/api/auth/login` | Log in; sets session + CSRF cookies (no auth required) |
| POST   | `/api/auth/logout` | Log out; revokes the session, clears cookies |
| GET    | `/api/auth/me` | The authenticated user |
| DELETE | `/api/auth/me` | Delete your own account; needs your password (§1.9.7) |
| GET    | `/api/auth/tokens` | List your API tokens (never their secrets) |
| POST   | `/api/auth/tokens` | Create an API token; secret shown **once** |
| DELETE | `/api/auth/tokens/{id}` | Revoke one of your API tokens |
| POST   | `/api/auth/password` | Change your password; signs out every other session (§1.9.8) |
| POST   | `/api/auth/verify-email` | Confirm an account's email with the token from its link (no auth required, §1.9.8) |
| POST   | `/api/auth/verify-email/resend` | Ask for another verification mail; always `202` (no auth required) |
| POST   | `/api/auth/forgot-password` | Ask for a password reset mail; always `202` (no auth required) |
| POST   | `/api/auth/reset-password` | Choose a new password with a reset link (no auth required) |
| GET    | `/api/auth/signup/config` | What the signup form needs, terms fields `null` when no terms are set up; `404` while signup is off (no auth required, §1.9.9) |
| GET    | `/api/auth/signup/challenge` | A signed proof-of-work challenge for the form (no auth required, §1.9.9) |
| POST   | `/api/auth/signup` | Create an account; always an empty `202` for a form that passes (no auth required, §1.9.9) |
| GET    | `/api/auth/demo` | `{"enabled": true}` while the public demo is on; `404` while it is off (no auth required, §1.9.10) |
| POST   | `/api/auth/demo` | Start a demo session: a new throwaway viewer of the demo household, signed in at once (no auth required, §1.9.10) |
| GET    | `/api/legal/terms` | The operator's terms of use, as Markdown (no auth required, §1.9.9) |
| GET    | `/api/legal/privacy` | The operator's privacy notice, as Markdown (no auth required, §1.9.9) |
| GET    | `/api/oauth/requests/{request_id}` | A pending MCP OAuth authorization request, for the consent page |
| POST   | `/api/oauth/requests/{request_id}/approve` | Approve it as yourself; returns the client redirect (browser session only) |
| POST   | `/api/oauth/requests/{request_id}/deny` | Deny it; returns the client redirect with `error=access_denied` (browser session only) |
| GET    | `/api/oauth/grants` | List the MCP clients connected to your account over OAuth |
| DELETE | `/api/oauth/grants/{id}` | Disconnect one; its tokens die immediately |
| POST   | `/api/auth/active-household` | Switch this browser session to another of your households (§1.26.1) |
| GET    | `/api/households` | Your households, your role in each, and which one you work in |
| POST   | `/api/households` | Create a household; you own it |
| POST   | `/api/invites/preview` | What an invite offers: the household's name and the role |
| POST   | `/api/invites/accept` | Accept an invite; you join its household |
| GET    | `/api/household` | The household you work in, and your role there |
| PATCH  | `/api/household` | Rename it (household admin) |
| GET    | `/api/household/members` | Its members and their roles (member and above) |
| PATCH  | `/api/household/members/{user_id}` | Change a member's role (household admin; §1.26.2) |
| DELETE | `/api/household/members/{user_id}` | Remove a member; their tokens there are revoked (household admin) |
| POST   | `/api/household/leave` | Leave the household you work in |
| GET    | `/api/household/invites` | Pending invites (household admin) |
| POST   | `/api/household/invites` | Invite someone; the link is shown **once** (household admin) |
| DELETE | `/api/household/invites/{id}` | Withdraw an invite (household admin) |
| DELETE | `/api/household` | Erase the household for good; type its name to confirm (owner; §1.26.5) |
| POST   | `/api/household/export` | Start an export of the household (owner; §1.26.4) |
| GET    | `/api/household/exports` | Your exports of the household (owner) |
| GET    | `/api/household/exports/{id}` | One of your exports: its state (owner) |
| GET    | `/api/household/exports/{id}/download` | Download a finished export, a zip file (owner) |
| GET    | `/api/household/ai-usage` | The household's AI spend this month, and its cap (member and above; §1.26.6) |
| GET    | `/api/household/storage` | The household's storage and its quota (member and above; §1.26.9) |
| GET    | `/api/household/pdf-passwords` | How many PDF passwords the household has (household admin; §1.26.7) |
| PUT    | `/api/household/pdf-passwords` | Replace the household's PDF passwords (household admin; §1.26.7) |
| GET    | `/api/household/email` | The household's mail-in address and allowed senders (viewer; §1.26.8) |
| POST   | `/api/household/email/rotate` | Give the household a new mail-in address (household admin; §1.26.8) |
| PUT    | `/api/household/email/senders` | Replace the household's allowed senders (household admin; §1.26.8) |
| GET    | `/api/admin/ai-usage` | Every household's AI spend this month (operator; §1.26.6) |
| PATCH  | `/api/admin/households/{id}/ai-cap` | Set a household's monthly AI cap (operator; §1.26.6) |
| GET    | `/api/admin/storage` | Every household's storage and quota (operator; §1.26.9) |
| PATCH  | `/api/admin/households/{id}/storage-quota` | Set a household's storage quota (operator; §1.26.9) |
| POST   | `/api/ask` | Ask a natural-language question; cited answer |
| GET    | `/api/ask/threads` | List your Ask conversations |
| GET    | `/api/ask/threads/{id}` | Full thread detail (all turns) |
| PATCH  | `/api/ask/threads/{id}` | Rename a conversation (`{"title": "..."}`, 1–120 chars) |
| DELETE | `/api/ask/threads/{id}` | Delete a conversation and its turns |
| POST   | `/api/documents` | Upload a file for ingestion |
| GET    | `/api/documents` | List / search documents |
| GET    | `/api/documents/{id}` | Full document detail |
| GET    | `/api/documents/{id}/markdown` | Per-page markdown rendering of a document |
| PATCH  | `/api/documents/{id}` | Edit metadata |
| DELETE | `/api/documents/{id}` | Soft-delete |
| GET    | `/api/documents/deleted` | List soft-deleted documents (Recently Deleted) |
| POST   | `/api/documents/{id}/restore` | Restore a soft-deleted document |
| DELETE | `/api/documents/{id}/permanent` | Permanently (hard) delete a soft-deleted document (household admin) |
| POST   | `/api/documents/{id}/extract` | Queue metadata re-extraction |
| POST   | `/api/documents/{id}/verify` | Mark document metadata as verified, resolving every open finding |
| POST   | `/api/documents/{id}/findings/resolve` | Resolve one validation finding |
| POST   | `/api/documents/{id}/findings/reopen` | Undo every resolution and validate again |
| GET    | `/api/documents/{id}/original` | Download the original file |
| GET    | `/api/documents/{id}/searchable.pdf` | Download the OCR searchable PDF |
| GET    | `/api/documents/{id}/thumbnail` | First-page WebP thumbnail |
| GET    | `/api/documents/{id}/comments` | List a document's comments, newest first |
| POST   | `/api/documents/{id}/comments` | Add a comment to a document |
| PATCH  | `/api/documents/{id}/comments/{cid}` | Edit a comment's body |
| DELETE | `/api/documents/{id}/comments/{cid}` | Delete a comment |
| POST   | `/api/notes` | Author a new in-app markdown note |
| PATCH  | `/api/notes/{id}` | Edit a note's title/body in place (snapshots a version) |
| GET    | `/api/notes/{id}/versions` | A note's version history (newest first) |
| POST   | `/api/notes/{id}/versions/{version_no}/restore` | Restore a note to a previous version |
| GET    | `/api/kinds` | Document kinds with counts |
| POST   | `/api/kinds` | Create a document kind (dedupes / rejects near-duplicates) |
| GET    | `/api/senders` | Senders with counts |
| PATCH  | `/api/senders/{sender_id}` | Set or clear a sender's stored chart colour |
| GET    | `/api/recipients` | Recipients with counts |
| GET    | `/api/tags` | Tags with counts |
| GET    | `/api/projects` | List projects/collections with counts |
| POST   | `/api/projects` | Create a project (member) |
| GET    | `/api/projects/{slug}` | Project detail |
| PATCH  | `/api/projects/{slug}` | Edit a project (name/description/archived) (household admin) |
| DELETE | `/api/projects/{slug}` | Delete a project (memberships cascade) (household admin) |
| GET    | `/api/matters` | List business matters with counts |
| POST   | `/api/matters` | Create a matter (member) |
| GET    | `/api/matters/{slug}` | Matter detail |
| PATCH  | `/api/matters/{slug}` | Edit a matter (name/hint/archived) (household admin) |
| DELETE | `/api/matters/{slug}` | Delete a matter (memberships cascade) (household admin) |
| GET    | `/api/facets` | The whole facet vocabulary: facets, values, aliases |
| GET    | `/api/facets/counts` | Document counts per facet value (what the empty state proposes charts from) |
| GET    | `/api/facets/label-counts` | Documents actually carrying each facet value — the number the vocabulary panel shows and `delete` enforces (§1.23.6) |
| POST   | `/api/facets` | Create a facet |
| POST   | `/api/facets/{facet_key}/values` | Add a value to a facet |
| PATCH  | `/api/facets/{facet_key}/values/{value_key}` | Edit a value's label and/or stored chart colour (household admin) |
| POST   | `/api/facets/{facet_key}/values/{value_key}/aliases` | Add an alias to a value (household admin) |
| POST   | `/api/facets/{facet_key}/values/{value_key}/merge` | Fold one value into another; `dry_run` previews without writing (household admin) |
| DELETE | `/api/facets/{facet_key}/values/{value_key}` | Delete an unused value (`409` if in use) (household admin) |
| GET    | `/api/documents/{id}/labels` | This document's facet labels |
| PUT    | `/api/documents/{id}/labels` | Set or clear facet labels (`422` on an out-of-vocabulary value) |
| GET    | `/api/facet-suggestions` | Pending values the labeller wanted but could not use |
| POST   | `/api/facet-suggestions/{id}/accept` | Create the suggested value and label the document with it |
| POST   | `/api/facet-suggestions/{id}/dismiss` | Reject a suggestion |
| GET    | `/api/documents/{id}/payment` | The payment this document belongs to, and its partner documents |
| POST   | `/api/payments/merge` | Record that two documents are one payment |
| POST   | `/api/payments/split` | Record that two documents are separate payments |
| GET    | `/api/payments/duplicates` | Groups of ≥2 documents describing one payment, largest first, capped at 100 |
| GET    | `/api/stats/documents-over-time` | Documents per month, week or day, zero-filled, with coverage (§1.27) |
| GET    | `/api/spending/{id}` | One saved spending question, by id |
| GET    | `/api/spending/{id}/footer/{bucket}` | The documents behind one footer count, paged, `limit` ≤ 100 |
| GET    | `/api/jobs` | Recent background jobs (enriched with document state); filter by `task_name`/`document_id` |
| GET    | `/api/jobs/task-names` | Distinct task names (for the task-type filter) |
| GET    | `/api/events` | Live document-pipeline events (Server-Sent Events) |
| GET    | `/api/held-emails` | The hold-for-review queue (emails the poller held instead of filing) |
| GET    | `/api/held-emails/{id}` | One held email with its full decision trace |
| POST   | `/api/held-emails/{id}/ingest` | Ingest a held email anyway (queues the override task; `202`) |
| POST   | `/api/held-emails/{id}/dismiss` | Dismiss a held email (DB-only; the message stays in the Held folder) |
| GET    | `/api/settings` | Your display preferences (dashboard fields + page-canvas tone + tile preview + action dock position) |
| PUT    | `/api/settings` | Update your dashboard fields |
| PUT    | `/api/settings/appearance` | Update your page-canvas tone, tile preview, action dock position, phone columns, and mobile hide-description flag |
| PUT    | `/api/settings/kind-colors` | Update your per-kind tile border colours |
| PUT    | `/api/settings/notifications` | Update your Pushover notifications + email forwarding addresses |
| PUT    | `/api/settings/ask-profile` | Update your "About you" notes for Ask (§1.10.11) |
| GET    | `/api/settings/email-triage` | Effective email-in triage configuration (read-only, secret-free; the allowlist count is the household's when mail is routed) |
| GET    | `/api/settings/email-triage/recent-skips` | Last 20 of the household's emails with a skipped item (read-only skip audit) |
| GET    | `/api/settings/llm-backends` | Each LLM surface's backend in this household (§1.10.8) |
| PUT    | `/api/settings/llm-backends/{surface}` | Set a surface's backend for the instance (operator; §1.10.9) |
| DELETE | `/api/settings/llm-backends/{surface}` | Drop that override (operator; §1.10.10) |
| GET    | `/api/admin/llm-backends` | The instance's LLM backends (operator; §1.10.8) |
| GET    | `/api/admin/system` | System & infra context: version, config, deployment, DB stats (operator) |
| GET    | `/api/admin/architecture` | Architecture docs as markdown (operator) |
| GET    | `/api/admin/coverage` | Latest CI-generated test coverage (operator) |
| GET    | `/api/admin/users` | List all users (operator) |
| POST   | `/api/admin/users` | Create a user (operator) |
| PATCH  | `/api/admin/users/{id}` | Make or unmake the operator, activate/deactivate a user (operator) |
| DELETE | `/api/admin/users/{id}` | Delete a user (operator) |
| POST   | `/api/admin/recipients` | Create a recipient (dedupes case-insensitively) (member) |
| PATCH  | `/api/admin/recipients/{id}` | Rename or merge a recipient (household admin) |
| DELETE | `/api/admin/recipients/{id}` | Delete a recipient, reassigning its documents (household admin) |
| POST   | `/api/admin/senders` | Create a sender (dedupes case-insensitively) (member) |
| PATCH  | `/api/admin/senders/{id}` | Rename or merge a sender (household admin) |
| DELETE | `/api/admin/senders/{id}` | Delete a sender, reassigning its documents (household admin) |
| PATCH  | `/api/admin/kinds/{slug}` | Change a kind's display name or its hint for extraction; slug is immutable (household admin) |
| DELETE | `/api/admin/kinds/{slug}` | Delete a kind, reassigning its documents (household admin) |
| GET    | `/api/admin/currencies` | Distinct currency codes with counts (household admin) |
| POST   | `/api/admin/currencies/normalize` | Rename a currency code across the household's documents (household admin) |
| GET    | `/api/admin/fx-rates` | FX rates per currency the household uses (base = USD) (viewer and above) |
| POST   | `/api/admin/fx-rates` | Seed an FX rate (live fetch or manual) (operator) |
| GET    | `/api/saved-views` | List the caller's saved views |
| POST   | `/api/saved-views` | Create a saved view |
| PATCH  | `/api/saved-views/{id}` | Rename / re-target / pin a saved view |
| DELETE | `/api/saved-views/{id}` | Delete a saved view |
| POST   | `/api/saved-views/reorder` | Reorder the caller's saved views |

The chart routes (`/api/spending` and `/api/documents/{id}/spend-lines`) are
listed in [charts.md §11](charts.md); §1.25 has two of them. Where a row
names no role, a read needs a viewer and a write a member of the household,
except: `/api/auth/*`, `/api/oauth/*`, `/api/households` and `/api/invites/*`
need only a sign-in, and so do your own preferences under `/api/settings`
(§1.10); and Ask, its threads, saved views and leaving the household take a
viewer. [admin.md §1.1.3](admin.md) lists every route's access.
Soft-deleted documents return **404** from every per-document read endpoint and
never appear in lists or search. They surface only via
`GET /api/documents/deleted` until restored (`POST /api/documents/{id}/restore`)
or purged after the retention window (see §1.6). Other error shapes: `404`
unknown document, `422` validation problem (FastAPI detail body),
`409`/`413`/`415` on upload (see [ingestion.md](ingestion.md)).

## 1.2 Upload — `POST /api/documents`

Multipart upload (`file` field). `201` with `{id, sha256, status,
duplicate}` for a new document, `200` for duplicate content (pointing at
the existing document), `409` if the content matches a soft-deleted
document, `413` over the size limit, `415` unsupported type, `403` with
`code: household_storage_full` when a new file would take the household past
its storage quota ([admin.md §1.1.7](admin.md)); nothing is stored then, and a
duplicate is never refused. The
authenticated user is recorded as the document's uploader. Full
ingestion semantics are documented in [ingestion.md](ingestion.md).
`429` over the per-account limit (§1.2.1).

### 1.2.1 Per-account limits

The routes that cost work count each request per signed-in user, and the
household ones per household too (`library.auth.usage_limits`). Over either
count the route answers `429` with `Retry-After` (seconds) and a `detail`
that says what was limited, before it does anything. A refused request is not
counted. The counts slide over the window and live in the api process, so a
restart resets them.

| Action | Routes and tools | Default per user | Default per household | Window |
| --- | --- | --- | --- | --- |
| Uploads and notes | `POST /api/documents`, `POST /api/notes`, MCP `ingest_document` and `create_note` | 300 | 600 | 1 hour |
| AI requests | `POST /api/ask`, `POST /api/spending/draft` | 60 | 150 | 1 hour |
| New households | `POST /api/households` | 5 | none | 1 day |
| Invite links | `POST /api/invites/preview` and `/accept`, together | 30 | none | 1 hour |

Each number is a setting (`LIBRARY_INGEST_PER_USER_PER_HOUR`,
`LIBRARY_INGEST_PER_HOUSEHOLD_PER_HOUR`, `LIBRARY_AI_REQUESTS_PER_USER_PER_HOUR`,
`LIBRARY_AI_REQUESTS_PER_HOUSEHOLD_PER_HOUR`,
`LIBRARY_HOUSEHOLDS_CREATED_PER_USER_PER_DAY`,
`LIBRARY_INVITE_REDEMPTIONS_PER_USER_PER_HOUR`), and `0` turns that count off.
An MCP tool over its limit fails with the same text and the wait in seconds.
This `429` carries no `code`, which tells it apart from the AI budget's
(`household_ai_budget_exhausted`, §1.11). Making invites keeps its own limits
(§1.26.3).

## 1.3 List and search — `GET /api/documents`

### 1.3.1 Query parameters

| Param | Type | Meaning |
|-------|------|---------|
| `q` | string | Full-text search, [websearch syntax](https://www.postgresql.org/docs/current/textsearch-controls.html) (quoted phrases, `OR`, `-exclusion`) |
| `kind` | string | Kind slug (e.g. `invoice`) |
| `sender_id` | int | Sender id |
| `recipient_id` | int | Recipient id |
| `tag` | string, repeatable | Tag slug; repeating the parameter ANDs them (`?tag=energie&tag=wonen` requires both) |
| `project` | string, repeatable | Project slug; repeating the parameter **ORs** them (`?project=a&project=b` returns documents in *either*) — unlike `tag`, which ANDs. A document rarely belongs to several projects, so intersection would usually return nothing |
| `matter` | string, repeatable | Business-matter slug; repeating the parameter **ORs** them (`?matter=a&matter=b` returns documents in *either*) — like `project`, and unlike `tag` which ANDs. A document belongs to any number of matters, so OR is the useful default |
| `facet` | string, repeatable | `key:value` facet-label filter (§1.23.4); repeating the parameter with different keys **ANDs** them (a document holds at most one value per facet). `422` if malformed, or if the same key is repeated with two different values |
| `language` | enum | `nld` / `eng` / `mixed` / `unknown` |
| `status` | enum | `received` / `ocr` / `extract` / `markdown` / `embed` / `indexed` / `failed` |
| `date_from`, `date_to` | date | Inclusive bounds on `document_date` |
| `review_status` | enum | `verified` / `needs_review` / `unreviewed` — filter by extraction-quality review state |
| `source` | enum | `upload` / `inbox` / `email` / `api` / `mcp` / `import` / `note` |
| `sort` | enum | `document_date` (default) / `added_date`. Field the non-search list is ordered by. **Ignored when `q` is set** — search always orders by relevance rank |
| `direction` | enum | `desc` (default) / `asc`. Direction for `sort`. Ignored when `q` is set |
| `limit` | int | Page size, default 25, max 100 |
| `offset` | int | Rows to skip, default 0 |

All filters compose (AND), including with `q`. Ordering: without `q`, results
are sorted by `sort`/`direction` (default `document_date desc`, with unknown
dates always last, then `created_at`, then `id`); `added_date` sorts by the
row's `created_at`. With `q` present, relevance rank always wins and
`sort`/`direction` are ignored.

### 1.3.2 Response

```json
{
  "items": [
    {
      "id": 12, "title": "Energierekening mei 2026", "summary": "…",
      "kind": {"slug": "invoice", "name": "Invoice"},
      "sender": {"id": 3, "name": "Eneco"},
      "recipient": {"id": 1, "name": "John"},
      "tags": [{"slug": "energie", "name": "Energie"}],
      "projects": [{"slug": "house-purchase", "name": "House purchase"}],
      "matters": [{"slug": "car-insurance", "name": "Car insurance"}],
      "document_date": "2026-05-15", "due_date": null, "expiry_date": null,
      "language": "nld",
      "status": "indexed", "review_status": "unreviewed",
      "mime_type": "application/pdf",
      "page_count": 2,
      "created_at": "2026-06-10T12:00:00Z", "updated_at": "2026-06-11T09:30:00Z",
      "has_searchable_pdf": true, "has_thumbnail": true,
      "amount_total": "123.45", "currency": "EUR", "amount_kind": "payment_due",
      "snippet": "uw <b>rekening</b> voor mei … totaal",
      "rank": 0.31
    }
  ],
  "total": 1, "limit": 25, "offset": 0
}
```

`total` is the filtered count before pagination. `snippet` and `rank` are
only present (non-null) when `q` is given. Tags, `projects`, and `matters` are
each sorted by slug; `projects`/`matters` are `[]` when the document is in no
project/matter.
`review_status` reflects extraction-quality validation: `unreviewed` (no
issues found), `needs_review` (one or more validation findings), or
`verified` (user confirmed the metadata is correct). `review_findings` is a
compact list of `{rule, field, message}` explaining *why* a row needs review —
populated only when `review_status` is `needs_review`, `[]` otherwise (the full
provenance blob stays on the detail endpoint's `validation`, §1.4). It lets the
dashboard and review queue show a short reason without a second request.
`amount_total` (JSON string, preserves decimal precision) and `currency`
(3-letter code) are `null` when not set on the document. `amount_total` is
always a magnitude; `amount_kind` says what it is (`payment_due`,
`payment_made`, `assessment`, `refund` — money back, the one kind a total
subtracts — `coverage_limit`, `balance`, `estimate`, `none`), or `null` while
undecided ([charts.md](charts.md) has how totals use it). The list item carries
all five document dates so the dashboard tiles can show any of them: the
nullable `document_date`, `due_date` and `expiry_date`, plus the always-present
`created_at` ("Date added to library") and `updated_at` ("Last edited") — see the
dashboard-field catalog in §1.10.2.

### 1.3.3 Search semantics

- Search, like the plain list, covers only the household the request works
  in (§1.9.5). The match goes through `documents_matching`, which keeps the
  full-text index in use under row-level security
  ([architecture.md §1.5.3](architecture.md)).
- A `q` that parses to more than 4,000 terms and operators (about 2,000
  words) is refused with `422` and `{"detail": "This search has too many
  terms to run: the limit is 4,000 terms and operators, about 2,000 words.
  Use fewer words or a shorter phrase."}`. The refusal comes from
  `documents_matching` before it reads a row, and only the search is rolled
  back.
- `q` is parsed with `websearch_to_tsquery` and matched against **both**
  generated tsvector columns — `search_vector_nl` (`dutch` config) and
  `search_vector_en` (`english` config), OR-combined. Stemming therefore
  works in both languages: `q=rekening` finds "rekeningen", `q=policy`
  finds "policies".
- Each vector folds in `title`, `summary`, the document body, **and `topics`**
  (the auto-extracted subject phrases, cast with `coalesce(topics::text,'')`;
  migration `0012_topics_fts`), so a document is findable by its topics even
  when the term never appears in its body. `topics` is read-only (see §1.5).
- The **body term is `coalesce(pages_markdown, ocr_text)`** — it prefers the
  vision "understood layer" (the concatenated per-page markdown, denormalized
  onto `documents.pages_markdown`) and falls back to raw `ocr_text` when a
  document has no markdown pages (migration `0025_fts_page_markdown`). This
  mirrors how semantic search and Ask read the page markdown, so a thin-OCR
  image PDF is findable by body text (an invoice number, a line item) that OCR
  never captured but vision did. Born-digital docs and notes have
  `pages_markdown == ocr_text`, and the `coalesce` indexes the body once (no
  double-count).
- The rank is `greatest(ts_rank(nl), ts_rank(en))` — the best of the two
  language interpretations — and results are ordered by it, descending.
  `ts_rank` is called with normalization bitmask `1`, so the raw rank is divided
  by `1 + log(document length)`; long documents do not out-rank short ones
  merely for containing the term more often.
- `snippet` is `ts_headline` over the same `coalesce(pages_markdown, ocr_text)`
  source, generated with whichever config produced the higher rank, capped with
  `MaxFragments=2, MaxWords=12, MinWords=4, ShortWord=2,
  FragmentDelimiter=" … "` and the **default `<b>`/`</b>` markers**, so an
  image-PDF snippet shows real body text rather than the thin letterhead.

> **Rendering snippets safely.** The snippet source (page markdown or raw OCR)
> is NOT HTML-escaped by the server; a document could contain literal
> HTML. Clients must render the snippet as plain text and handle the
> `<b>`…`</b>` markers deliberately (e.g. escape everything, then convert
> the known markers back to highlighting). Never inject a snippet into the
> DOM as HTML.

## 1.4 Detail — `GET /api/documents/{id}`

Everything in the list item (which already carries `document_date`, `due_date`,
`expiry_date`, `created_at` and `updated_at` — see §1.3.2), plus:

- `ocr_text`, `ocr_confidence`
- `source`, `original_filename`, `sha256`
- `extraction` — the provenance block written by Claude extraction
  (`prompt_version`, `model`, `confidence`, token/cost accounting,
  `fields_set`, …), or `null` if extraction has not run. This is a
  deliberate subset: the raw `extra` JSONB column is not exposed
  wholesale.
- `validation` — the latest deterministic-validation run:
  `{prompt_version, findings: [{rule, field, severity, message}, …],
  resolved: [{rule, field, value, resolved_at, resolved_by}, …],
  validated_at}`. `findings` holds the **open** findings, an empty list when
  none fire. `resolved` holds the findings a person accepted as they are
  (§1.8.3.1): `value` is the field's value when resolved, as a string (money
  with two decimals, dates ISO), `null` for a document-level finding;
  `resolved_by` is the user id. A resolved finding is left out of
  `findings`. `resolved` is absent from a run older than resolutions. `null`
  if validation has not run yet. See [ingestion.md](ingestion.md)
  "Extraction quality" for the rule table.
- `user_edited_fields` — fields locked by user edits (see 1.5)
- `events` — the full ingestion audit trail, oldest first:
  `[{event, detail, created_at}, …]`
- `comments` — the document's comments, **newest first**:
  `[{id, document_id, author_id, body, created_at}, …]` (the same `CommentOut`
  shape as §1.19). A comment is a distinct concept from a note (§1.17): it is
  user-authored dated text attached to *this* document, not a document of its
  own, and it is separately indexed for `/ask` (§1.19).
- `deleted_at` — when the document was soft-deleted, or `null` if live.
  Non-`null` only when fetched with `?include_deleted=true` (below).

**`?include_deleted=true`.** By default this endpoint `404`s a soft-deleted
document, the invariant every list/search path relies on. Passing
`include_deleted=true` returns the document instead (with `deleted_at` set),
so the Recently-Deleted view can open a trashed document read-only. The default
is `false`; only the detail view opts in. The same flag is accepted by
`…/markdown`, `…/original`, `…/searchable.pdf`, and `…/thumbnail`, so the
read-only trash view can render a deleted document's text, preview, and
downloads instead of 404ing them.

### 1.4.1 Per-page markdown — `GET /api/documents/{id}/markdown`

The document's per-page markdown rendering, assembled from the stored
`document_pages` rows and ordered by page number:

```json
{"page_count": 2, "pages": [{"page_number": 1, "markdown": "# Invoice…"},
                            {"page_number": 2, "markdown": "…"}]}
```

`page_count` is the length of `pages`. A document with no stored pages
returns `{"page_count": 0, "pages": []}` (still `200`). Unknown or
soft-deleted documents return `404` — unless `?include_deleted=true` is passed
(see §1.4), which renders a soft-deleted document's text for the read-only
Recently-Deleted detail view.

## 1.5 Edit metadata — `PATCH /api/documents/{id}`

JSON body; only the fields present in the body change. Editable fields:

| Body field | Notes |
|------------|-------|
| `title`, `summary` | `null` clears |
| `document_date`, `due_date`, `expiry_date` | ISO dates, `null` clears |
| `kind_slug` | Must be an existing kind slug (`422` otherwise); `null` clears the kind |
| `sender` | Sender **name**; upserted case-insensitively (same rule extraction uses); `null` clears |
| `recipient` | Recipient **name**; upserted case-insensitively — a manual edit always creates the recipient if new (extraction only creates from a **high-confidence** document-stated name, see ingestion.md); `null` clears |
| `tags` | **Full replacement** list of slugs, each at most 64 characters (`422` otherwise); unknown slugs are created; `[]` clears; `null` is rejected |
| `projects` | **Full replacement** list of project slugs *or names*; unknown identifiers are upserted (a name becomes a new project, slugified); `[]` clears membership; `null` is rejected. Also appends a `project_changed` ingestion event |
| `matters` | **Full replacement** list of matter slugs *or names*; unknown identifiers are upserted (a name becomes a new matter, slugified); `[]` clears membership; `null` is rejected. Also appends a `matter_changed` ingestion event; the edit locks `matters` in `extra["user_edited_fields"]`, so the auto-classifier ([ingestion.md](ingestion.md), "Matter classification") never overwrites a hand-curated matter set |
| `language` | `nld` / `eng` / `mixed` / `unknown`; `null` rejected |
| `amount_total` | Decimal as string or number; `null` clears |
| `currency` | 3-letter code, normalized to upper case; `null` clears |

Every edited field is appended to `extra["user_edited_fields"]` (mapped to
storage names: `kind_slug`→`kind_id`, `sender`→`sender_id`,
`recipient`→`recipient_id`). Re-extraction
honours this list and never overwrites user-edited fields. An
ingestion event `user_edited` is recorded with detail
`{"fields": [...], "edited_by": "user", "user_id": <id>}` — the changed field
names, the surface, and the id of the signed-in user who made the edit (it
appears in the detail's `events`). Events recorded before attribution existed
carry no `user_id` key. Returns the updated document detail.

**Errors.** `404` unknown or deleted document; `422` with a plain-string
`detail` for an unknown `kind_slug` (`unknown kind slug: '<slug>'`) or `null`
on `tags`/`projects`/`matters` (`<field> cannot be null; send [] to clear
them`) or `language` (`language cannot be null`); `400` when the new
`amount_total` would orphan the document's allocated spend lines
([charts.md](charts.md) §10.1). A refused edit writes nothing.

This route delegates the whole edit — apply, revalidate (below), commit
through the allocation guard, and re-embed when the sender, kind, title or
date changed — to **`edit_document`** (`src/library/documents_service.py`)
with `edited_by="user"`. The Ask agent's `update_document_metadata` write tool
calls the same function with `edited_by="ask"` and the asking user's id (see
[ask.md §1.8](ask.md)), so both surfaces apply edits, record provenance, and
lock fields against re-extraction identically. The service raises
`DocumentEditError` / `AllocationError`; this route turns them into the `422` /
`400` above.

**Revalidation on save.** After applying an edit, both this route **and** the
Ask agent's write tool re-run the deterministic validation rules
(`documents_service.revalidate_after_edit`) and rewrite `extra["validation"]` +
`review_status` in the same transaction, so a correction *clears its own warning
immediately*: fix an implausible
`document_date` and save, and the `date_plausibility` finding is gone from the
returned detail and the document drops off `needs_review`. Findings you can't fix
by editing (e.g. `ocr_confidence_gate`) remain until resolved or the document is
verified (§1.8.3). A resolution survives an edit to another field; an edit to
the resolved field's value drops it, and the finding opens again. Status policy: any remaining finding → `needs_review`; no
findings → the document stays `verified` if a human already verified it (an edit
never silently un-verifies), otherwise `unreviewed`.

> **`topics` is read-only.** The auto-extracted `topics` list is **not** in this
> body (it was removed from `DocumentUpdate` and the detail editor). It still
> appears on every list/detail response (and the MCP document summary) and is
> now indexed for full-text search (§1.3.3), but it is owned by extraction, not
> the user. `tags` remains the curated, editable cross-document filter facet.

## 1.6 Delete, restore, and purge — the soft-delete lifecycle

**Delete — `DELETE /api/documents/{id}`.** Soft delete: sets `deleted_at`,
records a `deleted` ingestion event, returns `204`. The document then 404s on
every read endpoint and disappears from every list and search; its file and row
are kept. Re-uploading identical content returns `409` (see ingestion.md) — a
soft-deleted document is restored, not re-uploaded. Notes are documents
(`source = note`), so they follow the same path.

**Recently Deleted — `GET /api/documents/deleted`.** Paginated
(`limit` ≤ 100, `offset`) list of soft-deleted documents, newest-deleted first.
Each item is a normal list item plus `deleted_at`, `purge_at`, and
`days_remaining` (whole days until purge, floored at 0). The response also
carries `retention_days`, the configured window. This is the one endpoint that
*inverts* the `deleted_at IS NULL` predicate.

**Restore — `POST /api/documents/{id}/restore`.** Clears `deleted_at`, records a
`restored` event, and returns the document detail. `404` unless the document
exists and is *currently* soft-deleted (restoring a live document is an error).
Restore never collides with a re-upload, because `sha256` is unique within a
household and uploads of content the household holds soft-deleted are refused
with `409`.

**Permanent delete — `DELETE /api/documents/{id}/permanent`.** Hard-deletes a
document that is already in the trash on demand — the manual equivalent of the
daily purge, for emptying Recently Deleted without waiting out the retention
window. Removes the row (chunks, comments, pages, events, note versions, and
tag/project links cascade), commits, then unlinks the on-disk original and
derived artifacts under the document's own household's root, so another
household holding the same bytes keeps its copy (row committed gone *before*
files are unlinked, so a failed unlink leaves at worst a reclaimable orphan
file). Returns `204`. `404` unless the
document exists and is *currently* soft-deleted — you must soft-delete first, so
this can never one-step nuke a live document (the same guard as restore).
Needs an admin or owner of the household (§1.9.6); deleting to the trash and
restoring need a member.

**Purge.** A daily worker task (`purge_deleted_documents`) hard-deletes documents
whose `deleted_at` is older than `LIBRARY_DELETED_RETENTION_DAYS` (default 30):
it removes the row (chunks, comments, pages, events, note versions, and
tag/project links cascade) and unlinks the on-disk original and derived
artifacts — the same row-then-files ordering as the on-demand endpoint above. It
is gated by `LIBRARY_DELETED_PURGE_ENABLED` (default on) — turn it off to keep the
Recently-Deleted area indefinitely restorable. See
[jobs-and-notifications.md](jobs-and-notifications.md).

## 1.7 File downloads

- `GET /api/documents/{id}/original` — streams the stored original with
  its real `Content-Type` and a `Content-Disposition: attachment` header
  carrying the original filename.
- `GET /api/documents/{id}/searchable.pdf` — the OCR-produced searchable
  PDF (`application/pdf`); `404` if the document has none (text-layer
  PDFs, photos, and plain text don't produce one).

Both endpoints take `?disposition=inline|attachment` (default
`attachment`; anything else is a `422`). `inline` keeps the filename in
the header but lets the browser render the file instead of downloading
it — the detail page's previews depend on this: the image preview
renders inline in an `<img>`, and the PDF preview (rendered to canvas by
pdf.js in `DocumentPdfPreview.vue`) plus its "Open in new tab" link fetch
the inline URL, because an attachment response shows nothing inline and
triggers a download instead.
- `GET /api/documents/{id}/thumbnail` — first-page thumbnail,
  `image/webp`, ~480 px wide. Generated by a background job after OCR;
  `404` until it exists (and always for plain-text documents).
  `has_thumbnail` in list/detail responses reflects file existence.

## 1.8 Jobs — `GET /api/jobs`

Most recent document-processing work (newest first) from the Procrastinate
queue, enriched with each document's pipeline state. `limit` 1–500, default 50.

**The household's jobs only.** Procrastinate's tables have no row-level
security, so the route filters on the household each job names in its
arguments. A document job queued before jobs carried a household counts as its
document's household's. System tasks, which name no household and no
document, are listed only for the operator (`users.is_admin`); for anyone else
`include_system` and a system task filter add nothing.

**One row per document.** A document spawns several jobs (`process_document`,
`generate_thumbnail`, and the per-document backfill tasks); the endpoint
collapses them to a single row — the document's **most recent** job — so the
same document isn't repeated. `id` / `task_name` / `status` / `started_at` /
`finished_at` are that latest job's; `document_*` / `cost_usd` / `error` are
document-level. `started_at` / `finished_at` come from Procrastinate's
`procrastinate_events` table (the job's last `started` and last terminal event),
so the UI can show a timestamp and compute a run duration.

By default, document-less system/periodic jobs (the scheduled email poll) are
omitted when they succeeded — they fire constantly and would bury document work
— except a household's export and erasure (`library.jobs.export_household`,
`library.jobs.erase_household`), which stay in the default view, and any that
**failed or are still running** are kept, so a broken poller
stays visible. Pass `include_system=true` to list them too (still one row per
document; system jobs are not deduplicated, having no document to group by).

**Filters.**

- `task_name=<fully-qualified name>` — restrict to a single task type (e.g.
  `library.jobs.poll_email_inbox`). A task filter implies system rows are shown,
  so it overrides the hide-succeeded-system-tasks default.
- `document_id=<id>` — **history mode**: returns *every* job for that one
  document (uncollapsed), newest first, so a document's full processing history
  can be traced. The per-document collapse and the hide-system default do not
  apply in this mode. Another household's document gives `[]`, exactly as an
  id no document has.

Each row:

```jsonc
{
  "id": 123,
  "status": "doing",            // Procrastinate status: todo|doing|succeeded|failed|…
  "task_name": "library.jobs.process_document",
  "attempts": 0,
  "scheduled_at": "2026-06-23T10:00:00Z",
  "started_at": "2026-06-23T10:00:01Z",  // last `started` event, else null
  "finished_at": "2026-06-23T10:00:04Z", // last succeeded/failed/aborted event, else null
  "document_id": 42,            // null for document-less jobs (e.g. email poll)
  "active": true,               // status is todo or doing
  "document_title": "Energierekening",  // null if no/deleted document
  "document_status": "ocr",     // current pipeline stage, or terminal indexed/failed
  "error": "ocr exploded",      // latest `failed` event detail, else null
  "cost_usd": 0.0123,           // extraction cost from document provenance, else null
  "tokens": 1500                // extraction input+output tokens, else null
}
```

The `document_*` / `error` / `cost_usd` / `tokens` fields are `null` for jobs
without a document or whose document has been deleted. For a live feed of state
changes, use `GET /api/events` (§1.8.5) rather than polling this endpoint.

## 1.8.1 Job task names — `GET /api/jobs/task-names`

A plain JSON array of the distinct `task_name` values among the jobs the
household's list can show (§1.8), ordered alphabetically — e.g. `["library.jobs.poll_email_inbox",
"library.jobs.process_document", …]`. Used to populate the Jobs view's
task-type filter dropdown without the client inferring the set from a partial
result window.

## 1.8.2 Re-extraction — `POST /api/documents/{id}/extract`

Queues the metadata-extraction task for one document and returns
**`202`** with `{"queued": true, "job_id": <procrastinate job id>}` —
the work happens in the background worker. Works on documents in any
state (including already `indexed`); the run honours
`extra["user_edited_fields"]` (user edits are never overwritten) and
never removes tags. `404` for unknown or deleted documents. Track the
outcome via the document's `extraction` provenance block and
`extraction_*` audit events (GET detail, 1.4) or `GET /api/jobs`.
Extraction can also be *skipped* (disabled, missing API key, daily
budget reached) — that is recorded as an `extraction_skipped` event,
not an error.

## 1.8.3 Mark verified — `POST /api/documents/{id}/verify`

Sets `review_status = verified`, records a resolution (§1.8.3.1) for every
open finding, and records a `review_verified` ingestion event. Returns the
updated document detail (`200`). `404` for unknown or deleted documents.
Auth + CSRF apply. The resolutions keep a later edit to another field from
flagging the same findings again.

Use this after reviewing a document's metadata in the detail view and
confirming it is correct. The `review_status` can return to `needs_review`
if extraction is re-run and new findings are produced, or if a later **edit**
introduces a finding (a save that produces no findings keeps `verified` — see
the revalidation-on-save note in §1.5).

### 1.8.3.1 Resolve one finding — `POST /api/documents/{id}/findings/resolve`

Body `{"rule": "amount_grounding", "field": "amount_total"}`: the pair as
`validation.findings` lists it, `field` `null` for a document-level finding.
Both keys are required and any other key is a `422`.

Records a resolution in `validation.resolved` and a `finding_resolved` event
(`{rule, field}`), then sets `review_status`: `needs_review` while other
findings stay open, `verified` once none do. Returns the document detail
(`200`).

| Status | When |
|---|---|
| `200` | Resolved; or the finding was already resolved, and nothing changed; or the stored `validation.findings` lists it but it no longer fires (a finding an earlier run stored), when revalidating drops it and the status follows from what is left, with no resolution to record. |
| `404` | Unknown or deleted document (`document not found`), or the finding neither fires on the document now nor is listed (`finding not open`). |
| `422` | Body missing `rule` or `field`, or carrying another key. |

A resolution holds while its finding fires on the value it was resolved at.
Every revalidation (an edit, re-extraction, repair, `library
backfill-validation`) drops a resolution whose field changed, and the finding
opens again; changing the value back does not restore it.

### 1.8.3.2 Undo — `POST /api/documents/{id}/findings/reopen`

Clears `validation.resolved`, validates again, and records a
`review_reopened` event (`{}`). `review_status` becomes `needs_review` when
any finding fires, else `unreviewed`. Returns the document detail (`200`);
`404` for unknown or deleted documents.

## 1.8.4 Taxonomy — `GET /api/kinds`, `/api/senders`, `/api/recipients`, `/api/tags`

Plain JSON arrays for filter options and edit forms; the same data the
MCP `list_*` tools return (one shared service, `library.taxonomy`).
Counts exclude soft-deleted documents; zero-count entries are included.

- `GET /api/kinds` → `[{slug, name, document_count, hint}, …]`, ordered by
  slug. The household's seeded set, less any it deleted, plus any kinds created
  via `POST /api/kinds`. `hint` is the household's note on what belongs under
  the kind, or `null`; extraction reads it ([ingestion.md](ingestion.md), "A
  household's own kinds").
- `GET /api/senders` → `[{id, name, document_count, colour}, …]`, ordered by
  name. `colour` is a stored six-digit `#rrggbb` override for this sender as a
  chart split value, or `null` if the client should derive a palette slot from
  `id` (spec §2.5).
- `GET /api/recipients` → `[{id, name, document_count}, …]`, ordered by
  name.
- `GET /api/tags` → `[{slug, name, document_count}, …]`, ordered by
  name.

### 1.8.4.0 Edit a sender's colour — `PATCH /api/senders/{sender_id}`

The only sender edit exposed here; a sender's name is derived from ingested
documents and renaming one is a taxonomy operation with its own merge
semantics (`PATCH /api/admin/senders/{id}`, household admin, §1.18.4). Body
`{"colour": "#rrggbb"}` or `{"colour": null}`; an absent `colour` leaves it
untouched. `404` unknown sender; `422` a `colour` that is not a six-digit hex.
Returns the sender as `GET /api/senders` would: `{id, name, document_count,
colour}`.

### 1.8.4.1 Create a kind — `POST /api/kinds`

Adds a new document kind so users aren't limited to the seeded set (e.g.
a `quote` kind alongside `invoice`/`receipt`). Available to any member of
the household (not a viewer), mirroring how senders/recipients/tags are
created inline through a document edit.

- **Body.** `{"name": "Quote"}` — the human display name (1–255 chars).
  Optional `"hint"` (300 characters at most): what belongs under the kind and
  what does not, for extraction to read. It is stored as one line, and a blank
  hint is stored as none. An unknown field is refused with `422`.
- **Returns** `{slug, name, hint}`. A kind that already exists keeps the hint
  it has.
- **Slug.** Derived from the name (`slugify`: lowercased, non-alphanumeric
  runs → hyphens), so `"Bank statement"` → slug `bank-statement`.
- **Casing.** The stored display name is standardised to sentence case
  (first letter upper, rest lower, internal whitespace collapsed) to match
  the seeded names — `"BANK STATEMENT"` → `"Bank statement"`.
- **Exact dedupe.** A name/slug that matches an existing kind
  case- and whitespace-insensitively returns that kind with **`200`**
  (no duplicate row created).
- **Near-duplicate guard.** A name within a small edit distance of an
  existing kind (e.g. `"Quotes"` vs `"Quote"`) is refused with **`409`**;
  the flat body carries `detail`, `existing_slug`, and `existing_name` so
  the client can point the user at the existing kind.
- **Success.** A genuinely new kind is created and returned as
  `{slug, name, hint}` with **`201`**.

## 1.8.5 Live job events (SSE) — `GET /api/events`

A [Server-Sent Events](https://developer.mozilla.org/en-US/docs/Web/API/Server-sent_events)
stream of document-pipeline state changes, used by the web app to drive the
navbar running-jobs indicator, toasts, the live Jobs view, and the live status
badges on the document list and detail pages — all without polling. (Each event
also bumps the jobs Pinia store's `lastEvent`, which those views watch to
refetch or patch themselves; document-less system tasks emit no SSE event, so the
Jobs view polls for them while "Show system tasks" is on.)

- **Transport.** The worker emits a Postgres `NOTIFY` on the `library_doc_events`
  channel each time a document changes pipeline stage (`status_changed`) or fails
  (`failed`). The api process runs a single process-wide events broker
  (`library.events_broker`) that holds *one* `LISTEN` connection for its whole
  lifetime and hands each notification, in-process, to every connected client
  of the household the notification names; this endpoint just drains a
  per-client queue. SSE Postgres usage is therefore
  capped at one connection per process, not one per open tab. The request's
  own session, which signed it in, is closed before the stream starts, so an
  open tab holds no transaction; until #287 it held one, with its locks on
  `users`, `sessions` and `households`, for as long as the tab stayed open. The worker→api hop
  crosses processes via Postgres itself, so both must point at the same database
  (they do in the standard compose deployment).
- **Auth.** Same session cookie as the rest of `/api` (§1.9). A GET is CSRF-safe,
  so a browser `EventSource` — which cannot send headers — authenticates with the
  cookie alone. Unauthenticated requests get `401` before the stream opens.
- **Households.** A stream carries the events of the household its request
  works in, and nothing of another's. It keeps that household until it closes:
  a member who switches household gets the new one's events on the next
  connect. Every 30 s the stream checks its user is still a member of the
  household and ends when not. A user holds at most 5 streams; opening a
  sixth ends that user's oldest. A notification that names no household is
  dropped (see [jobs-and-notifications.md](jobs-and-notifications.md) §1.2.4).
- **Wire format.** Named SSE events:
  - `event: document` — `data` is JSON
    `{document_id, household_id, event, status, title}`,
    where `status` is the stage the document just entered. A document enters at
    `received`, so the stages actually emitted are `ocr`→`extract`→`markdown`→
    `embed`→`indexed`, plus `failed` on a terminal error.
  - keep-alive comments every ~15 s so idle connections and proxies don't time
    out. The response sets `X-Accel-Buffering: no` to disable proxy buffering.
- **Lifecycle.** The browser's `EventSource` reconnects automatically; on
  disconnect the server drops only that client's in-process queue — the shared
  `LISTEN` connection lives on for the other clients. Events are not replayed on
  reconnect — fetch `GET /api/jobs` for the current snapshot.

## 1.9 Authentication

Two interchangeable credentials, checked by a single dependency on every
`/api` route:

1. **Browser session cookie** — set by `POST /api/auth/login`.
2. **Bearer API token** — `Authorization: Bearer library_…`, for scripts,
   shortcuts, and the MCP server.

When an `Authorization: Bearer` header is present it is authoritative: the
token is validated and cookies are ignored.

**Authorization is by household role.** Each request works in one household
(§1.9.5), and what it may do there depends on the caller's role in it:
`viewer`, `member`, `admin` or `owner`. A few routes belong to the operator,
who runs the instance, instead. One table says what each route needs
([admin.md §1.1.3](admin.md)); the refusals are in §1.9.6. Within a household
there is no per-user resource ownership: a member can change any of the
household's documents, notes, comments, tags and projects. Endpoints do not
check the caller against a resource's creator, and `uploader_id`/`author_id`
are provenance, not access control. Ask conversations, saved views and
exports are the exception: each belongs to its user. §1.9.5 lists what is
per user, per household and per instance.

Passwords are hashed with **Argon2id** (pwdlib). A new password must be 15
to 64 characters long, with no rules about which characters it contains. It
must not be one of 10,000 common passwords bundled with the app, or two of
them joined together, and it must not appear in the Have I Been Pwned breach
corpus. The breach check sends only the first five characters of the
password's SHA-1 hash, with response padding, and gives up after 2 seconds;
when the service cannot be reached it logs a warning and lets the password
through. `LIBRARY_PASSWORD_BREACH_CHECK=false` turns it off. `POST
/api/admin/users` refuses a password that fails with a `422` whose `detail`
says why. The CLI prints the same reason as a warning and saves the password
anyway, because the operator at the host has the last word.

The operator manages accounts from the host with the bundled CLI, or with
`POST /api/admin/users` (§1.18). Public signup (§1.9.9) is built and off by
default (`LIBRARY_SIGNUP_ENABLED=false`), and it is off in production:

```console
library user add anna --display-name "Anna" --household 1   # prompts for password
library user passwd anna                       # also revokes sessions, tokens, connected apps, known devices
library user set-email anna anna@example.com   # queues a verification mail; --verified skips it
library user disable anna                      # also revokes sessions, tokens, connected apps, known devices
library user list
```

An account's email, its verification and the password routes are in §1.9.8
and [accounts.md](accounts.md).

### 1.9.1 Sessions — `POST /api/auth/login`

JSON body `{"username": "...", "password": "..."}`. `username` also takes the
account's email, compared without case, once that email is verified
(§1.9.8). On success, `200` with
the user (the shape of `GET /api/auth/me`, below) and two cookies:

| Cookie | Flags | Purpose |
|--------|-------|---------|
| `library_session` | `HttpOnly; Secure; SameSite=Lax; Path=/` | Opaque 256-bit session token; only its SHA-256 hash is stored server-side |
| `library_csrftoken` | `Secure; SameSite=Lax; Path=/` (readable by JS) | CSRF double-submit value |
| `library_device` | `HttpOnly; Secure; SameSite=Lax; Path=/api/auth` | Marks this browser as a **known device** of the user who signed in (see the lockout below). Opaque 256-bit token, stored hashed in `user_devices`; renewed on every successful login, trusted for 365 days after the last one, and kept on logout |

Wrong username, wrong password, and disabled accounts all return the same
generic `401` (`{"detail": "invalid credentials"}`) — no account
enumeration. An unknown username or a disabled account still runs one
password verification, against a dummy hash, so the response takes as long
as a wrong password does. The `Secure` flag follows the
`LIBRARY_COOKIE_SECURE` setting (default `true`; set `false` only for
plain-HTTP dev).

**Rate limit and lockout.** Only *failed* attempts count, in any 15
minutes, and which counter they go to depends on the browser:

- **A known device** (it holds a valid `library_device` cookie issued to
  that same username): 5 failures for that username on that device.
- **Any other browser or script:** 5 failures per username (case-folded),
  shared by every unknown device, and 20 failures per client.

A failure counts against the account the name resolves to: typing its
verified email instead of its username spends the same budget, on a known
device and elsewhere.

So a stranger who keeps failing against someone's username locks out only
unknown devices: the owner signs in as usual from a browser they have
signed in on before. This follows OWASP's device-cookie pattern. A browser
that has never signed in since this was introduced is an unknown device
until its next successful login.

Past a limit the endpoint answers `429` with a `Retry-After` header
(seconds) and a `detail` such as `"Too many failed sign-in attempts. Try
again in 15 minutes, or sign in from a device you have signed in on
before."` *before* checking credentials, so even the right password is
refused until the window slides, and the response is identical whether or
not the username exists. Each attempt is counted as it starts (before the
password is verified) and uncounted if it succeeds, so a burst of
simultaneous requests gets no more checks than the limit, and a finished
successful login leaves no trace; it does not reset anything either.

The client is the socket peer. The header named by
`LIBRARY_TRUSTED_CLIENT_IP_HEADER` replaces it only when the peer is inside
`LIBRARY_TRUSTED_PROXY_CIDRS`, so a caller that reaches the app directly
cannot choose its own key (see `docs/deployment.md` §1.5.1). The counters
live in the single API process's memory and reset on restart.

Sessions live in Postgres and expire after `LIBRARY_SESSION_TTL_DAYS`
(default 30) of inactivity, with **sliding expiry**: any authenticated use
pushes the expiry forward (the refresh is write-throttled to at most once
per ~5 minutes). However active, a session ends
`LIBRARY_SESSION_ABSOLUTE_DAYS` (default 90) after it was created, and the
user signs in again. `POST /api/auth/logout` deletes the session row — the
cookie is dead server-side immediately — and clears the session and CSRF
cookies.

`GET /api/auth/me` returns the authenticated user (either credential):

```json
{
  "id": 7,
  "username": "anna",
  "display_name": "Anna",
  "is_operator": false,
  "is_admin": false,
  "active_household": {"id": 1, "name": "Household", "role": "member"},
  "preferences": {"...": "..."},
  "email": "anna@example.com",
  "email_verified": true,
  "is_demo": false
}
```

- `is_operator`: whether the user runs the instance ([admin.md §1.1.1](admin.md)).
  `is_admin` carries the same value under its old name and goes away in a
  later release; read `is_operator`.
- `active_household`: the household this request works in (§1.9.5), with its
  name and the user's `role` there (`owner`, `admin`, `member` or `viewer`).
  `null` when there is none to work in: the user belongs to no household, or
  to several and this session or token has not chosen one. `/api/auth/me`
  still answers `200` then.
- `email`: the account's own address, or `null` when it has none.
  `email_verified` says whether that address is confirmed, and is `false`
  when there is none. No route shows one member's address to another.
- `is_demo`: whether this is a throwaway account of the public demo. Such an
  account is refused some routes (§1.9.6), so the web app hides them.

The login response (`POST /api/auth/login`) returns the same shape, for the
new session. `preferences` is the resolved
preference set (defaults filled; see §1.10) — all nine keys:
`dashboard_fields`, `background_tone`, `tile_preview`, `dock_position`,
`phone_columns`, `hide_summary_mobile`, `kind_colors`, `notifications`,
`ask_profile`.

### 1.9.2 CSRF (cookie requests only)

State-changing requests (`POST`/`PATCH`/`PUT`/`DELETE`) authenticated by
the **session cookie** must echo the CSRF cookie in a header:

```
X-CSRF-Token: <value of the library_csrftoken cookie>
```

Missing or mismatched header → `403`. Exempt: `GET`/`HEAD`/`OPTIONS`,
requests carrying an `Authorization: Bearer` header, and
`POST /api/auth/login` itself.

### 1.9.3 API tokens

`POST /api/auth/tokens` with `{"name": "ios-shortcut"}` returns `201`:

```json
{"id": 4, "name": "ios-shortcut", "token": "library_3q2…", "created_at": "…", "household_id": 1}
```

The token is tied to the household the request works in (§1.9.5): a browser
session's chosen household, or the user's only one. It reads and writes
only that household, on the REST API and over MCP. Creating one needs a
household, so it answers the `403` and `409` of §1.9.5 when there is none to
use.

**The `token` secret is shown exactly once.** Only its SHA-256 hash is
stored; it cannot be retrieved again — lose it, revoke it, make a new one.
`GET /api/auth/tokens` lists your tokens, in every household, as
`[{id, name, created_at, last_used_at, revoked_at, household_id}, …]` (never secrets;
`last_used_at` updates are throttled to ~5-minute granularity).
`DELETE /api/auth/tokens/{id}` revokes the token (sets `revoked_at`;
takes effect immediately) and returns `204`; tokens belonging to other
users `404`. Tokens do not expire — revocation is the lifecycle.

Usage:

```console
curl -H "Authorization: Bearer library_3q2…" \
  "https://library.example.org/api/documents?q=rekening"

curl -H "Authorization: Bearer library_3q2…" \
  -F "file=@scan.pdf" https://library.example.org/api/documents
```

Bearer requests are CSRF-exempt (the header cannot be set cross-site).
Revoked or unknown tokens, and tokens of disabled users, get `401`.

### 1.9.4 OAuth consent and connected apps — `/api/oauth`

When `LIBRARY_PUBLIC_BASE_URL` is set, the MCP server is also an OAuth
authorization server for clients such as claude.ai, ChatGPT and Claude
Code ([mcp.md §1.2, §1.5](mcp.md)). A client's `/mcp/authorize` sends the
browser to `/oauth/consent?request=<request_id>`; these endpoints are what
that page and Settings → **Connected apps** use (what the user sees:
[mcp.md §1.2](mcp.md)). When OAuth is off, **every
route here answers `404`** (`{"detail": "OAuth is not enabled"}`) to an
authenticated caller. Like the rest of `/api`, anonymous requests get `401`
first.

| Method | Path | Success | Errors |
|--------|------|---------|--------|
| GET | `/api/oauth/requests/{request_id}` | `200` `{client_id, client_name, redirect_uri, redirect_host, scopes, expires_at, expired, households}` | `404` unknown, already answered, cleaned up, or no binding cookie for it |
| POST | `/api/oauth/requests/{request_id}/approve` | `200` `{redirect_to}` | `403` bearer-token request, missing CSRF header, or a household the user is not in (or none at all); `404` as above; `410` expired; `422` no household chosen by a user in several |
| POST | `/api/oauth/requests/{request_id}/deny` | `200` `{redirect_to}` | `403`, `404` as above |
| GET | `/api/oauth/grants` | `200` `[{id, client_id, client_name, created_at, last_used_at, household_id}, …]`, newest first | — |
| DELETE | `/api/oauth/grants/{id}` | `204` | `404` unknown, already revoked, or another user's (indistinguishable) |

- **Request id.** The `request` query value of the consent URL: an opaque
  secret, valid for 10 minutes and single-use — approving or denying
  consumes it, atomically: of two concurrent approvals one gets the
  redirect and the other `404`.
- **Binding cookie.** The three request routes also need the cookie
  `/mcp/authorize` set on the browser that started the flow,
  `library_oauth_request_<16 hex>` (`HttpOnly`, `SameSite=Lax`, `Path=/`,
  10 minutes). The SPA sends it automatically; it cannot read it. Without
  it — a consent link opened in another browser, or forwarded to another
  person — every request route answers the same `404` as an unknown
  request, `{"detail": "unknown or already answered authorization
  request, or one started in another browser; start connecting again
  from the app that sent you here"}`, and the request stays pending for
  the browser that has the cookie. A successful approve or deny clears
  the cookie (`Set-Cookie` with `Max-Age=0`).
- **`expired`.** An expired request still reads `200` with
  `expired: true`, so the page can explain; approving it answers `410`
  (`{"detail": "this authorization request expired; start connecting
  again from the app that sent you here"}`) and consumes it. Denying an
  expired request still returns the `access_denied` redirect, so the
  client gets an answer.
- **`client_name`** is whatever the client registered (may be `null`);
  `redirect_host` is the host of `redirect_uri`, the one thing on the page
  a user can check against the app they started from (`claude.ai`,
  `chatgpt.com`, `localhost` for Claude Code). `scopes` is `["library"]`
  or `[]`; both mean full access as the approving user.
- **`households`** lists the households the signed-in user belongs to, as
  `[{id, name}, …]` in id order, for the page to name the one the app will
  work in or to offer a choice.
- **Choosing the household.** Approve takes an optional JSON body,
  `{"household_id": 2}`; any other field is a `422`. The connection, and
  every token issued under it, works in that household only
  ([mcp.md §1.4](mcp.md)). Without a body the user's only household is
  used. These refusals leave the request pending, so the page can ask again:
  - a household the user is not a member of: `403` `{"detail": "You can't
    connect this app to that household: your account is not a member of
    it. Choose one of your own households and approve again."}`;
  - a user in no household: `403` `{"detail": "You can't connect this app:
    your account is not a member of any household, so there is no library
    for it to use. Ask whoever runs this Library to add you to a
    household."}`;
  - a user in several households and no `household_id`: `422` `{"detail":
    "Choose which household to connect this app to: your account belongs
    to several, and an app works in one of them."}`.
- **Approve and deny are browser-only.** Both refuse any request carrying
  `Authorization: Bearer` with `403`, even a valid `library_…` token, and
  need the session cookie plus `X-CSRF-Token` (§1.9.2). A script cannot
  approve on a user's behalf.
- **`redirect_to`.** Send the browser there (`window.location.assign`).
  Approve: the client's redirect URI with `code`, `state` (when the client
  sent one) and `iss` (RFC 9207, the issuer `https://<host>/mcp`). Deny:
  the same URI with `error=access_denied`, `state` and `iss`.
- **Grants.** Approving creates (or reuses) one grant per user and
  client, tied to the household chosen (`household_id`; `null` only for a
  grant made before households, which is tied at its first use,
  [mcp.md §1.4](mcp.md)). Approving the same client again for another
  household moves the grant there and revokes every access and refresh token
  issued under it before, at once; for the same household those tokens keep
  working. Deleting a grant revokes it and every access and refresh token
  under it at once; the client has to be approved again to reconnect.
  Only live grants are listed. The `GET` and `DELETE` grant routes accept
  either credential, like `/api/auth/tokens`.

### 1.9.5 Household

Every `/api` route except `/api/auth/*`, `/api/oauth/*`, `/api/households`,
`/api/invites/*` and the routes that need no sign-in works in one household,
chosen after authentication (the operator's routes work in one when there is
one, §1.9.6). Your own preferences (`GET`/`PUT /api/settings` and the `PUT`
routes under it for appearance, kind colours, notifications and the Ask
profile) are not among them: they are yours, not a household's, so a user in
no household, or in several with none chosen, still reads and saves them. The
household settings beside them (the email triage reads, the LLM backends)
work in one. The household is chosen this way:

- a browser session uses the household it has selected, when the user is
  still a member of it, and otherwise the user's only household;
- an API token bound to a household uses that one, and is refused if the
  user is no longer a member of it. A token with no household (one made
  before tokens were tied to households) is tied to the user's only
  household the first time it is used, and keeps it from then on; for a
  user in several households it stays untied and is refused.

A browser session chooses with `POST /api/auth/active-household` (§1.26.1);
an API token cannot switch. A successful JSON response carries its id in the `X-Library-Household`
header. Errors, files and event streams do not.

Two errors, both with a `detail` that says what to do:

- `403` when the user belongs to no household: `{"detail": "You are not a
  member of any household, so there is no library to show. Ask whoever runs
  this Library to add you to a household."}`. The same status refuses an API
  token whose household the user has left: `{"detail": "This API token was
  issued for a household you are no longer a member of. Create a new token
  in a household you belong to."}`.
- `409` when the user belongs to several households and this session has not
  chosen one: `{"detail": "You belong to several households and this
  session has not chosen one. Choose a household, then try again."}`. For an
  API token tied to no household the `409` says what to do instead:
  `{"detail": "This API token is not tied to a household and you belong to
  several, so Library cannot tell which one to use. Create a new token while
  working in the household you want."}`.

`/api/auth/*` keeps working in both cases, so the user can still see who
they are and sign out; only creating an API token (§1.9.3) needs a
household.

**A write from a page that shows another household.** A browser session
works in one household, so when one tab switches it, another tab still
shows the old one, and that tab's next write would land in the new
household. The web app names the household a page shows on each write:

- Request header `X-Library-Expected-Household: <id>` on a `POST`, `PUT`,
  `PATCH` or `DELETE`. When it is not the id of the household the request
  works in, the request is refused before any work with `409`:
  `{"code": "household_changed", "detail": "Library refused this change: it
  came from a page that shows another household, and this session has
  switched household since that page loaded. Nothing was changed. Reload the
  page to see the household you work in now, then try again."}`, and
  `X-Library-Household` names the household the session works in now. The
  web app reloads on that `code`.
- Without the header nothing is checked. Any other value than the id, as
  digits, counts as another household, an empty value included: a client
  that does not yet know its household omits the header rather than send it
  empty.
- Reads are not checked. A request with an `Authorization: Bearer` token
  ignores the header, since a token is bound to one household that no tab
  can switch.
- It applies on every route that works in a household, the operator's
  included when the operator works in one (§1.9.6), and comes before the role
  check, so a stale page is told to reload rather than refused for its role.
  `POST /api/auth/tokens` is one of them, since it binds the new token to the
  household the session works in. Switching (`POST /api/auth/active-household`)
  and the other routes without a household are never refused for it.

A household that is being erased (§1.26.5) is no longer one the user
belongs to, from the moment an owner asks: it leaves `GET /api/households`,
a session working in it falls back as if the user had left it, switching to
it is refused (`403`), and a token bound to it gets the `403` above.

**What belongs to whom.** A user's state is the same in every household they
belong to, unless the table ties it to one household. Each household has its
own household state, and row-level security keeps it there (the tables in
`TENANT_TABLES`, `models.py`). Instance state is one for all.

| State | Scope | Where it lives |
|-------|-------|----------------|
| Account: username, display name, email, password | user | `users` |
| The operator flag | user; acts on the instance | `users.is_admin` |
| Preferences: dashboard fields, appearance, kind colours (keyed by kind slug), notifications and forwarding addresses, Ask "About you" | user | `users.preferences` (§1.10) |
| Sessions, and the household each one works in | user | `sessions`, `sessions.active_household_id` |
| Known devices for the login lockout | user | `user_devices` |
| API tokens | user, each bound to one household | `api_tokens.household_id` |
| MCP connections (OAuth grants and their tokens) | user, each bound to one household | `oauth_grants.household_id` |
| Membership and role | user in one household | `household_memberships` |
| Ask conversations, saved views | user, within one household | `ask_threads`, `saved_views` |
| Exports | the exporting owner, within one household | `household_exports` |
| Documents, notes and their versions, pages, comments, payment overrides, spend lines | household | `documents` and the tables beside it |
| Vocabulary: kinds, senders, recipients, tags, projects, matters, facets and their values | household | one table each |
| Saved spending questions | household | `charts` |
| Held mail and email skip traces | household | `held_emails`, `email_selection_traces` |
| Mail-in address and allowed senders | household | `household_email_tokens`, `household_email_senders` |
| PDF passwords | household | `household_pdf_passwords` |
| Invites | household | `household_invites` |
| AI spend, the monthly AI cap, whether Ask may use the subscription | household | `llm_spend`, `households.monthly_ai_cap_usd`, `households.allow_subscription` |
| Storage quota | household | `households.storage_quota_bytes`, `households.document_quota` |
| Jobs | the household a job names; system tasks the instance's | Procrastinate's `args->>'household_id'` (§1.8) |
| Per-account limits | counted per user and per household | the api process's memory (§1.2.1) |
| LLM backend per surface | instance | `instance_settings` (§1.10.8) |
| FX rates | instance | `fx_rates` (§1.18.7) |
| Email triage settings, default AI cap, default quotas, the limits' sizes | instance | environment (`config.py`) |

### 1.9.6 Roles and their refusals

Which role each route needs is one table, `auth/route_policy.py`, listed in
[admin.md §1.1.3](admin.md). After authentication and the CSRF check, every
`/api` request is checked against it; a route missing from the table is
refused. The household is chosen first (§1.9.5), so its `403` and `409` come
before any role check. Each refusal is a `403` whose `detail` names the
request (the route's summary, in quotes), why, and who can do it:

- a household role too low, for example a member deleting a document for good:
  `{"detail": "Library refused \"Permanently delete a soft-deleted document\":
  in this household that needs the admin role or higher, and yours is member.
  Ask an owner or admin of this household to do it, or to give you that
  role."}`. A viewer's refusal adds `, which can read the household's
  documents but not change them` after `yours is viewer`.
- not the operator, for example a household owner listing the accounts:
  `{"detail": "Library refused \"List users\": it belongs to whoever runs
  this Library (the operator), not to a household, and your account is not
  the operator's. Ask whoever runs this Library to do it."}`
- a route the table does not list: `{"detail": "Library refused GET
  /api/...: the route has no access rule, so it is refused until it gets one.
  This is a fault in Library; tell whoever runs it."}`
- a demo account (`is_demo` on `GET /api/auth/me`) on a route refused to
  demo accounts: `{"detail": "Not available in the demo."}`, before the role
  is checked. The routes are listed in [admin.md §1.1.3](admin.md): owning or
  joining a household, API tokens and OAuth approval, the password,
  notification settings, the instance's email-triage and LLM-backend
  settings, and the mail-in address. `/mcp` refuses a demo account's token
  with the same text as a tool error.

The operator flag is not a household role: an operator who is a member of a
household is refused that household's admin routes, and an operator who
belongs to no household gets §1.9.5's `403` on every household route. The
operator's own routes need no household: an operator in none reaches them,
and sees no household's rows there (the system page counts no documents,
for instance). An operator who is in a household works in it there too.

### 1.9.7 Deleting your own account — `DELETE /api/auth/me`

Body `{"password": "<your password>"}`: the password is asked again, so a
browser left signed in cannot delete its owner. Any signed-in caller, with a
session or a token.

| Status | When |
|--------|------|
| `204` | Deleted. The session and CSRF cookies are cleared. |
| `403` | The password is wrong: `{"detail": "That is not your password, so your account was not deleted."}` |
| `409` | You are the only owner of a household that has other members, named in `detail`: make one of them an owner, or remove them, first. Also when you are the last active operator: make someone else the operator first. |
| `422` | No body, or a field it does not know. |

What goes and what stays is in [admin.md §1.1.5](admin.md): each household
where you are the only member is erased (§1.26.5), your Ask conversations,
saved views, exports, sessions, tokens, MCP connections and memberships go
everywhere, and in the households that remain your documents, notes and
comments stay with no author.

### 1.9.8 Email and password — `/api/auth/verify-email`, `/verify-email/resend`, `/forgot-password`, `/reset-password`, `/password`

The design (tokens, mail, what an observer learns) is in
[accounts.md](accounts.md). Every body refuses a field it does not know
(`422`). The four anonymous routes need no sign-in and no CSRF header, and
each limits each client: over the limit, `429` with `Retry-After`.

**`POST /api/auth/verify-email`** — body `{"token": "<from the link>"}` (1 to
128 characters), plus `"password"` for an account from signup. Confirms the
address the token was mailed to. Signs no one in. An account from signup also
gets its household here (§1.9.9).

| Status | When |
|--------|------|
| `204` | Verified. |
| `400` | The link was used, has expired, was copied in part, or the account's email changed since: `{"detail": "This link does not work any more: …"}` |
| `403` | An account from signup, and the password is missing or wrong: `{"detail": "Enter the password chosen at signup to confirm this address."}`. The link still works. |
| `429` | More than 20 in 15 minutes from this client, or 5 wrong passwords in an hour on this link. |

**`POST /api/auth/verify-email/resend`** — body `{"email": "..."}`. Always an
empty `202` for a well-formed address; a mail goes only to an active account
whose address is still unverified, at most 3 an hour per address. `422` with
`{"detail": "That does not look like an email address."}` otherwise; `429`
past 5 an hour from this client.

**`POST /api/auth/forgot-password`** — body `{"email": "..."}`. Always an
empty `202` for a well-formed address; a reset mail goes only to an active
account whose address is verified, at most 3 an hour per address. `422` and
`429` as for resend.

**`POST /api/auth/reset-password`** — body `{"token": "...", "password": "..."}`.

| Status | When |
|--------|------|
| `204` | The password is set. Every session, API token and connected app of the account is revoked, and its login lockouts are lifted. Sign in again. |
| `400` | The link does not work, as for verify-email. Checked before the password. |
| `422` | The password fails the policy (§1.9): `detail` says why. The link still works. |
| `429` | More than 20 in 15 minutes from this client. |

**`POST /api/auth/password`** — body `{"current_password": "...",
"new_password": "..."}`. A browser session only, with its CSRF header.

| Status | When |
|--------|------|
| `204` | Changed. This session stays signed in; every other session, API token and connected app is revoked. |
| `403` | The current password is wrong (`"That is not the current password, so it was not changed."`), or the request used an API token. |
| `422` | The new password fails the policy: `detail` says why. |
| `429` | 5 wrong current passwords in 15 minutes on this account. |

### 1.9.9 Signup and the legal pages — `/api/auth/signup`, `/signup/config`, `/signup/challenge`, `/api/legal/terms`, `/api/legal/privacy`

The design (proof of work, limits, replacement, the purge) is in
[accounts.md §1.7](accounts.md). None of these routes needs a sign-in or a
CSRF header. While `LIBRARY_SIGNUP_ENABLED` is off, the three signup routes
answer `404 {"detail": "Not Found"}` to any request, and the legal pages
still work.

**`GET /api/auth/signup/config`** —

```json
{"terms_version": "2026-12", "terms_url": "/api/legal/terms", "privacy_url": "/api/legal/privacy", "password_min_length": 15, "password_max_length": 64}
```

With no terms set up (none of the three legal settings; [accounts.md
§1.8](accounts.md)), `terms_version`, `terms_url` and `privacy_url` are all
`null` and the form asks for no acceptance.

**`GET /api/auth/signup/challenge`** — an ALTCHA challenge with
`Cache-Control: no-store`: `{"algorithm", "challenge", "maxNumber", "salt",
"signature"}`, the shape the ALTCHA widget's `challengeurl` takes. Valid for
10 minutes. `429` past 30 in 15 minutes from this client.

**`POST /api/auth/signup`** — body `{"email", "password", "display_name",
"accept_terms": true, "terms_version", "altcha"}`, where `altcha` is the
widget's solved payload. An unknown field gets `422`. With no terms set up,
`accept_terms` and `terms_version` may be left out; sent anyway, they are
ignored and the account records no version.

| Status | When |
|--------|------|
| `202` | Empty. The same for every address: a new one gets an account and a verification mail, one with an account gets a mail saying so, and one with a pending signup is replaced by this one. |
| `400` | The proof of work is missing, not signed by this server, expired, or already used. |
| `422` | Not an email address, no name, with terms set up `accept_terms` not `true` or a `terms_version` that is not the current one, or a password that fails the policy (§1.9): `detail` says which. |
| `429` | More than 10 an hour from this client, or a daily limit (per client, per email domain, in all): `Retry-After`. The challenge is spent all the same. |

Then the account signs in to nothing until its email is verified:
`POST /api/auth/login` with the right password answers `403` with
`{"detail": "Confirm your email address first: …"}`, with a wrong one the
usual `401`. The link in the mail leads to the web app's `/verify-email`,
which posts the token with the signup's password (§1.9.8); that creates the
account's household, and sign-in works from then on, by email or by name.

**`GET /api/legal/terms`**, **`GET /api/legal/privacy`** — `200
{"version": "2026-12", "markdown": "# Terms\n…"}`, the operator's text and
the version a signup accepts. `404` until the operator sets the page's file
and `LIBRARY_SIGNUP_TERMS_VERSION`.

### 1.9.10 The demo login — `/api/auth/demo`

"Try the demo" on the sign-in page. Neither route needs a sign-in or a CSRF
header. Both answer `404 {"detail": "Not Found"}` while
`LIBRARY_DEMO_ENABLED` is off (its default), and while there is no demo
household (`households.is_demo`, made by `library demo setup`) or it is being
erased. The settings are in [deployment.md §1.5.7](deployment.md).

**`GET /api/auth/demo`** — `200 {"enabled": true}` while the demo is on. The
web app shows the button only after a `200`. A full demo still answers `200`.

**`POST /api/auth/demo`** — no body. Makes a new account and signs this
client in as it:

- username `demo-` and 16 random hex characters, display name `Demo
  visitor`, no email, and no password anyone knows, so it signs in only
  through the session this route sets;
- `is_demo: true`, so the gate refuses it the routes in §1.9.6, and the
  daily reset deletes it;
- a `viewer` of the demo household, its only household, so every request it
  makes works there.

| Status | When |
|--------|------|
| `200` | The account was made. The body is the shape of `GET /api/auth/me` (§1.9.1) with `"is_demo": true`, `"email": null` and `"active_household": {"id": …, "name": …, "role": "viewer"}`. Sets `library_session` and `library_csrftoken` as login does; no `library_device`. |
| `403` | `POST` only: the browser marked the request cross-site (`Sec-Fetch-Site: cross-site`), so a form on another site cannot replace a signed-in member's session with a demo one: `{"detail": "Start the demo from Library's own sign-in page."}`. Checked before anything is counted or written. |
| `404` | The demo is off, or has no demo household. |
| `429` | More than `LIBRARY_DEMO_LOGINS_PER_CLIENT_PER_HOUR` (default 10) demo sessions from this client in the last hour: `{"detail": "Too many demo sessions were started from your network in the last hour. Try again in 37 minutes."}` with `Retry-After` in seconds. The client is found as for login (§1.9.1). |
| `503` | The demo already holds `LIBRARY_DEMO_MAX_ACCOUNTS` (default 300) live demo accounts: `{"detail": "The demo is full. Try again tomorrow."}`. |

Both limits are checked before anything is written, the per-client one
first, so a refused request makes no account. A `429` is not counted again,
so retrying does not stretch the wait; a `503` still counts against the
client. The ceiling counts every account with
`is_demo`, under a lock, so visitors arriving at once cannot pass it
together.

## 1.10 Settings — `GET /api/settings`, `PUT /api/settings`, `PUT /api/settings/appearance`, `PUT /api/settings/kind-colors`, `PUT /api/settings/notifications`, `GET /api/settings/email-triage`, `GET /api/settings/email-triage/recent-skips`, `GET /api/settings/llm-backends`, `GET /api/admin/llm-backends`, `PUT`/`DELETE /api/settings/llm-backends/{surface}`, `PUT /api/settings/ask-profile`

Per-user preferences: which metadata fields appear on the dashboard tiles, the
page-canvas tone behind them, how each tile previews the document's first page,
where the document-detail page's floating action dock sits on screen, the
per-kind tile border colours, Pushover notification settings (incl.
email forwarding addresses) and the Ask "About you" notes. They are the user's
own and the same in every household; the table in §1.9.5 says what is per
user, per household and per instance. The preference routes need no household
(§1.9.5): a user in none, or in several with none chosen, reads and saves
them. The email triage reads and the LLM backend routes work in a household,
so there a user in none gets §1.9.5's `403`. Auth and CSRF rules are
identical to the rest of `/api` (§1.9). All preferences live in one JSONB
`preferences` blob on the user row; writes are split per concern (fields vs
appearance vs kind-colours vs notifications vs Ask profile) so each Settings
tab saves independently, and every write preserves the sibling keys.

The section also covers two reads that are not preferences: the email triage
configuration, whose allowlist is the household's (§1.10.6), and the LLM
backends, which the operator sets for the instance (§1.10.8).

### 1.10.1 `GET /api/settings`

Returns the resolved preference set for the authenticated user. If the
user has never saved preferences, the **default set** is returned (no
`404` or empty body).

```json
{"dashboard_fields": ["kind", "sender", "tags", "date", "language", "status"], "background_tone": "neutral", "tile_preview": "full_width", "dock_position": "top-right", "phone_columns": 2, "hide_summary_mobile": false, "kind_colors": {}, "notifications": {"enabled": false, "pushover_app_token_set": false, "pushover_user_key_set": false, "pushover_device": null, "events": [], "include_image": false, "email_forward_addresses": []}, "ask_profile": ""}
```

### 1.10.2 `PUT /api/settings`

Body: `{"dashboard_fields": [...]}`. Persists the list and returns the
**full** resolved preference set (same shape as GET, incl. `background_tone`).
Auth + CSRF apply.

**Valid field keys** (the 12 selectable fields):

| Key | What it controls on the tile |
|-----|-------------------------------|
| `kind` | Document type tag (blue) |
| `sender` | Correspondent name |
| `tags` | Document tags row (capped at 4 + "+N" overflow) |
| `date` | Date on document (the document's own date; value kept as `date` for back-compat) |
| `due_date` | Due date, prefixed "Due" (invoice/payment due) |
| `expiry_date` | Expiry date, prefixed "Expires" (validity end) |
| `added_date` | Date added to library (`created_at`), prefixed "Added" |
| `last_edited` | Last edited (`updated_at`), prefixed "Edited" |
| `language` | Language tag (grey) |
| `status` | Status tag (red/yellow; only shown when non-indexed) |
| `amount` | Financial total (`amount_total` + `currency`, formatted) |
| `file_type` | Derived file type label (PDF / Image / Text / File) |

The five date keys mirror the detail-page hero's five document dates. Only `date`
is on by default; the others are opt-in. The list response (`GET /api/documents`)
returns `document_date`, `due_date`, `expiry_date`, `created_at` and `updated_at`
on every item so the tiles can render whichever the user enabled.

**Default set** (what new users see): `kind`, `sender`, `tags`, `date`,
`language`, `status`.

**Tolerant validation.** Unknown keys in `dashboard_fields` are silently
dropped — the server returns `200` with the cleaned set, never `422`.
Duplicates are also removed. This means a hand-edited database row or a
client sending a renamed field key can never break the dashboard.

**Explicit empty list** is honoured: `{"dashboard_fields": []}` is valid
and results in tiles showing only the title and thumbnail. The absent-key
rule applies only on read (`GET` / login / `GET /api/auth/me`): if the
`dashboard_fields` key is missing from the stored blob, defaults are
filled in; if the key is present but the list is empty, the empty list
is returned as-is.

### 1.10.3 `PUT /api/settings/appearance`

Body: `{"background_tone": "<tone>", "tile_preview": "<mode>", "dock_position":
"<position>", "phone_columns": <1|2|3>, "hide_summary_mobile": <bool>}`.
Persists the appearance settings and returns the full resolved preference set
(same shape as GET). Auth + CSRF apply. The tone applies to the light-mode page
background only — dark mode keeps its `gray-900` canvas.

**Valid tones:** `neutral` (default — `gray-200`), `light` (`gray-100`,
the original airier canvas), `soft`, `slate`, `sand`, `mist`. The token is
a name, not a colour: the frontend (`assets/main.css`) owns the actual hex
for each tone, so the palette can be retuned without a schema or data
migration.

**Valid tile previews:** `full_width` (default — the first-page thumbnail
fills the tile width, top-aligned, lower part of the page cropped) and
`whole_page` (the entire first page shown letterboxed inside the tile). The
token names a render mode; the frontend owns the CSS object-fit for each.

**Valid dock positions:** `top-left`, `top-middle`, `top-right` (default),
`bottom-left`, `bottom-right` — where the document-detail page's floating
**action dock** ([frontend.md §1.5, DocumentDetailView component
structure](frontend.md)) sits once it appears. Like `background_tone`, the
token is a name, not a coordinate: the frontend owns the actual CSS placement
(and the header-clearance offset for the `top-*` positions) for each, so the
layout can be retuned without a schema or data migration.

**Phone columns.** `phone_columns` (`1`, `2`, or `3`; default `2`) sets how
many dashboard tile columns render on phone-width screens (`< 641px`); the
frontend owns the CSS. **Hide description on mobile.** `hide_summary_mobile`
(bool; default `false`) hides each dashboard tile's description on phones when
`true`; larger screens always show it.

**Tolerant validation.** An unknown tone resolves to `neutral`, an unknown
tile preview to `full_width`, an unknown dock position to `top-right`, an
out-of-range `phone_columns` to `2`, and a non-bool `hide_summary_mobile` to
`false` — `200` with the default, never `422` — matching `dashboard_fields`.
`tile_preview`, `dock_position`, `phone_columns`, and `hide_summary_mobile` are
all optional in the body (defaulting to `full_width`, `top-right`, `2`, and
`false` respectively), so a client sending only `background_tone` still
succeeds. On read, absent keys resolve to their defaults.

### 1.10.4 `PUT /api/settings/kind-colors`

Body: `{"kind_colors": {"<slug>": "#rrggbb", ...}}`. Replaces the per-kind tile
**border colours** and returns the full resolved preference set (same shape as
GET). Auth + CSRF apply. The map is a **sparse set of overrides**: a kind absent
from the map falls back to the frontend's built-in default palette, and an empty
map (`{}`) resets every kind to its default.

**Hex, not a token.** Unlike `background_tone`, the value is a literal `#rrggbb`
hex, because the Settings colour picker offers an arbitrary colour rather than a
fixed palette. The *defaults* still live frontend-side (`api/settings.ts`
`DEFAULT_KIND_COLORS`), so the built-in palette can be retuned without a data
migration; only user overrides are persisted here.

**Tolerant validation.** Entries whose value isn't a 6-digit `#rrggbb` hex (or
whose key is empty) are silently dropped — `200` with the cleaned map, never
`422` — and the map is capped at 64 entries. Hex is normalised to lower-case.
On read, an absent `kind_colors` key resolves to `{}`.

### 1.10.5 `PUT /api/settings/notifications`

Per-user Pushover push notifications and the email addresses you forward
documents from. Auth + CSRF apply. Returns the full resolved preference set
(same shape as GET).

**Notification model.** Each user supplies their **own** Pushover application
token and user key (register a free app at pushover.net). Notifications go to
the document's **owner** (`uploader_id`), or to every member of its household
when it has none, as a scan from the inbox folder usually does. On completion the worker sends a single
push (the `needs_review` message when the document was flagged and the recipient
subscribed, otherwise `document_success`); a failure sends `processing_error`;
and an ingest-time `duplicate` sends from the ingest path — each only if the
recipient subscribed to that event. See
[jobs-and-notifications.md](jobs-and-notifications.md) §1.5 for the full rule.
Only a member of the document's household is told: an owner who has left
it hears nothing more of its documents.

**Request body:**

```json
{
  "enabled": true,
  "pushover_app_token": "axxxxxxxxxxxxxxxxxxxxxxxxxxxxx",
  "pushover_user_key": "uxxxxxxxxxxxxxxxxxxxxxxxxxxxxx",
  "pushover_device": "iphone",
  "events": ["document_success", "processing_error"],
  "include_image": true,
  "email_forward_addresses": ["me@example.com"]
}
```

**Event keys:** `document_success`, `processing_error`, `needs_review`,
`duplicate`, `email_held` (an inbound email was held for review instead of
filed — see [ingestion.md](ingestion.md), "Held for review"). New users start
with **none** selected (opt-in). Unknown keys are dropped (`200`, never `422`).

**Secrets are write-only.** The read model returns booleans
`pushover_app_token_set` / `pushover_user_key_set` and the non-secret
`pushover_device` / `events` / `include_image` / `email_forward_addresses` — never the raw token
or key. On write, an **omitted or blank** `pushover_app_token` /
`pushover_user_key` keeps the stored value unchanged, so saving only `events`
never wipes credentials.

**Validation on save.** When `enabled` is `true`, both credentials must be
present (`422` otherwise) and are verified against Pushover's `users/validate`
endpoint; a typo returns `422` with the Pushover error in `detail` rather than
silently dropping every future push. When `enabled` is `false`, no Pushover call
is made.

**`include_image`** attaches a picture of the first page to document pushes.
Default `false`; leaving it out of a write turns it off (see
[jobs-and-notifications.md](jobs-and-notifications.md) §1.5.3).

**`email_forward_addresses`** are lowercased, de-duplicated, and trimmed.
Email-in attributes an incoming message to the member of the household it is
filed in whose list contains the sender's address (see
[ingestion.md](ingestion.md), "Email-in"). They only attribute: they never let
a sender past the household's allowlist (§1.26.8).

The GET / login / `/api/auth/me` read model embeds a `notifications` object,
e.g. `{"enabled": false, "pushover_app_token_set": false,
"pushover_user_key_set": false, "pushover_device": null, "events": [],
"include_image": false, "email_forward_addresses": []}`.

### 1.10.6 `GET /api/settings/email-triage`

The **effective email-in triage configuration** — instance-wide apart from
the allowlist (below), and **read-only**; it backs the Settings → Email triage tab so the
hold/label pipeline's logic is visible rather than hidden. Computed from the
live environment on every request. The semantics of each gate live in
[ingestion.md](ingestion.md) ("Email item selection", "Held for review");
changing any value is environment-only (server `.env` + worker restart — see
[runbooks/email-triage.md](runbooks/email-triage.md)).

```json
{
  "email_in_configured": true,
  "poll_minutes": 10,
  "held_folder": "Library/Held",
  "processed_folder": "Library/Processed",
  "hold": {"enabled": true, "below_substance": true, "unknown_senders": true},
  "allowlist": {"configured": true, "count": 2},
  "noise_filter": {"enabled": true, "tiny_image_max_bytes": 4096, "tiny_image_max_edge_px": 64, "decoration_max_bytes": 65536, "decoration_max_edge_px": 384},
  "label": {"enabled": true, "active": true, "model": "claude-haiku-4-5", "daily_budget_usd": 2.0, "body_snippet_chars": 1000, "prompt_version": "email-label-v2"},
  "body_substance": {"min_words": 40, "min_chars": 240},
  "imap_timeout_seconds": 60.0
}
```

**Secret-free by construction.** Never the IMAP credentials or host (only the
`email_in_configured` boolean), never the Anthropic key (only `label.active` =
enabled **and** a key is present, so the UI can distinguish "disabled by flag"
from "no API key"), and never the allowlisted addresses (only
`allowlist.count` — any member of the household, a viewer included, can read
this endpoint). With `LIBRARY_EMAIL_ADDRESS` set, `allowlist` counts the
household worked in's own list and its members' verified account emails, not
viewers' (with `LIBRARY_EMAIL_ALLOWED_SENDERS` added in household
`LIBRARY_EMAIL_HOUSEHOLD_ID` alone): `configured` is always `true`, because the
list is always in force,
and a `count` of 0 lets no one in. Without it, `allowlist` reports the
instance-wide `LIBRARY_EMAIL_ALLOWED_SENDERS`, and `configured: false` means
any sender is accepted.
`body_substance` reports the module constants in `email_ingest`
(`BODY_MIN_WORDS` / `BODY_MIN_CHARS`) — fixed in code, not configuration.
`prompt_version` is `email_label.PROMPT_VERSION`. The `noise_filter` object
carries both threshold families: the tiny-image ones
(`LIBRARY_EMAIL_FILTER_TINY_IMAGE_*`) and the decoration-signal ceilings
(`decoration_max_bytes` / `decoration_max_edge_px` ←
`LIBRARY_EMAIL_FILTER_DECORATION_*`; a decoration skip needs ≥ 2 of the
filename/size/shape signals — see [ingestion.md](ingestion.md), "Email item
selection").

### 1.10.7 `GET /api/settings/email-triage/recent-skips`

The last **20** emails whose selection **skipped at least one item** (quiet
noise skips such as `decoration_image` included), newest first — the durable
answer to "did the pipeline just eat my attachment?" without grepping server
logs. Backed by the `email_selection_traces` table (one row per email with any
filtered/dropped item; see [runbooks/email-triage.md](runbooks/email-triage.md)
§6). A sibling of the config snapshot above — these are DB rows that change per
poll, not configuration. Backs the "Recently skipped items" card on the same
Settings tab. Read-only; any member of the household, a viewer included, and
only the household's own emails.

```json
{
  "recent_skips": [
    {
      "id": 12,
      "message_id": "<abc@example.com>",
      "subject": "Fwd: invoice 42",
      "from_address": "alice@example.com",
      "created_at": "2026-07-14T10:00:00Z",
      "decisions": [
        {"kind": "attachment", "filename": "image001.png", "reason": "decoration_image", "detail": "decoration image (3/3 signals fired: filename, size, shape)"}
      ]
    }
  ]
}
```

`decisions` is filtered to the **actual skips** (the stored row keeps the full
per-item trace, ingested siblings included) and projected to a compact shape —
`kind`/`filename`/`reason`/`detail`, no mime/size/stage.

### 1.10.8 `GET /api/settings/llm-backends`

Which transport each LLM surface uses to reach Claude, set **for the
instance, not per user**, and what it comes to in the household the request
works in. Readable by any member of the household, a viewer included (it
explains why Ask behaves as it does); only the operator may change it, which
`editable` reports so the client renders read-only controls rather than
discovering a 403. The narrative — the
two backends, the per-call harness cost, and provisioning — is in
[llm-backends.md](llm-backends.md).

Secret-free by construction: it reports *whether* an API key is configured,
never the key, and the subscription credential status without the tokens
behind it. How the operator's host is set up is the operator's alone: for
anyone else `credentials_status`, `credentials_detail` and each surface's
`instance_backend` are `null`, so a household's members learn which backend
answers them and nothing about the host.

```json
{
  "surfaces": [
    {
      "surface": "ask",
      "label": "Ask",
      "description": "The question-answering tool loop and the model that names new conversations. …",
      "backend": "subscription",
      "instance_backend": "subscription",
      "default": "api",
      "overridden": true,
      "model": "claude-opus-4-8"
    },
  ],
  "credentials_status": "healthy",
  "credentials_detail": "access token valid (7.5h), refresh token present",
  "api_key_configured": true,
  "editable": true,
  "subscription_allowed": true
}
```

`backend` is one of `api` (metered Anthropic Messages API) or `subscription`
(Claude Code CLI against a Claude subscription): what the surface uses in the
household the request works in. `instance_backend` is what the operator set
for the instance (`null` but to the operator). They differ only where
`subscription_allowed` is `false`: there the subscription becomes `api`
([llm-backends.md §2.1](llm-backends.md)). `default` is what the
deployed environment supplies when no override is stored, and `overridden`
says whether the operator has changed it — so the UI can distinguish deployed
config from a person's decision. `model` is the model the surface answers with
(`SURFACE_MODELS` in `llm/backends.py` maps each surface to its setting); the
Ask composer shows it with the backend, e.g. `Opus 4.8 · Subscription`.

`GET /api/admin/llm-backends` answers the operator with the instance's view
in the same shape: `backend` is the instance's wherever the operator works,
and `subscription_allowed` is `null`. It is an operator's route, so it also
reaches an operator who works in no household, whom the household's read
above refuses. The `PUT` and `DELETE` below answer with the same instance
view, which is what the Admin view shows and changes.

### 1.10.9 `PUT /api/settings/llm-backends/{surface}`

Switch one surface's backend. **Operator only** (403 otherwise, §1.9.6). Takes effect on
the next request — no restart, because the value is resolved per request.

**Request:** `{"backend": "api" | "subscription"}` — any other value is a 422.

**Responses:**

| Status | When |
| --- | --- |
| `200` | Saved. Body is the full `GET` payload above, re-resolved. |
| `403` | Not the operator (§1.9.6). |
| `404` | Unknown `surface`. |
| `409` | The chosen backend cannot authenticate — e.g. `subscription` with no Claude credentials provisioned. The `detail` names the command to run on the host. |

The `409` is deliberate: the request is well-formed and the value is legal, the
server simply is not in a state to honour it. Validating on write means the
operator making the change hears about it, rather than the next person to ask a
question discovering it as a failed query.

### 1.10.10 `DELETE /api/settings/llm-backends/{surface}`

Drop the override so the surface follows the deployed default again.
**Operator only**; same `403`/`404` semantics. Returns the re-resolved `GET` payload.

### 1.10.11 `PUT /api/settings/ask-profile`

Body: `{"ask_profile": "<text>"}`. Persists the user's free-text **"About you"**
notes and returns the full resolved preference set (same shape as GET). Auth +
CSRF apply. The text is appended to the Ask system prompt on every turn as
authoritative personal context — who lives with the user, their current
address, which car is theirs — see [ask.md §1.2, *Archive context*](ask.md).
Leading/trailing whitespace is stripped; blank text clears the notes
(`ask_profile` reads back as `""`, the default).

**Not tolerant, on purpose.** Unlike the appearance flags, over-long text is a
`422` rather than a silent truncation: the notes are the user's own words, so a
cut would change what Ask is told without telling them. The cap is
`MAX_ASK_PROFILE_CHARS` (4000). On read, a stored value that is not a string
(a hand-edited blob) resolves to `""`, and a stored string longer than the cap
is clipped to it.

## 1.11 Ask — `POST /api/ask`

Answer a natural-language question about the archive, grounded in retrieved
documents. The narrative — architecture, the two question classes, config, cost,
and conversational threading — is in [ask.md](ask.md); this is the wire contract.

**Request:**

```json
{
  "question": "<1..1000 chars>",
  "thread_id": 42,
  "images": [{ "media_type": "image/png", "data": "<base64, no data: prefix>" }],
  "replace_from_turn_id": 7
}
```

`thread_id` is optional. Omit it to start a new conversation; supply it to
continue an existing one. Auth + CSRF apply (it is a `POST`). Any member of
the household may ask, a viewer included; a viewer's Ask is given only the
read tools, never `update_document_metadata`, so it cannot change a document
([ask.md](ask.md)). Unknown fields
are refused with `422` rather than ignored, so a misspelt field cannot turn a
retry into a plain follow-up.

`replace_from_turn_id` is optional and is how retry and edit work: the question
is answered **in place of** that turn, and that turn and every later turn of
the thread are dropped. History stops before the replaced turn, so it never
appears in the context of its own replacement. The drop happens only once the
new answer exists, in the same commit as the new turn, so a failed attempt
(a `503`, say) leaves the thread exactly as it was. It requires `thread_id`
(`422` without one), and a turn of another thread is `404`.

**429** — the household has used its AI budget for this month, or for today
when it has a daily cap ([llm-backends.md §9.3](llm-backends.md)), before the
turn's first call. Nothing was asked of the model, and nothing is saved:

```json
{
  "detail": "This household has used its AI budget for this month ($5.02 of $5.00). It starts again on the 1st; the operator can raise it.",
  "code": "household_ai_budget_exhausted"
}
```

Over a daily cap (only the public demo's household has one) the `code` is the
same and the `detail` names the day: `This household has used its AI budget
for today ($1.97 of $2.00). It starts again at midnight, Amsterdam time; the
operator can raise it.`

`POST /api/spending/draft` answers the same `429` ([charts.md §11](charts.md)).
Both also answer a `429` with no `code` over the per-account limit on AI
requests (§1.2.1).

When the cap refuses a later call of the turn instead, the turn has already
read the archive and paid for it, so it stands: `200`, saved with its cost, and
an `answer` that opens `I had to stop before I could finish this answer.`
followed by the cap's message. It carries no citations, and the thread can go
on. No title is generated for a new thread then; it keeps its placeholder.

**503** — Ask cannot reach a model. Two causes, distinguished by the `detail`:
the `api` backend with no `LIBRARY_ANTHROPIC_API_KEY` configured, an empty or
blank value included (every household the operator has not allowed the
subscription gets the `api` backend when the instance runs on the
subscription: [llm-backends.md §2.1](llm-backends.md)), or the
`subscription` backend that cannot authenticate. The latter names the command
to run on the host, because the alternative is a bare `500` with the reason
buried in a container log (see [llm-backends.md](llm-backends.md) §5.2).

`images` is optional: up to **5** base64 attachments for the multimodal
model (`ask_model` = `claude-opus-4-8`). Each has a `media_type` of
`image/png`, `image/jpeg`, `image/gif`, or `image/webp` and base64 `data` with
no `data:` prefix, at most 10,000,000 characters, the Claude API's own limit
of 10 MB per base64 image. They become image content blocks on the question
turn (and persist in `ask_turns.messages` for replay). `422` if more than 5
images, an unsupported `media_type` or an image over the limit; this route's
`422` leaves out each error's `input`, so a refused image is not sent back.
`413` `{"detail": "The request body is larger than this server accepts (51048576 bytes)."}`
for a body over five of the largest images plus 1 MiB, refused before it is
read in full (`app.AskBodyCap`).

**Response `200`:**

```json
{
  "answer": "Yes — your contract grants a travel allowance of €0.21/km [#42].",
  "citations": [
    {"document_id": 42, "title": "Employment contract", "page_number": 3}
  ],
  "used_tools": ["semantic_search"],
  "cost_usd": 0.0031,
  "thread_id": 1,
  "turn_id": 311,
  "backend": "subscription"
}
```

- `answer` — prose, grounded only in retrieved documents; it says plainly when
  the archive does not contain the answer (then `citations` is empty).
- `citations` — documents the answer relied on (`document_id`, `title`,
  `page_number`); link these to `GET /api/documents/{id}`.
- `used_tools` — which tools the engine invoked: the retrieval tools
  (`semantic_search`, `query_documents`, `get_document`)
  and the metadata write tool (`update_document_metadata`) when the turn
  previewed or saved a metadata edit (see [ask.md §1.8](ask.md)).
- `cost_usd` — estimated answer cost for this turn (recorded in `ask_turns`;
  thread total = sum of its turns). Each model call of the turn is also a row
  of the AI spend ledger, which the household's monthly cap reads
  ([llm-backends.md §9](llm-backends.md)).
- `thread_id` — the conversation thread this turn belongs to (new or existing).
- `turn_id` — the id the turn was stored under; pass it as
  `replace_from_turn_id` to retry or edit it.
- `backend` — `api` or `subscription`, whichever answered. On `subscription`,
  `cost_usd` is what the turn would have cost on the API, not money spent
  ([llm-backends.md §3.3](llm-backends.md)).

**Errors:** `429` when the household's monthly AI budget, or its daily one where set, is used up, and
`503` when no model can be reached (see above); `422` when the
question is empty or too long, a field is unknown, or `replace_from_turn_id`
comes without `thread_id`; `404` when `thread_id` does not exist or belongs to
another user, or `replace_from_turn_id` is not a turn of that thread.

## 1.12 Ask threads

Conversation threads persist server-side. A thread belongs to a user in one
household: the one the request worked in when the thread was started (§1.9.5).
All thread endpoints enforce that: a thread belonging to another user, or to
the same user in another household, returns `404` (not `403`) to avoid
disclosing thread existence. The list shows only the household's threads,
and a thread of another household cannot be continued or retried.

### `GET /api/ask/threads`

List the authenticated user's conversations, newest-updated first.

```json
[
  {
    "id": 1,
    "title": "Do I have a travel allowance in my job contract?",
    "created_at": "2026-06-22T10:00:00Z",
    "updated_at": "2026-06-22T10:05:00Z",
    "turn_count": 3,
    "total_cost_usd": 0.012
  }
]
```

### `GET /api/ask/threads/{id}`

Full thread detail: metadata and every turn in chronological order.
The raw replay `messages` blob is not returned to the client.

```json
{
  "id": 1,
  "title": "Do I have a travel allowance in my job contract?",
  "turns": [
    {
      "id": 1,
      "query": "Do I have a travel allowance in my job contract?",
      "answer": "Yes — your contract grants …",
      "citations": [{"document_id": 42, "title": "Employment contract", "page_number": 3}],
      "used_tools": ["semantic_search"],
      "cost_usd": 0.0031,
      "created_at": "2026-06-22T10:00:00Z",
      "backend": "subscription"
    }
  ]
}
```

A turn's `backend` is null when it predates migration 0043 and the history
cannot prove which backend answered it ([ask.md §1.4](ask.md)).

`404` if the thread does not exist, or is another user's or another
household's.

### `DELETE /api/ask/threads/{id}`

Delete a conversation. Cascades to all its turns. Returns `204` on success;
`404` as above.

> **There are no sections 1.13–1.15.** They documented the legacy series
> routes, since removed ([charts.md](charts.md) has what replaced them). The
> numbering keeps the gap so that citations of §1.16 onwards in other
> documents stay correct.

## 1.16 Projects — `/api/projects`

First-class **collections**: a many-to-many grouping of documents
(`projects` + `document_projects` tables, migration 0011), mirroring the
tags pattern but with their own CRUD surface, descriptions, and a
soft-archive state. A document's project membership is edited through
`PATCH /api/documents/{id}` (the `projects` field, §1.5) and surfaced as the
`projects` array on every document list/detail item; documents are also
filterable by `?project=<slug>` (§1.3.1).

**Slugs are stable.** `POST` derives a slug from the name (or accepts an
explicit, normalised `slug` override); `PATCH` never changes it, so inbound
links and the `?project=` filter survive renames. Counts exclude soft-deleted
documents and include zero-count projects.

| Method | Path | Notes |
|--------|------|-------|
| GET | `/api/projects` | All projects ordered by name. `?include_archived=true` to include archived ones (hidden by default). Any member of the household, a viewer included. |
| POST | `/api/projects` | Any member, not a viewer (`403` otherwise, §1.9.6). Body `{name, slug?, description?}`. `201`; `409` if the slug already exists. |
| GET | `/api/projects/{slug}` | One project; `404` if unknown. Any member of the household, a viewer included. |
| PATCH | `/api/projects/{slug}` | **Household admin** (`403` otherwise, §1.9.6). Body `{name?, description?, archived?}`; only present fields change. The slug is **immutable**. `archived: true/false` toggles `archived_at`. `404` if unknown. |
| DELETE | `/api/projects/{slug}` | **Household admin** (`403` otherwise, §1.9.6). Hard-delete; `204`. Memberships cascade away (`document_projects`), the **documents themselves are kept**. `404` if unknown. |

Projects belong to a household and are shared by its members: any member
may create one, and renaming, archiving or deleting one needs a household
admin. See [admin.md](admin.md).

**Project object** (every endpoint returns this shape; `GET /api/projects`
returns an array of them):

```json
{
  "id": 3,
  "slug": "house-purchase",
  "name": "House purchase",
  "description": "Mortgage, survey, and notary paperwork",
  "archived": false,
  "document_count": 12
}
```

`document_count` is the number of non-deleted documents in the project.
Auth + CSRF apply exactly as elsewhere (§1.9).

## 1.17 Notes — `/api/notes`

In-app **note authoring**: compose a Markdown note directly in Library and it
becomes a first-class document (`source = "note"`, `mime_type =
"text/markdown"`) that flows through the normal pipeline — one
born-digital `DocumentPage`, no OCR/vision API call, with metadata still
auto-extracted from the body. Unlike an upload, a note is **edited in place**
(the same document row) with a version-history snapshot recorded on every edit,
and is **exempt from content dedup** (its `sha256` is a salted digest), so two
identical notes — or a note edited back to an earlier body — never collide. See
[ingestion.md](ingestion.md) "Notes" for the storage/dedup mechanics. Auth +
CSRF apply exactly as elsewhere (§1.9).

| Method | Path | Notes |
|--------|------|-------|
| POST | `/api/notes` | Body `{title, body_markdown}`; `title` is 1–200 characters (`422` otherwise, as on PATCH). Creates the note and queues processing; `201` with the full document detail (same shape as `GET /api/documents/{id}`, §1.4). |
| PATCH | `/api/notes/{id}` | Body `{title?, body_markdown?}`; only present fields change. Snapshots the prior (title, body) into history, applies the edit, and (on a body change) re-runs extraction and embedding — no markdown pass. Returns the updated detail. `404` for unknown, deleted, or **non-note** documents. |
| GET | `/api/notes/{id}/versions` | The note's version history, **newest first**: `[{version_no, title, body, created_at}, …]`. `404` for non-note documents. |
| POST | `/api/notes/{id}/versions/{version_no}/restore` | Snapshots the current state, then re-applies the chosen version's title + body (a restore is itself an edit, so it can be undone). Returns the updated detail. `404` for an unknown note **or** unknown version number. |

**Size and quota.** A body over `LIBRARY_MAX_UPLOAD_BYTES` (counted in UTF-8
bytes) is refused with `413` on create, edit and restore, as an upload over it
is: `{"detail": "The note is … bytes, over the … byte limit for a file. Split
it into smaller notes."}`. A note counts towards the household's storage quota
by its body's size: a create, or an edit or restore that grows it, past the
quota is `403` with `code: household_storage_full` (§1.2); an edit that
shrinks it always goes through. Nothing is written when either refuses.

**Title is locked.** A note's `title` is added to `extra["user_edited_fields"]`
on create, so re-extraction (and the re-extraction a body edit triggers)
never overwrites it; the body still drives the auto-extracted summary, topics,
tags, and kind. Each create/edit/restore also appends an ingestion event
(`received` / `note_edited` / `note_restored`) to the document's audit trail.

**Create body:**

```json
{"title": "Mortgage call notes", "body_markdown": "# Call with broker\n\n- rate 3.9% …"}
```

## 1.18 Admin — `/api/admin`

The instance's context and user accounts, for the operator, and the
household's vocabulary and currencies, for its members and admins. The prefix
is historical: each route needs what the policy table says
([admin.md §1.1.3](admin.md); the summary table in §1.1 gives it per row), and
a caller without it gets the `403` of §1.9.6. Anonymous → `401`. Full design
notes in [admin.md](admin.md).

| Method | Path | Notes |
|--------|------|-------|
| GET | `/api/admin/system` | App version + git sha, redacted operational config, deployment topology, and live DB stats (documents by status, users, job-queue depth, total extraction spend). Documents are counted in the household the operator works in, and none when in none; users and jobs across the instance. |
| GET | `/api/admin/architecture` | `docs/architecture.md` + `docs/ingestion.md` as `{docs: [{name, title, markdown}]}` (rendered client-side). |
| GET | `/api/admin/coverage` | Backend/frontend coverage vs gate from the CI-baked summary: `{available, backend, frontend, test_types, generated_at, git_sha}`, where `test_types` lists the CI test types the summary recorded; `available: false` when no summary is baked in. |
| GET | `/api/admin/users` | Every user: `[{id, username, display_name, is_admin, is_active, created_at}]`. |
| POST | `/api/admin/users` | Body `{username, password, display_name?, is_admin?}` and the household the user joins: `new_household_name` (a new household they own), or `household_id` with an optional `role` (default owner when `is_admin`, else member), or neither for the household this request works in. `201`: the user, plus `household_id` and `household_role`; their recipient is made in that household. `409` if the username exists or the household is being erased; `422` for a password that fails the policy (§1.9), both household fields, an unknown `household_id`, a `role` other than owner with `new_household_name`, or neither when the operator works in no household. |
| PATCH | `/api/admin/users/{id}` | Body `{is_admin?, is_active?}`. `is_admin` is the operator flag. Make or unmake the operator, activate/deactivate. `404` unknown; `409` if it would remove the **last active operator**. Deactivating also revokes the user's sessions, API tokens and connected apps, and forgets their known devices. |
| DELETE | `/api/admin/users/{id}` | Permanently delete a user. `204`; `404` unknown; `409` if it would remove the **last active operator**; `400` for your own account. The last-operator check runs first, so a sole operator deleting themselves gets the clearer `409`. Sessions and API tokens cascade away; the linked recipient is only **unlinked** (`recipients.user_id` is `ON DELETE SET NULL`), so documents addressed to that person stay addressed. |
| PATCH | `/api/admin/recipients/{id}` | Rename or merge a recipient. See §1.18.1. |
| DELETE | `/api/admin/recipients/{id}` | Delete a recipient, reassigning its documents. See §1.18.2. |
| GET | `/api/admin/ai-usage` | Every household's AI spend this month, for the operator. See §1.26.6. |
| PATCH | `/api/admin/households/{id}/ai-cap` | Set one household's monthly AI cap, for the operator. See §1.26.6. |
| GET | `/api/admin/storage` | Every household's storage and quota, for the operator. See §1.26.9. |
| PATCH | `/api/admin/households/{id}/storage-quota` | Set one household's storage quota, for the operator. See §1.26.9. |

The system `config` view exposes only a curated, secret-free subset of settings
— never API keys, passwords, or internal URLs.

### 1.18.1 `PATCH /api/admin/recipients/{id}` — rename / merge

Body `{name, merge?}` (`name` trimmed, ≤255 chars; `merge` default `false`).
Recipients are the household's shared vocabulary, so this needs a household
admin.

- **`200`** → `{id, name}`. The name was updated in place. The collision check is
  **case-insensitive but excludes the recipient itself**, so a pure casing change
  (`john` → `John`) succeeds here.
- **`400`** → name was blank after trimming.
- **`404`** → no such recipient.
- **`409`** → the (case-insensitive) name matches **another** recipient and
  `merge` was not set. Body:

  ```json
  {"detail": "…", "target_id": 7, "target_name": "John", "target_document_count": 4}
  ```

  The conflict fields sit at the **top level** alongside the human-readable
  `detail` string (a flat body, returned via `JSONResponse` so FastAPI does not
  nest them). Re-send with `{name, "merge": true}` to reassign this recipient's
  documents onto `target_id`, delete this recipient, and return the surviving
  target `{id, name}` (`200`).

### 1.18.2 `DELETE /api/admin/recipients/{id}` — reassign-then-delete

Deletes a recipient, first moving its documents off it. The `reassign_to` query
param is **three-state**:

| `reassign_to` | Effect |
|---|---|
| *omitted* | Zero-document recipient → deleted (`204`). In-use recipient → `409` (see below). |
| `=<id>` | Move this recipient's documents to recipient `<id>`, then delete (`204`). |
| `=` (empty / `null`) | Clear the recipient on its documents (set NULL), then delete (`204`). |

All reassignments move **every** document, soft-deleted included. Responses:

- **`204`** → deleted (with documents reassigned/cleared as above).
- **`400`** → `reassign_to` equals the recipient being deleted (self-reassign).
- **`404`** → unknown recipient, or unknown `reassign_to` target.
- **`409`** → recipient still has documents and `reassign_to` was omitted. Body
  is flat (top-level fields, returned via `JSONResponse`):
  `{"detail": "…", "document_count": 4}`.
- **`422`** → `reassign_to` was neither an integer, empty, nor `null`.

### 1.18.3 `POST /api/admin/recipients` — create

Body `{name}` (trimmed, ≤255). Creates a recipient, deduping
case-insensitively. **`201`** → `{id, name}` for a new recipient; **`200`** →
the existing `{id, name}` when the name already exists (no duplicate is made);
**`422`** → blank name.

### 1.18.4 Senders — `POST` / `PATCH` / `DELETE /api/admin/senders`

Senders mirror recipients exactly (same id-keyed rename/merge and
reassign-then-delete contract; `Document.sender_id` is nullable `ON DELETE SET
NULL`, so documents are never deleted — only their pointer nulled):

- **`POST /api/admin/senders`** `{name}` → create/dedupe (`201` new, `200`
  existing, `422` blank), returns `{id, name}`.
- **`PATCH /api/admin/senders/{id}`** `{name, merge?}` → rename in place (`200`),
  or on a case-insensitive collision with another sender return `409`
  `{detail, target_id, target_name, target_document_count}`; re-send with
  `merge: true` to fold this sender into the target. `400` blank, `404` unknown.
- **`DELETE /api/admin/senders/{id}?reassign_to=…`** → three-state `reassign_to`
  exactly as recipients (omitted/`<id>`/empty). `204` deleted, `400`
  self-reassign, `404` unknown sender or target, `409` `{detail, document_count}`
  in-use without a target, `422` non-integer `reassign_to`.

### 1.18.5 Kinds — `PATCH` / `DELETE /api/admin/kinds/{slug}`

Kinds are keyed by their **stable, unique `slug`**. (Create already exists at the
public `POST /api/kinds`, §1.8.4.1.)

- **`PATCH /api/admin/kinds/{slug}`** `{name?, hint?}` → change the **display
  name, the hint, or both**, returning `{slug, name, hint}`. A field left out is
  left as it is; `hint: null` or `""` clears the hint. A body with neither, with
  an unknown field, with `name: null` or with a hint over 300 characters is
  refused with `422`. The slug never changes (anything keyed on it keeps working). The name is
  standardised to sentence case (matching `create_kind`). There is **no merge**:
  a case-insensitive name collision with another kind is refused with `409`
  `{detail, target_slug, target_name}`. `400` blank name, `404` unknown slug.
- **`DELETE /api/admin/kinds/{slug}?reassign_to=…`** → reassign-then-delete, but
  the target is a **kind slug** (not an id): omitted → `204` if unused / `409`
  `{detail, document_count}` if in use; `=<slug>` → move documents onto that kind,
  then delete; `=` (empty/`null`) → null the kind on its documents, then delete.
  `400` self-reassign, `404` unknown kind or target.

All reference mutations above (senders/kinds/recipients, create/rename/delete)
serialise on a shared transaction-scoped **advisory lock**, so concurrent admin
edits (e.g. two merges into the same target) can't interleave.

### 1.18.6 Currencies — `GET /api/admin/currencies`, `POST /api/admin/currencies/normalize`

Currency is free-text (no reference table) rather than a reference row, so
normalising a code is a rewrite of the household's documents, not a table CRUD.
Both routes work in the household the request works in; another household's
documents are neither counted nor renamed.

- **`GET /api/admin/currencies`** → `[{code, document_count}, …]`: the distinct
  currency codes on the household's non-deleted documents, with counts, ordered
  by code.
- **`POST /api/admin/currencies/normalize`** `{from_code, to_code}` → rename
  `from_code` to `to_code` on every document of the household. Both codes are trimmed and upper-cased
  before comparison and must match `^[A-Z]{3}$`; the response echoes the
  normalised (upper-case) codes. On success (**`200`**):

  ```json
  {"from_code": "USD", "to_code": "EUR", "counts": {"documents": 12}, "fx_rate_missing": true}
  ```

  What it touches (in one transaction, under a dedicated advisory lock): a single
  `UPDATE documents` of the household's documents. `fx_rates` is **never** mutated; `fx_rate_missing` is `true`
  when `to_code` has no rate row (FX conversion for it is unavailable until one is
  seeded).

  Errors: **`422`** a code is not `^[A-Z]{3}$`; **`400`** `from_code` and
  `to_code` are the same. There is no `409`.

### 1.18.7 FX rates — `GET /api/admin/fx-rates`, `POST /api/admin/fx-rates`

Cross-currency conversion needs one `fx_rates` row per currency (base =
USD, so `rate_to_base` is the value of one unit in USD; a single row suffices —
`library.fx` falls back to the nearest-date rate). These endpoints report and
seed those rows; the normalise flow above only *flags* a missing rate.

- **`GET /api/admin/fx-rates`** → `[{code, document_count, is_base, has_rate, rate_to_base, as_of}, …]`:
  one entry per currency the household's documents use, with their count.
  The rates themselves are the instance's, shared by every household. `is_base` is USD (always convertible at 1.0,
  never seeded); `has_rate` says whether a row exists, with the latest
  `rate_to_base`/`as_of` when it does (else both `null`).
- **`POST /api/admin/fx-rates`** `{currency, source, rate_to_base?, as_of?}` →
  seed (upsert on `(currency, as_of)`, `as_of` defaults to today). `source`:
  - `"live"` — fetch the current USD-per-unit rate from the provider
    (`open.er-api.com`, keyless; `rate_to_base(X) = 1 / (USD→X)`), then seed.
  - `"manual"` — seed the supplied `rate_to_base` (a positive decimal string,
    USD per one unit). Required for this source.

  Success (**`200`**): `{"currency": "EUR", "as_of": "2026-07-03", "rate_to_base": "1.09000000"}`.
  Errors: **`422`** the code is not `^[A-Z]{3}$`, is USD (the base), or a
  `"manual"` request omits `rate_to_base`; **`502`** the live provider failed or
  does not list the currency (the admin UI then offers manual entry).

## 1.19 Comments — `/api/documents/{id}/comments`

A **comment** is user-authored, dated free text attached to an *existing*
document (`library.models.DocumentComment`, table `document_comments`) — a
distinct concept from a **note** (§1.17), which is its own `source="note"`
Document. A comment cannot exist without a parent document, is never itself
searchable as a document, and is meant for annotating/correcting context
("this is my current house") rather than authoring new content. Auth + CSRF
apply exactly as elsewhere (§1.9).

| Method | Path | Notes |
|--------|------|-------|
| GET | `/api/documents/{id}/comments` | The document's comments, **newest first**: `[{id, document_id, author_id, body, created_at}, …]`. `404` for unknown/deleted documents. |
| POST | `/api/documents/{id}/comments` | Body `{"body": "…"}`. `201` with the created comment, authored by the requesting user. Blank/whitespace-only `body` is rejected `422`; unknown/deleted document `404`. Writes a `comment_added` ingestion event and, after the commit, defers a re-embed of the document. The work is `comments_service.add_comment` (`src/library/comments_service.py`), which the MCP `add_comment` tool calls too ([mcp.md §1.3](mcp.md)). |
| PATCH | `/api/documents/{id}/comments/{cid}` | Body `{"body": "…"}`, full replacement (there is no partial-field edit — a comment has one field). `200` with the updated comment. Blank body `422`; unknown or foreign (belonging to a different document) comment `404`. Writes a `comment_edited` event and defers a re-embed. |
| DELETE | `/api/documents/{id}/comments/{cid}` | `204` on success; unknown or foreign comment `404`. Writes a `comment_deleted` event and defers a re-embed (the comment's chunk is dropped from search on the next embed run). |

**Response shape (`CommentOut`):**

```json
{"id": 7, "document_id": 42, "author_id": 3, "body": "This is our current house.", "created_at": "2026-07-06T09:15:00Z"}
```

The same shape is embedded in the document detail response as `comments`
(§1.4) — there is no separate "get one comment" endpoint; read a document's
comments via either `GET /api/documents/{id}` or this list route.

**Indexed for `/ask`.** Every create/edit/delete defers `embed_document`
(`library.jobs`), which re-embeds the document's page/OCR text **and** one
extra chunk per comment, framed `User comment (YYYY-MM-DD): <body>`. Each
comment chunk carries the nullable `document_chunks.comment_id`
back-reference (`NULL` for chunks derived from the document's own text,
migration `0022`), so a comment surfaces through `semantic_search` like any
other passage, and the Ask agent's `get_document` tool returns a document's
comments verbatim as authoritative personal context — see
[ask.md §1.9](ask.md).

## 1.20 Saved views — `/api/saved-views`

A **saved view** is a named, per-user snapshot of the document-list filter/search
state (`library.models.SavedView`, table `saved_views`). `filter_state` stores
the homepage URL query verbatim — the frontend's `buildDocumentQuery(applied)`
output — so applying a view is just pushing that query at the homepage. A
`pinned` view also appears in the sidebar as a **custom dashboard**. Views are
strictly per user and per household: every endpoint is scoped to the
authenticated user in the household the request works in (§1.9.5), and a view
owned by another user, or by the same user in another household, is
indistinguishable from a missing one (`404`, never `403`). "The caller's views"
below means those; `sort_order` is counted among them, so a user's views in
one household never move a view in another. Auth + CSRF apply as elsewhere (§1.9).

| Method | Path | Notes |
|--------|------|-------|
| GET | `/api/saved-views` | The caller's views, ordered by `sort_order` then `id`. |
| POST | `/api/saved-views` | Body `{"name", "filter_state"?, "pinned"?}`. `201` with the created view, appended after the caller's existing views. Blank `name` `422`. |
| PATCH | `/api/saved-views/{id}` | Body `{"name"?, "filter_state"?, "pinned"?}`; only fields present change. `200` with the updated view; `404` if not the caller's. |
| DELETE | `/api/saved-views/{id}` | `204` on success; `404` if not the caller's. |
| POST | `/api/saved-views/reorder` | Body `{"ids": [...]}` — **exactly** the caller's current view ids, in the desired order. Sets each view's `sort_order` to its position. `200` with the reordered list; `400` if `ids` is not exactly the caller's set (so a stale client can't silently drop a view). |

**Response shape (`SavedViewOut`):**

```json
{"id": 4, "name": "Unpaid invoices", "filter_state": {"kind": "invoice", "status": "needs_review"}, "pinned": true, "sort_order": 0, "created_at": "2026-07-06T09:15:00Z", "updated_at": "2026-07-06T09:15:00Z"}
```

`filter_state` values are strings or string arrays (repeated query params such
as `tag`), matching the homepage's URL contract (§1.3); an empty object is a
valid "no filters" view.

## 1.21 Held emails — `/api/held-emails`

The **hold-for-review queue**: emails the mailbox poller judged not
library-worthy sit in `held_emails` (their messages safe in the IMAP Held
folder) until a human resolves them. The hold triggers, the row-before-move
contract, and the override/dismiss semantics live in
[ingestion.md](ingestion.md), "Held for review" — this section only documents
the HTTP surface (`library.api.held_emails`). Auth + CSRF apply as elsewhere
(§1.9). Backs the web app's `/held-emails` view. Every route works in the
household of the request: the list counts and shows its held emails only, and
another household's held email answers `404` on read, ingest and dismiss,
exactly like an id no row has. A viewer reads; ingesting and dismissing need
a member.

| Method | Path | Notes |
|--------|------|-------|
| GET | `/api/held-emails` | Newest-held first. `?status=held` (default — the open queue) `\|ingested\|dismissed\|all`; `limit` 1–100 (default 25), `offset`. Returns `{items, total, limit, offset}`. |
| GET | `/api/held-emails/{id}` | The list item plus `trace` — the full per-item decision trace the poller snapshotted. `404` unknown. |
| POST | `/api/held-emails/{id}/ingest` | **Ingest anyway**: defers the `library.jobs.ingest_held_email` override task and returns `202` `{"queued": true, "job_id": …}`. Track the outcome via the row's `status`/`document_ids`/`last_error` (GET detail) or `GET /api/jobs`. `409` when the row is already resolved; the task itself also no-ops on a non-held row, so a race can never double-ingest. |
| POST | `/api/held-emails/{id}/dismiss` | **Dismiss**: DB-only status flip, returns the updated detail (`200`). The record is kept and the message stays in the Held folder. `409` when already resolved. |

**Row shape** (list item; detail adds `trace`): `id`, `message_id`, `sender`,
`subject`, `received_at`, `created_at`, `verdict` (`llm_hold` /
`below_substance` / `nothing_ingested` / `sender_unknown`), `reason`, `status`
(`held` / `ingested` / `dismissed`), `owner_id` + `owner` (display label,
resolved from the sender like a document's would be), `resolved_at`,
`document_ids` (populated by a successful ingest-anyway), `last_error` (the
most recent failed-resolution error, e.g. the message could not be re-fetched).

## 1.22 Matters — `/api/matters`

Evergreen **business matters**: subject categories (car insurance, health
insurance, subscriptions) a document may belong to any number of, a many-to-many
grouping (`matters` + `document_matters` tables, migration 0028) mirroring the
projects surface. Each matter carries a `hint` — free text that guides the LLM
matter classifier ([ingestion.md](ingestion.md), "Matter classification"),
which auto-files documents into existing matters. A document's matter membership
is edited through `PATCH /api/documents/{id}` (the `matters` field, §1.5) and
surfaced as the `matters` array on every document list/detail item; documents
are also filterable by `?matter=<slug>`, which **ORs** repeated values (§1.3.1).

**Slugs are stable.** `POST` derives a slug from the name (or accepts an
explicit, normalised `slug` override); `PATCH` never changes it, so inbound
links and the `?matter=` filter survive renames. Counts exclude soft-deleted
documents and include zero-count matters.

| Method | Path | Notes |
|--------|------|-------|
| GET | `/api/matters` | All matters ordered by name, each with its document count. `?include_archived=true` to include archived ones (hidden by default). Any member of the household, a viewer included. |
| POST | `/api/matters` | Any member, not a viewer (`403` otherwise, §1.9.6). Body `{name, slug?, hint?}`. `201`; `409` if the slug already exists. |
| GET | `/api/matters/{slug}` | One matter with its document count; `404` if unknown. Any member of the household, a viewer included. |
| PATCH | `/api/matters/{slug}` | **Household admin** (`403` otherwise, §1.9.6). Body `{name?, hint?, archived?}`; only present fields change. The slug is **immutable**. `archived: true/false` toggles `archived_at`. `404` if unknown. |
| DELETE | `/api/matters/{slug}` | **Household admin** (`403` otherwise, §1.9.6). Hard-delete; `204`. Memberships cascade away (`document_matters`), the **documents themselves are kept**. `404` if unknown. |

Matters belong to a household and are shared by its members: any member may
create one, and renaming, archiving or deleting one needs a household admin
(reads are open to every member, a viewer included). Editing a hint changes what the classifier sees, so re-file
existing documents afterwards with `library sweep-matters` (see
[admin.md](admin.md) and [ingestion.md](ingestion.md), "Matter classification").

**Matter object** (every endpoint returns this shape; `GET /api/matters`
returns an array of them):

```json
{
  "id": 4,
  "slug": "car-insurance",
  "name": "Car insurance",
  "hint": "Motor insurance policies, renewals, claims, and green cards",
  "archived": false,
  "document_count": 7
}
```

`document_count` is the number of non-deleted documents in the matter. Auth +
CSRF apply exactly as elsewhere (§1.9).

## 1.23 Facets — `/api/facets`, `/api/documents/{id}/labels`, `/api/facet-suggestions`

The controlled facet vocabulary (`library.api.facets`) and the labels
documents carry against it. See [facets.md](facets.md) for what a facet is,
why it replaced free-form tags, the shipped vocabulary, and the cost of each
edit; this section is the wire contract only.

A facet is one closed dimension (`category`, `scope`, `cost_type`, …); a
document holds **at most one value per facet**. The vocabulary is a
**closed set**: nothing below ever creates a value implicitly by naming
one — `POST /api/facet-suggestions/{id}/accept` (§1.23.3) is the only route
that widens it.

Who may call them ([admin.md §1.1.3](admin.md)): the reads, any member, a
viewer included; creating a facet or a value, accepting or dismissing a
suggestion and setting a document's labels, a member; editing, aliasing,
merging and deleting a value, a household admin.

| Method | Path | Notes |
|--------|------|-------|
| GET | `/api/facets` | The whole vocabulary: every facet, its values, each value's aliases, and each value's stored `colour` (`null` if none is set — see below). |
| GET | `/api/facets/counts` | Document counts per facet value, for proposing charts (§1.23.5). |
| GET | `/api/facets/label-counts` | Documents actually carrying each value — the number the vocabulary panel shows and `DELETE .../values/{value_key}` enforces (§1.23.6). |
| POST | `/api/facets` | Create a facet. Body `{key, label, ordinal?}`. `201`; `409` if the key already exists. |
| POST | `/api/facets/{facet_key}/values` | Add a value to a facet. Body `{key, label}`. `201`; `404` unknown facet; `409` if the value key already exists in that facet. |
| PATCH | `/api/facets/{facet_key}/values/{value_key}` | Edit a value. Body `{label?, colour?}`, both optional and independent. Renaming a label is free — labels reference the value's id, not its text. `colour` is a six-digit `#rrggbb` hex string or `null`; an **absent** `colour` leaves it untouched, an **explicit `null`** clears it back to the client's derived palette slot. `404` unknown facet/value; `422` a present `label` of `null` (a value must keep a display label) or a `colour` that is not a six-digit hex. Returns the resulting value: `{key, label, parent_id, aliases, colour}`. |
| POST | `/api/facets/{facet_key}/values/{value_key}/aliases` | Add an alias (a surface form the labeller and search also recognise). Body `{alias}`. `404` unknown facet/value. |
| POST | `/api/facets/{facet_key}/values/{value_key}/merge` | Fold this value into another. Body `{into, dry_run?}`. `404` unknown facet/value (either side, on a dry run too); `409` if `into` names the value being merged. |
| DELETE | `/api/facets/{facet_key}/values/{value_key}` | Delete an unused value. `204`; `404` unknown facet/value; `409` if any document still carries it. |
| GET | `/api/documents/{id}/labels` | This document's labels: `{"labels": {facet_key: value_key, ...}}`. Facets the document has no value for are simply absent from the map. |
| PUT | `/api/documents/{id}/labels` | Set or clear labels. Body `{"labels": {facet_key: value_key_or_null, ...}}`; `null` clears that facet. Returns the document's full label map (as GET). `404` unknown document (a soft-deleted one counts as unknown — a trashed document is not labelled) or unknown facet key; **`422`** if a value key is not in that facet's vocabulary — the closed set holds at the API boundary, not only in the labeller. |
| GET | `/api/facet-suggestions` | Up to 100 pending suggestions (oldest first): `{id, facet, suggested_label, reason, document_id}` — values the labeller wanted but the vocabulary did not contain (§1.23.3). |
| POST | `/api/facet-suggestions/{id}/accept` | Create the suggested value and apply it to the originating document in one call. Returns `{facet, value}`. `404` unknown suggestion; `409` if the derived key already exists in that facet; `422` if no key can be derived (§1.23.3). |
| POST | `/api/facet-suggestions/{id}/dismiss` | Reject a suggestion without creating anything. Returns `{"state": "dismissed"}`. `404` unknown suggestion. |

### 1.23.1 Merge, and its `dry_run`

`POST /api/facets/{facet_key}/values/{value_key}/merge` folds `value_key`
into `into`: every document label pointing at `value_key` is repointed at
`into`, and `value_key` survives only as an alias of `into` (so a document
still using the old wording is still recognised). With `dry_run: true`, the
route runs the same count the real merge would move and returns
`{"moved": N}` **without changing anything** — the source value, its labels
and its own aliases are all untouched — so a caller can preview the size of a
merge before committing to it. A dry run still resolves **both** sides, so an
unknown `into` is a `404` and `into` naming the value itself is a `409`
exactly as on the real merge — a preview must fail on everything the merge
would. Merging a value into itself is refused rather than treated as a no-op:
the fold is a copy-then-delete, so with both sides equal it would delete the
value and every alias it had.

### 1.23.2 Vocabulary object shapes

```json
{
  "facets": [
    {
      "key": "category", "label": "Category", "ordinal": 0,
      "values": [
        {
          "key": "vehicle-service", "label": "Vehicle service",
          "parent_id": null,
          "aliases": ["auto repair", "car service", "oil change"],
          "colour": null
        }
      ]
    }
  ]
}
```

`parent_id` is always `null` today — reserved for a facet to gain a second
level as a data change rather than a migration (see [facets.md](facets.md)
§7). Value and facet `key`s are restricted to `^[a-z0-9_-]+$`, 1–64
characters; labels are free text up to 255 characters. `colour` is a
six-digit `#rrggbb` hex string or `null`; `null` means the client derives a
stable palette slot from the value's `key` rather than reading a stored one
(see [facets.md](facets.md) §4.1).

### 1.23.3 Suggestions

The labeller never invents a vocabulary value. When it wants one that is not
in the vocabulary it returns `unknown` for that facet plus a suggested label,
which is queued as a pending row (`facet_value_suggestions`) rather than
entered directly. `GET /api/facet-suggestions` lists the pending queue;
`accept` creates the value (deriving its key from the suggested label) and
labels the document that prompted it in the same call; `dismiss` rejects the
suggestion, leaving the vocabulary and the document's labels unchanged.

`accept` is the only route that widens the vocabulary, so the key it derives
is held to the same contract `POST /api/facets/{key}/values` enforces: the
label is lower-cased, spaces become hyphens, anything outside `[a-z0-9_-]` is
dropped, runs of `-`/`_` collapse, and the result is trimmed to 64
characters — `"EV charging (home)!"` becomes `ev-charging-home`. The
suggested label itself is stored unchanged as the value's display label. If
nothing usable remains (a label of pure punctuation), the response is `422`
naming the label rather than a value with an unusable key. The labeller
clamps a suggested label to the column's 255 characters before it is queued.

### 1.23.4 Filtering documents by facet

`GET /api/documents` accepts a repeatable `?facet=key:value` parameter
(§1.3.1): `?facet=category:energy&facet=scope:business` requires **both**.
Two different facet keys AND-compose (a document must match every one given);
the same key repeated with the **same** value is accepted (a no-op
duplicate); the same key repeated with **two different values** is `422` —
a document can only ever hold one value per facet, so that combination could
never match anything. A malformed pair (missing the `:`, an empty key, or an
empty value) is also `422`. A facet or value that does not exist in the
vocabulary is not an error — the filter is a plain equality match, so it
narrows results to nothing rather than being rejected.

### 1.23.5 Document counts per facet value — `GET /api/facets/counts`

`{"counts": [{"facet_key": str, "value_key": str, "documents": int,
"first_date": date | None, "last_date": date | None}, ...]}`, ordered by
`documents` descending then `facet_key`/`value_key`. What the empty state
proposes charts from: a value nobody's ever put money against should not be
offered as a question worth asking. A separate route rather than counts added
to `GET /api/facets`, so `DocumentFilterBar` — which loads the vocabulary on
every document list render — does not start paying for an aggregate it never
reads.

Counted over `spend_facts` (see [charts.md](charts.md) §2), not
`document_labels`, and that choice does the filtering for free: the view
requires `amount_total IS NOT NULL` and its join to `payments` excludes
soft-deleted documents, so neither an amountless nor a deleted document's
label can put a moneyless proposal in front of the user — a value with no
qualifying document is simply absent from the response, not present with
`documents: 0`. `is_canonical` is the one filter that is not free and so is
explicit in the query: a merged twin (two documents recognised as one real
payment) is a second row for money already counted once. Filtering to the
canonical row loses no label: since migration 0041 it carries the labels its
twins carry on facets it has none for ([charts.md](charts.md) §2.2), so a value
only a bill carries is counted through its receipt. A value a twin carries
where the canonical document has a different one is not counted.

The query joins `spend_facts` to `jsonb_each_text(sf.labels)` and counts
`DISTINCT sf.document_id` per `(facet_key, value_key)` pair, which guards a
second, unrelated overcounting mechanism from `is_canonical`: one canonical
document split across spend lines emits one `spend_facts` row per line, and
two or more lines can carry the same label — each producing its own
`(facet_key, value_key)` pair from the same document. Without `DISTINCT`, a
three-line document all labelled `category=software` would count as three
documents rather than one. `is_canonical` and `count(DISTINCT ...)` are not
redundant with each other: the first deduplicates merged-twin *documents*,
the second deduplicates split *lines* of a single document — removing either
overcounts, on a different class of archive data than the other catches.

### 1.23.6 Documents actually carrying a value — `GET /api/facets/label-counts`

`{"counts": [{"facet_key": str, "value_key": str, "labelled": int}, ...]}`.
No date span, because nothing here reads `spend_facts` — this route counts
rows in `document_labels` directly, unfiltered, grouped by `(facet_key,
value_key)`. A value no document carries is absent from the response, which
is what makes it deletable.

**Why this is a separate route rather than a field on §1.23.5's
`/api/facets/counts`, and not just a smaller aggregate over the same
table.** The vocabulary panel's whole premise is that the number it shows is
the number an operation will act on, and every write path it offers
— rename, alias, merge, delete — acts on `document_labels`, not
`spend_facts`. The two counts diverge in three directions, all of them in the
direction that makes a panel built on the money count lie:

1. `spend_facts`'s `eligible` CTE requires `amount_total IS NOT NULL`, so a
   value carried only by documents with no amount has **no row at all** in
   `/api/facets/counts` — it renders as unused, and deleting it then answers
   `409` naming a count the user had no way to see.
2. `spend_facts` joins to `payments`, which excludes soft-deleted documents,
   and §1.23.5's route filters to `is_canonical`; a value carried by a
   soft-deleted or non-canonical document is excluded from the money count
   but still blocks a delete.
3. For a split document, `spend_facts` reads per-line `labels` (which
   coalesce the document's own labels with each line's), so a `(facet,
   value)` pair carried only by a split line can appear in the money count
   without the document carrying it in `document_labels` at all — the
   divergence runs in both directions, not only toward under-counting.

Widening `/api/facets/counts` to also emit money-less rows was the first
design, and it is rejected: that route's docstring names it as what the
spending-view empty state proposes charts from, and
`tests/test_api_spending.py::test_a_value_with_no_money_behind_it_is_absent`
asserts a money-less value's absence there **on purpose** — proposing a
chart of a value the archive has no amounts for is exactly the noise the
empty state exists to not show. Adding rows for those values would change
that route's contract underneath the spending-view plan that owns it, to
serve a panel that can simply ask its own question instead. Two questions,
two routes; `/api/facets/counts` is unchanged by this section.

`GET /api/facets/label-counts` is also the number
`DELETE /api/facets/{facet_key}/values/{value_key}` enforces: `delete_value`
calls the same `count_labels` helper this route's grouped form (`label_counts`)
is built from, rather than a second, separately-maintained count query — the
implementation previously inlined its own duplicate of that count, and the
duplicate was deleted rather than covered by a test asserting the two agree,
since such a test passes whenever neither exercises the branch where they
would have differed.

## 1.24 Payments — `/api/documents/{id}/payment`, `/api/payments/merge`, `/api/payments/split`, `/api/payments/duplicates`

Which documents describe one real-world payment (`library.api.payments`,
`library.money.payments`). An invoice and its receipt, or a statement and the
transaction it lists, often land as two separate documents with the same
`amount_total` — summed naively, that double-counts. A **payment** is the
connected component of documents the `payment_edges`/`payments` SQL views
(migration 0033) join by shared sender, date, amount, currency and reference,
plus any human `merge`/`split` override; `payment_id` is stable only for the
lifetime of the current row set (it is `min(document_id)` over the group, so
it can change as documents are added, deleted, merged or split — never persist
it). See `src/library/money/payments.py` for the rule set (R1–R3, VETO,
OVERRIDE).

| Method | Path | Notes |
|--------|------|-------|
| GET | `/api/documents/{id}/payment` | `{payment_id, documents: [{id, title, document_date, amount_kind, reference}, ...]}`, sorted by document id. `404` unknown or soft-deleted document, or one of another household. |
| POST | `/api/payments/merge` | Body `{doc_a, doc_b}`. Records a human override that these two documents are one payment, regardless of what the automatic rules would otherwise decide. Returns the resulting payment (as GET, anchored on `doc_a`). `422` if `doc_a == doc_b`; `404` if either id is unknown, soft-deleted or another household's (`_require_both_exist`, so a typo'd id is a 404 rather than a foreign-key 500, and another household's document reads exactly like an unknown one). |
| POST | `/api/payments/split` | Body `{doc_a, doc_b}`. Records a human override that these two documents are **not** one payment, even if an automatic rule would otherwise merge them. Same response shape, and the same `422` and `404` as merge. |
| GET | `/api/payments/duplicates` | The review surface: every payment of the household with more than one document, `{"groups": [{payment_id, document_ids, count}, ...]}`, largest group first, capped at 100 with no pagination. |

`merge` and `split` both write through `add_override`, the one place that
orders the pair (`doc_a < doc_b` is a database check constraint). Repeating an
override that is already recorded is never a conflict and never changes the
resulting group, but it is not a no-op at the row level: the insert is
`ON CONFLICT DO UPDATE SET created_at = now()`, so it **refreshes that row's
timestamp**. That is deliberate — see below. There is no `DELETE` for an
override: to reverse one, record the opposite kind. That works in **both**
directions, and `tests/test_api_payments.py` covers each separately — `split`
then `merge` back to the original group, and `merge` then `split` back apart.
The pair can carry a row of each kind at once (uniqueness is on the
`(kind, doc_a, doc_b)` triple); the more recently recorded of the two decides,
which is why the refresh matters: without it the *third* correction on a pair
(merge, split, merge) would carry the first merge's stale timestamp and lose.
A tie falls to `split`, but no request sequence can produce one — `created_at`
is the transaction timestamp and each route writes one row and commits — so
that rule is defensive only. See [money-facts.md](money-facts.md) §7.

## 1.25 Spending — `GET /api/spending/{id}`, `GET /api/spending/{id}/footer/{bucket}`

The chart engine's REST surface (`library.api.spending`, `library.charts.*`)
answers a saved question against `spend_facts` and reports what it did not
count. Unlike every other feature in this document, the **full** eleven-route
surface — `GET`/`POST /api/spending`, `PATCH`/`DELETE /api/spending/{id}`,
`GET /api/spending/{id}/data`, `GET /api/spending/{id}/cell`,
`POST /api/spending/draft`, `POST /api/spending/preview`, and the three
`/api/documents/{id}/spend-lines` routes — is documented in
[charts.md](charts.md) §11, which is this feature's canonical wire reference,
not only its design doc; nothing here duplicates it. This section covers only
the two routes added after that surface was first documented, at the same
level of detail this document gives every other endpoint.

| Method | Path | Notes |
|--------|------|-------|
| GET | `/api/spending/{id}` | One saved question by id: `{id, name, question_text, rule, default_grain, default_split, display_currency, ordinal}` — the same shape as one element of `GET /api/spending`. `404` unknown id. Exists so the workspace can load a chart directly rather than paging the list, which stops finding a chart once there are more of them than `limit`. |
| GET | `/api/spending/{id}/footer/{bucket}` | The documents behind one footer count (charts.md §7.1). `bucket` is one of `excluded`, `unclassified`, `uncategorised`, `conflicting`, `undated`, `unaccounted`; an unrecognised name is a `422` naming it. Query: `?from&to&currency` (resolved exactly as `/data`'s, against the chart's *default* split — `split` itself is not accepted here, `chart_footer_documents` takes no split axis), `?amount_kind` (selects one group out of `excluded`; ignored for every other bucket; `422` naming the requirement if `bucket=excluded` and `amount_kind` is omitted, since an unmatched `excluded` row would otherwise render as an indistinguishable empty page), `?limit` (≤ 100, default 100) and `?offset`. Returns `{bucket, total, documents: [{id, title, date, amount, currency, amount_kind}, ...]}`. `total` is the bucket's **full size before paging** — a bucket bigger than `limit` still returns one page, and without `total` a client cannot tell a complete list of 3 from the first 100 of 340 (`uncategorised` calls this "a visible task" in charts.md §7 precisely because it tends to be large). A document's `amount` is the **sum of its rows in this bucket**: a spend-line-split document can contribute more than one row to the same bucket (charts.md §7.1), and the list deduplicates by document id. `404` unknown chart id. |

`unconvertible` is deliberately not one of the bucket names above: it is not
one of `_CLASSIFY_SQL`'s categories but a merge of two separately-reported
lists, so it has no drill-through today (charts.md §13).

## 1.26 Households — `/api/households`, `/api/household`, `/api/invites`

A user belongs to one or more households, each with a role (owner, admin,
member or viewer; [admin.md §1.1.2](admin.md)). The routes come in two
groups:

- **Yours**, in no household, like `/api/auth`: the households you belong to,
  creating one, switching, and invites to a household you are not in yet.
- **The household you work in** (§1.9.5): its name, members and invites.

| Method | Path | Who | Body | Answer |
|--------|------|-----|------|--------|
| GET | `/api/households` | anyone signed in | | `[{id, name, role, active}]` by name; `active` marks the one this session or token works in |
| POST | `/api/households` | anyone signed in | `{name}` (1 to 120 characters) | `201` `{id, name, role: "owner", active}`: the household, seeded with the default kinds and vocabulary, and your recipient in it. The session does not switch to it, unless it is your only household |
| POST | `/api/auth/active-household` | a browser session | `{household_id}` | `200`, the shape of `GET /api/auth/me`, now naming that household. `403` when you are not a member of it; `409` for an API token |
| GET | `/api/household` | viewer and above | | `{id, name, created_at, role}` |
| PATCH | `/api/household` | admin and above | `{name}` | the same shape, renamed |
| GET | `/api/household/members` | member and above | | `[{user_id, username, display_name, role, joined_at}]`, earliest to join first |
| PATCH | `/api/household/members/{user_id}` | admin and above | `{role}` | the member. `403` when your role may not do that (§1.26.2), `404` no such member, `409` the only owner |
| DELETE | `/api/household/members/{user_id}` | admin and above | | `204`. `400` when it is you (leave instead), `403`, `404`, `409` as above |
| POST | `/api/household/leave` | viewer and above | `{household_id}` | `204`. `409` when you are its only owner, or `household_id` is not the household this request works in |
| GET | `/api/household/invites` | admin and above | | the pending invites, newest first: `[{id, email, role, created_at, expires_at, invited_by_user_id}]`. Never a token |
| POST | `/api/household/invites` | admin and above | `{email, role}` (`role` defaults to `member`) | `201`: an invite as listed, plus `token` and `url`, shown this once. `422` for an address that is not one, or `role: "owner"` |
| DELETE | `/api/household/invites/{id}` | admin and above | | `204`, also for one already withdrawn or expired. `404` an id not in this household, `409` already accepted |
| POST | `/api/household/export` | owner | | `202`: an export, `status: "pending"` (§1.26.4). `409` when one of yours is still pending or running |
| GET | `/api/household/exports` | owner | | your exports of this household that have not expired, newest first |
| GET | `/api/household/exports/{id}` | owner | | one export. `404` for one that is not yours or not in this household |
| GET | `/api/household/exports/{id}/download` | owner | | `200` `application/zip`, as an attachment. `404` as above, `409` not ready, `410` expired |
| DELETE | `/api/household` | owner | `{name}`, the household's exact name | `202` `{id, erasing_at}`: the erasure has started (§1.26.5). `422` when the name does not match, `409` for household 1 while legacy files remain |
| POST | `/api/invites/preview` | anyone signed in | `{token}` | `{household_name, role, expires_at}`: nothing else of the household. `404` unknown token, `410` used, withdrawn or expired |
| POST | `/api/invites/accept` | anyone signed in | `{token}` | `{id, name, role, active}`: you joined, with the invite's role and your recipient there. `403` the invite is for another email, or yours is not verified yet (§1.26.3); `404`, `410` as above, also when the household is being erased; `409` already a member |

Every body refuses fields it does not know (`422`). Each `detail` says what
to do next. "Owner" routes need the `owner` role in the household the request
works in; an admin gets the role refusal of §1.9.6.

### 1.26.1 Switching

`POST /api/auth/active-household` records the household on the browser
session (`sessions.active_household_id`); every later request of that
session works in it. Only a member switches to a household. An API token
was issued for one household and keeps it, so it gets a `409`: create a
token while working in the household you want. A household you created or
joined is not switched to for you.

### 1.26.2 Who manages whom

| Your role | May change the role of, or remove | May grant |
|-----------|-----------------------------------|-----------|
| owner | anyone, other owners included | any role, owner included |
| admin | members and viewers | admin, member or viewer |
| member, viewer | no one (the route policy refuses first) | |

Whatever the roles, a household always keeps an owner: the last owner
cannot be demoted, removed or leave (`409`; make someone else an owner
first). The check holds under concurrent requests: it runs under a
transaction lock per household, so two owners leaving at once leave one
owner, not none.

Removing a member, or leaving, revokes that user's API tokens and MCP
connections (OAuth grants and their tokens) for the household, and those
tied to no household; a browser session working in it forgets it and works
in the user's only remaining household, if there is one. Their other
households' tokens are untouched.

### 1.26.3 Invites

An invite carries a 256-bit random token. The create response shows it, and
`url`, the link to pass on (`/invite#token=...`, absolute when
`LIBRARY_PUBLIC_BASE_URL` is set; the token is in the fragment, which
browsers never send to a server). Library keeps only its SHA-256 and never
shows the token again. When mail is on, the link is also mailed to the
invite's address after the response ([accounts.md §1.3](accounts.md)). An
invite is pending for seven days, until it is accepted, or until an admin
withdraws it.

A household makes at most 20 invites a day, and one address gets at most 3
a day from all households together. Over either, `POST
/api/household/invites` answers `429` with `Retry-After` and makes no
invite, so nothing is mailed.

The invitee is not a member yet, so the token goes in the request body,
never the path, and the preview answers with the household's name and the
role only. An account with an email accepts only an invite for that address,
once it is verified; an account with no email accepts by token alone
([accounts.md §1.4](accounts.md)).

### 1.26.4 Exports

`POST /api/household/export` starts a background job and answers at once
with the export:

```json
{"id": 12, "status": "pending", "created_at": "2026-12-03T10:00:00Z",
 "finished_at": null, "expires_at": "2026-12-10T10:00:00Z",
 "size_bytes": null, "error": null}
```

`status` moves from `pending` to `running`, then to `ready` (with
`finished_at`, `size_bytes`, and `expires_at` seven days after it finished)
or `failed` (with `error`, the kind of failure and nothing of the data).
Poll `GET /api/household/exports/{id}`; then download it from
`GET /api/household/exports/{id}/download`, which serves
`library-household-<h>-export-<id>.zip`. An export is the exporter's alone:
another owner of the household gets `404` for it, as for an id no export has.
After `expires_at` the download is `410`, and a daily job deletes the file and
the row.

The zip holds:

| Path | What |
|------|------|
| `manifest.json` | `format` (1), `household_id`, `exported_at`, `exported_by_user_id`, the row count of each table, the file count, and what was left out |
| `household.json` | `{id, name, created_at}` |
| `members.json` | `[{user_id, username, display_name, role, joined_at}]` |
| `data/<table>.jsonl` | one JSON object per row of each of the household's tables, every column by name. Dates and times are ISO 8601, amounts strings |
| `files/originals/...`, `files/derived/...` | the household's stored originals and derived files, by the paths they have under its storage root |

Left out: other members' Ask conversations and saved views (only the
exporter's are in), embeddings and full-text search vectors (derived, and
rebuilt on import), invite tokens' hashes, and the list of exports.

### 1.26.5 Erasing a household

`DELETE /api/household` with `{"name": "<the household's name>"}`, exactly
as `GET /api/household` gives it, erases the household the request works in.
A name that does not match is a `422`, `{"detail": "The name you typed does
not match this household's name, so nothing was erased. Type it exactly as
it is shown."}`.

The answer is `202 {"id": 7, "erasing_at": "..."}`. From then on the
household is gone for its members (§1.9.5): it is not listed, it cannot be
worked in or switched to, and an invite to it cannot be accepted. A
background job deletes its jobs, rows, files, memberships and the household
itself, and revokes its members' tokens and MCP connections for it
([admin.md §1.1.5](admin.md) has the steps). It cannot be undone.

For household 1, while files from before households had storage roots remain
(`library storage adopt-legacy --check` fails), the answer is `409` and
nothing changes.

### 1.26.6 AI spend and the monthly cap

Every model call is a row of the AI spend ledger, and each household has a
monthly cap ([llm-backends.md §9](llm-backends.md)). Amounts are US dollars;
the month is the calendar month in Amsterdam time (`Europe/Amsterdam`), not
UTC. A household may also have a daily cap (`households.daily_ai_cap_usd`;
only the public demo's has one). These routes neither show nor set it, and
over it Ask and chart drafting answer the `429` of §1.11 naming today.

`GET /api/household/ai-usage` (a member or above) answers for the household
the request works in:

```json
{
  "household_id": 1,
  "month": "2026-12",
  "cap_usd": 5.0,
  "cap_is_default": true,
  "settled_usd": 1.2345,
  "reserved_usd": 0.06,
  "remaining_usd": 3.7055,
  "by_surface": [
    {"surface": "extraction", "calls": 41, "settled_usd": 0.9, "reserved_usd": 0.0}
  ]
}
```

`settled_usd` includes reservations the sweep charged at their estimate
(llm-backends.md §9.2). `remaining_usd` is the cap less settled and reserved
spend, never below 0.
`cap_is_default` says the cap is `LIBRARY_HOUSEHOLD_MONTHLY_AI_CAP_USD`
because the operator set none for the household. `by_surface` lists only
surfaces with a call this month, in name order.

`GET /api/admin/ai-usage` (the operator) answers for the instance:

```json
{
  "month": "2026-12",
  "default_cap_usd": 5.0,
  "households": [
    {"household_id": 1, "name": "Home", "cap_usd": 5.0, "cap_is_default": true,
     "settled_usd": 1.2345, "reserved_usd": 0.06, "remaining_usd": 3.7055}
  ],
  "eval_usd": 0.42
}
```

Every household is listed, and so is any erased household whose spend this
month remains (its `name` is `null`). `eval_usd` is this month's spend of the
evaluation commands, which belong to no household.

`PATCH /api/admin/households/{household_id}/ai-cap` (the operator) with
`{"monthly_ai_cap_usd": 20.0}` sets that household's cap; `null` puts it back
on the default. The answer is `200` with the household's entry, as in the
operator's list. A negative cap or an unknown field is a `422`, and a
household that does not exist a `404`.

### 1.26.7 PDF passwords

Each household keeps its own list of passwords to try on an encrypted PDF it
uploads or mails in ([ingestion.md](ingestion.md), "PDF unlock"). One
household's passwords are never tried on another household's document.

`PUT /api/household/pdf-passwords` (a household admin) with
`{"passwords": ["first", "second"]}` makes these the household's whole list,
in the order to try them; `[]` clears it. A password given twice is stored
once. The answer is `200` with `{"count": 2}`. Each password is stored
encrypted with the instance's `LIBRARY_SECRET_KEY` and is never returned by
any route. Two admins saving at once take turns: the later list wins.

| Status | When |
|---|---|
| `422` | a blank password, one over 256 characters, more than 50, or an unknown field; each error in `detail` has its `loc`, `msg` and `type` but, unlike every other route's `422`, no `input`, so a refused password is not sent back |
| `503` | `LIBRARY_SECRET_KEY` is not set, so nothing can be stored; the list stays as it was |

`GET /api/household/pdf-passwords` (a household admin) answers
`{"count": 2}`: how many there are, never what they are.

### 1.26.8 Mail-in address and allowed senders

Each household has its own address on the instance's mail dropbox, and its
own list of senders it takes mail from ([ingestion.md](ingestion.md),
"Household: each has its own address"). All three routes answer the same
body:

```json
{
  "enabled": true,
  "address": "dropbox+<26 characters>@example.com",
  "previous_address_until": null,
  "senders": ["a@example.org", "b@example.org"]
}
```

- `enabled`: mail-in works on this instance: `LIBRARY_EMAIL_HOST`,
  `LIBRARY_EMAIL_ADDRESS` and `LIBRARY_SECRET_KEY` are all set. When it is
  `false`, `address` is `null`.
- `address`: where the household's members forward mail to.
- `previous_address_until`: after a rotation, when the old address stops
  routing mail (ISO 8601, UTC); `null` otherwise.
- `senders`: the household's allowed senders, lowercased and sorted. Mail
  from these, or from a member's verified account email (not a viewer's,
  [ingestion.md](ingestion.md)), passes; mail from anyone else is held for
  review as `sender_unknown`. Members' addresses are not listed here.

`GET /api/household/email` (any member, a viewer included): a household with
no address yet gets one on this read, when `enabled`. The public demo's
household never gets one, so `address` stays `null` there, and demo accounts
are refused the route (§1.9.6).

`POST /api/household/email/rotate` (a household admin), no body: a new
address. The old one keeps routing mail for 7 days. `503` when mail-in is not
set up.

`PUT /api/household/email/senders` (a household admin) with
`{"senders": ["a@example.org"]}` makes these the whole list; `[]` clears it.
Case and duplicates are folded. `422` for an unknown field, more than 100
senders, or an entry that is not a plain address of at most 254 characters
(no display name, no spaces). Both writes take the expected-household header
of §1.9.5.

### 1.26.9 Storage and the quota

Each household may keep at most so many bytes and so many documents, its
trash included ([admin.md §1.1.7](admin.md)). `0` is no limit.

`GET /api/household/storage` (a member or above) answers for the household:

```json
{
  "household_id": 4,
  "name": null,
  "used_bytes": 1830000000,
  "documents": 2140,
  "max_bytes": 5000000000,
  "max_documents": 10000,
  "bytes_is_default": true,
  "documents_is_default": true
}
```

`*_is_default` is `true` when the limit is the instance's setting rather than
one the operator set for the household. `GET /api/admin/storage` (the
operator) answers `{default_max_bytes, default_max_documents, households}`,
with an entry in the shape above, its `name` filled in, for every household.

`PATCH /api/admin/households/{household_id}/storage-quota` (the operator) with
`{"storage_quota_bytes": 20000000000, "document_quota": null}` sets that
household's limits: a number (`0` for none), or `null` for the default. Both
fields are required. The answer is `200` with the household's entry. A
negative limit or an unknown field is a `422`, and a household that does not
exist a `404`. Lowering a limit removes nothing.

## 1.27 Statistics — `GET /api/stats/documents-over-time`

How many documents the household added, or dated, in each period: the series
behind the documents-added chart, and the same one Ask and MCP answer from
(`structured_query.count_over_time`). Read-only. **Who may call it:** any
member of the household, a viewer and a demo account included. The route
counts only the active household's documents ([§1.9.5](#195-household)).

Query parameters (all optional). Any other parameter is a `422`, not ignored.

| Parameter | Values | Meaning |
|-----------|--------|---------|
| `interval` | `month` (default), `week`, `day` | The period. Months and ISO weeks (Monday first) are calendar periods in Europe/Amsterdam. |
| `date_field` | `added` (default), `document_date` | What is counted by. `added` is when the document entered the archive (`created_at`; for a Paperless import, its Paperless added date), `document_date` the date on the document. |
| `split` | `source` | Adds `by_source` to each row. |
| `date_from`, `date_to` | ISO dates | Inclusive window on the counted field. Without them the series starts at the earliest period with a document and ends at the current period (`added`) or the latest dated one (`document_date`). |
| `kind` | kind slug | Only documents of this kind. |
| `source` | `upload`, `email`, `inbox`, `import`, `note`, `api`, `mcp` | Only documents that came in this way. |

```json
{
  "result_type": "count_over_time",
  "rows": [
    {"period": "2031-01", "period_start": "2031-01-01", "count": 1, "by_source": {"email": 1}},
    {"period": "2031-02", "period_start": "2031-02-01", "count": 0, "by_source": {}}
  ],
  "coverage": {"matched": 2, "included": 2, "excluded": {}, "needs_review": 0},
  "timeline": {"date_field": "added", "interval": "month", "time_zone": "Europe/Amsterdam",
               "first_period": "2031-01", "last_period": "2031-02", "partial_last_period": false}
}
```

- Every period from the first to the last is a row; an empty one has
  `count: 0`. `period` is `YYYY-MM`, `YYYY-Www` or `YYYY-MM-DD`.
- `by_source` is present only with `split=source`, and leaves out sources
  with no documents in the period.
- `coverage.excluded` names what the rows leave out and why:
  `no_document_date` (with `date_field=document_date`), `over_limit` (at most
  400 periods are returned, the most recent) and `filtered_review_status`.
  `included` plus the excluded counts equals `matched`.
- `timeline.partial_last_period` is true while the last period includes today,
  so its count is still growing.
- **Errors.** `401` signed out; `403` with no household; `422` for a value
  outside the tables above, an unparseable date, a `date_from` after
  `date_to` (which would otherwise answer with no rows), or an unknown parameter
  (`{"detail": [{"type": "extra_forbidden", "loc": ["query", "date_form"], ...}]}`).
