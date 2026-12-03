# Admin role & admin views

**Status:** active. **Last updated:** 2026-12-03 (§1.2.1: a new household's only recipient is its founder's; §1.2.4: a user has a recipient in each household they belong to, at most one each, and dual-name matching looks only at the members of the document's household). Earlier the same day (§1.2.1, §1.2.3: projects, matters, recipients, senders and kinds belong to a household, their names and slugs are unique within it, and a new household starts with the default kinds and facet vocabulary; §1.2.2: the taxonomy and currency locks are per household). Earlier the same day (§1.2.5, §1.2.6: the currency list, the rename and the FX status list count and rewrite only the household's documents). Earlier the same day, §1.1: the admin routes also need a household; and §1.2.2: a user created with `POST /api/admin/users` joins household 1. Earlier entries are in this file's history.
**Last verified:** 2026-12-03 — method: partial, scoped to §1.2.1's new-household sentence and §1.2.4's pairing paragraph and its first two items. Read `extraction/apply.py` (`get_or_create_user_recipient`, `_match_user`), `api/admin/users.py` (`create_user`, unchanged: it adds the household 1 membership before linking the recipient), `cli.py` (`user add`), `households/seed.py` and migration 0053; ran `tests/test_identity_matching.py`, `tests/test_household_seed.py`, `tests/test_admin_api.py`, `tests/test_cli.py`, both isolation passes and the full backend suite. The rest carries its earlier verifications forward.
**Covers:** src/library/api/admin/users.py, src/library/auth/deps.py

The library is a multi-user "named family accounts over one shared library"
(see [architecture.md](architecture.md) §1.5). On top of that, a single boolean
role — **admin** — gates a handful of cross-cutting operations and an
admin-only views surface. Everything below admin is an ordinary authenticated
user.

## 1.1 The role

`users.is_admin` (BOOLEAN, default `false`; migration `0014`). Surfaced on
`GET /api/auth/me` so the frontend can show/hide admin affordances. There is no
finer-grained RBAC — it is deliberately one bit.

Enforcement is the `require_admin` FastAPI dependency
(`src/library/auth/deps.py`). It layers on `current_user`, and runs after
`current_household`, like every data route ([api.md §1.9.5](api.md)), so:

- anonymous → **401**,
- authenticated, but in no household → **403** (or **409** when in several
  and none is chosen), whether admin or not,
- authenticated non-admin → **403**,
- admin → allowed.

### 1.1.1 Making a user an admin

Admins are created from the host (there is no self-service signup):

```bash
# promote an existing user (this is how `john` becomes admin in production)
library user set-admin john
# revoke
library user set-admin john --revoke
# or create one directly
library user add alice --admin
```

`library user list` shows each account's role and active state.

`library user add` and `library user passwd` check the password against the
same policy as the admin API ([api.md §1.9](api.md)). A password that fails
prints a `warning:` with the reason and is saved anyway.

## 1.2 What admin gates

### 1.2.1 Project and matter mutations

Projects and business **matters** (§1.2.7) belong to a household and are
shared by its members, so changing one affects everyone in that household and
no one outside it. A slug is unique within its household: two households can
each have a project `renovation`, and each sees only its own.
`POST`/`PATCH`/`DELETE /api/projects*` and `/api/matters*` require admin;
`GET /api/projects*` and `GET /api/matters*`
stay open to all authenticated users (they still filter and assign documents).

That gate does **not** stop creation by use. Any authenticated user can create
a new project or matter by naming one that does not exist yet: the document
edit path (`documents_service.apply_document_update`, reached from
`PATCH /api/documents/{id}`, an Ask metadata edit and the MCP
`update_document_metadata` tool) resolves each name through
`get_or_create_project` / `get_or_create_matter`. Only the dedicated
`/api/projects*` and `/api/matters*` write routes, and so changing or deleting an
existing one, are admin-only.
Ordinary per-user or recoverable actions (document soft-delete, notes, uploads,
settings, ask threads) remain open to all authenticated users — only globally
shared, destructive, or administrative operations are gated.

### 1.2.2 The admin API (`/api/admin/*`)

All under `require_admin`:

| Endpoint | Returns |
|---|---|
| `GET /api/admin/system` | app version + git sha, redacted operational config, deployment topology, live DB stats (documents by status, users, job-queue depth, total extraction spend) |
| `GET /api/admin/architecture` | `docs/architecture.md` + `docs/ingestion.md` as markdown (rendered client-side) |
| `GET /api/admin/coverage` | backend + frontend coverage % vs gate, plus per-file detail (file counts, lowest-covered files), from the CI-baked summary (§1.4) |
| `GET /api/admin/users` | every user (role + active state, no secrets) |
| `POST /api/admin/users` | create a user (optionally admin); also links a recipient (§1.2.4) and adds them to household 1, as an owner when created as admin, else as a member. The password must pass the policy in [api.md §1.9](api.md) (15 to 64 characters, not a common or breached password); one that fails gets a `422` whose `detail` says why, and the Users panel shows it |
| `PATCH /api/admin/users/{id}` | promote/demote and activate/deactivate |
| `DELETE /api/admin/users/{id}` | delete a user (guarded: not yourself, not the last admin) (§1.2.4) |
| `POST /api/admin/recipients` | create a recipient (dedupes case-insensitively) (§1.2.3) |
| `PATCH /api/admin/recipients/{id}` | rename a recipient, or merge it into another (§1.2.3) |
| `DELETE /api/admin/recipients/{id}` | delete a recipient, reassigning its documents first (§1.2.3) |
| `POST` / `PATCH` / `DELETE /api/admin/senders[/{id}]` | senders: create / rename-or-merge / reassign-then-delete — identical contract to recipients (§1.2.3) |
| `PATCH` / `DELETE /api/admin/kinds/{slug}` | kinds (slug-keyed): rename the display name only (no merge), or reassign-then-delete by slug (§1.2.3) |
| `GET /api/admin/currencies` | distinct currency codes in use, with document counts (§1.2.5) |
| `POST /api/admin/currencies/normalize` | rename a currency code across the whole store (§1.2.5) |
| `GET /api/admin/fx-rates` | FX-rate seeding status per in-use currency (§1.2.6) |
| `POST /api/admin/fx-rates` | seed an FX rate (live fetch or manual entry) so conversion resolves (§1.2.6) |

The system config view only exposes a curated, secret-free subset of settings —
never API keys, passwords, or internal URLs. All reference-entity mutations
(senders/kinds/recipients) and currency normalisation serialise on transaction-scoped
advisory locks (kinds/senders/recipients share one; currency uses its own) so
concurrent admin edits can't interleave. Both locks are per household: each
is taken as the two-key form `pg_advisory_xact_lock(key, household_id)`, so
two households' edits never wait on each other. The user-account mutations
keep an instance-wide lock of their own, since accounts belong to no
household.

**Last-admin protection:** `PATCH` refuses (409) any change that would leave
zero active admins, so an admin cannot lock everyone out. Deactivating a user
also revokes their sessions, API tokens and OAuth connected apps (same as
`library user disable`).

### 1.2.3 Recipient (metadata) management

Recipients, senders and kinds belong to a household and are shared by its
members, so curating them (fixing typos, folding duplicates, removing dead
entries) is admin-only. A recipient or sender name, and a kind slug, is unique
within its household, not across the instance: a rename collides, or merges,
only with a row of the same household, and a reassignment target must be in
the same household too (another household's id or slug is answered as
unknown). A new household starts with the default kinds (the fifteen
`extraction/schema.py` lists) and the shipped facet vocabulary
([facets.md](facets.md) §2), seeded by
`library.households.seed.seed_household`; it starts with no senders, tags,
projects or matters, and with no recipient but its founding member's, when
it is seeded with one. Two endpoints back the
**Metadata** admin tab (§1.3); the services live in `library/taxonomy.py` and own
their own transaction (a single commit per call). Document counts here exclude
soft-deleted documents (matching `GET /api/recipients`), but every reassignment
moves **all** rows — soft-deleted included — so nothing is left orphaned by the
`recipient_id` FK's `ON DELETE SET NULL`.

**Rename / merge** — `PATCH /api/admin/recipients/{id}` with `{name, merge?}`:

- The name is trimmed; a blank name is rejected (`400`).
- The collision check is **case-insensitive and excludes the recipient itself**,
  so a pure casing change (e.g. `john` → `John`) renames in place rather than
  reporting a self-collision.
- If the new name matches **another** recipient and `merge` is not set, the call
  returns `409` whose flat (top-level) body carries the target's `target_id`,
  `target_name`, and `target_document_count` so the UI can warn before merging.
- Re-sending with `merge=true` reassigns this recipient's documents onto the
  target and deletes this recipient (the target row is returned).

**Reassign-then-delete** — `DELETE /api/admin/recipients/{id}` with an optional
`reassign_to` query param that is **three-state**:

- **omitted** — a recipient with zero documents is deleted outright; an in-use
  recipient returns `409` (`document_count`) rather than silently nulling FKs.
- **`reassign_to=<id>`** — move this recipient's documents to that recipient,
  then delete. Targeting itself is `400`; an unknown target is `404`.
- **`reassign_to=`** (empty / `null`) — clear the recipient on its documents
  (set to NULL), then delete.

These mutations move the FK directly; they bypass per-document
`extra["user_edited_fields"]` locks (the recipient row is being deleted, so its
documents must move regardless). After any mutation the frontend refreshes the
shared taxonomy cache so other views' recipient dropdowns/filters update.

**Senders and kinds** get the same treatment from the same Metadata tab.
**Senders** (`POST/PATCH/DELETE /api/admin/senders`) are id-keyed and behave
exactly like recipients (create/dedupe, rename-or-merge, reassign-then-delete;
`Document.sender_id` is `ON DELETE SET NULL`). **Kinds**
(`PATCH/DELETE /api/admin/kinds/{slug}`) are keyed by their stable `slug`,
unique within the household: rename edits the **display name only** (the slug never changes, and a
name collision with another kind is refused — there is no kind merge), and
delete reassigns documents to another kind **by slug**. Create for kinds stays on
the public `POST /api/kinds`. Deleting any reference row never deletes documents
— it only nulls their pointer.

### 1.2.4 Users ↔ recipients (auto-link, dual-name matching, delete)

Each user is paired with a **recipient** (the "who a document is addressed to"
lookup, §1.2.3) in each household they belong to, via `recipients.user_id`
(nullable FK → `users.id`, `ON DELETE SET NULL`, migration `0020`), at most one
per household (`UNIQUE (household_id, user_id)`, migration `0053`). This lets
one recipient row stand in for a member under either of their names, and a
user in two households has a recipient in each.

- **Auto-create on user create.** `POST /api/admin/users` (and `library user
  add`) upsert a recipient named by the user's **display name** — falling back
  to the **username** when the display name is empty — and link it via
  `user_id`, in the household the user joins. If a recipient with that name
  already exists there *unlinked*, it is adopted (its `user_id` is set) rather
  than duplicated. No recipient is made in a household the user is not a
  member of.
- **Dual-name matching at ingestion.** When extraction resolves a document's
  recipient, a name matching the **username OR display name** of a member of
  the document's household (case-insensitive) resolves to that member's
  recipient in the household (created or adopted as needed). A user of
  another household never matches; when two members match, the lower user
  id wins. So a document addressed to `john` and one addressed to
  `John Smith` both land on the same recipient when that user has username
  `john` / display name `John Smith`. A name that matches **no** user is created
  as a plain recipient **only when the extraction is high-confidence** (rung 1 of
  the recipient ladder — see ingestion.md, "Applying results"); a low-confidence
  unmatched name is dropped so it can't seed a junk row. The manual PATCH edit
  path still creates unconditionally.

**Delete a user** — `DELETE /api/admin/users/{id}`:

- Deleting **yourself** is rejected (`400`) — an admin cannot remove their own
  account out from under their session.
- Deleting the **last active admin** is rejected (`409`), mirroring the
  last-admin `PATCH` guard, so the deployment can never be left without an
  admin. The guard is serialised by the same advisory lock as role changes.
- A user's linked recipient **survives** the delete — the `ON DELETE SET NULL`
  FK just unlinks it (`user_id` → NULL), so documents addressed to that person
  stay addressed. Deletion of the user row itself is irreversible (sessions and
  API tokens cascade away with it).

### 1.2.5 Currency normalisation

Currency is a free-text `CHAR(3)` code carried by `documents`, not a reference
table, so it can't just be CRUDed. The Metadata tab's **Currencies** card lists
the distinct codes the household uses (`GET /api/admin/currencies`) and offers a
**normalise** action (`POST /api/admin/currencies/normalize`,
`{from_code, to_code}`) that renames a code across the household's documents at
once, in one transaction under a dedicated advisory lock. Both work in the
household the request works in: the counts are that household's documents, and
a rename leaves every other household's documents on the old code. Who may call
them is still today's admin bit (§1.1).

- **Plain rewrite** — a single `UPDATE documents` of the household's documents.
  `counts.documents` reports the rows changed.
- **`fx_rates` untouched** — FX rate rows are never merged across codes; if the
  target has no rate row the result flags `fx_rate_missing` so the admin knows FX
  conversion for it is unavailable until a rate is seeded.

There is no longer a conflict case. The rename used to also rewrite
`authored_series`, `authored_series_suggestions` and the `series_insights` cache,
and to **refuse with a `409`** when it would collide in the two user-authored
override tables — a currency was part of series identity, so a rename could
destroy a hand-pinned membership or title. The **code** that read and rewrote
those tables went with the legacy series stack, so the only remaining writer is
`documents` and the operation cannot conflict: the `409` and its conflict list
are gone from both the route and the UI. The tables themselves were dropped by
migration 0038 shortly afterwards, see [architecture.md](architecture.md) §1.9 —
so there is now nothing for a rename to collide in even in principle.

Codes are validated as `^[A-Z]{3}$` (upper-cased first); a no-op rename (same
code) is a `400`, and a malformed code a `422`. The admin UI still shows a
confirm step before running — the rewrite spans every document of the household and there is no
per-document undo — and then surfaces the row count and the FX warning. See
docs/api.md §1.18.6 for the exact response shapes.

### 1.2.6 FX rates (seeding conversion)

Cross-currency amounts convert through a stored USD rate (`fx_rates`, base = USD;
`rate_to_base` is the value of one unit in USD). A **single** row per currency is
enough — `library.fx` falls back to the nearest-date rate for any document. The
Currencies card's **FX rates** subsection (`GET /api/admin/fx-rates`) lists every
code the household uses, with its count of the household's documents and its
status (the rates themselves are instance-wide reference data): **base** (USD, always 1.0, never seeded), a seeded
**rate + as-of date** (with a *Refresh*), or **No rate** with two ways to seed
one (`POST /api/admin/fx-rates`, upsert on `(currency, as_of)`, today by default):

- **Fetch rate** (`source: "live"`) — pulls the current rate from a keyless
  provider (`open.er-api.com`, config `fx_api_url`/`fx_api_timeout_s`), inverting
  its USD→X rate to USD-per-unit.
- **Enter manually** (`source: "manual"`) — type the USD-per-unit rate. This is
  also the automatic fallback: if the live fetch fails or the provider doesn't
  list the code (a `502`), the manual form opens with the error.

USD is refused (it is the implicit base). See docs/api.md §1.18.7 for shapes.

### 1.2.7 Business matters (curating the vocabulary)

A **matter** is an evergreen subject category — car insurance, health insurance,
subscriptions — a document may belong to any number of. Unlike tags or projects,
matters are filled **automatically**: a per-document LLM classifier auto-files
each document into the matters it clearly belongs to (see docs/ingestion.md,
"Matter classification"). Admins own the vocabulary the classifier chooses from.

Matters are managed from the dedicated **`/matters`** page (a route of its own,
not one of the `/admin` tabs). The page itself is **not** admin-gated — every
authenticated user can browse matters and their counts — but the write
affordances are `v-if="isAdmin"` in the view and the endpoints behind them are
`require_admin`, so the gate is real on the server, not just hidden in the UI.
Backed by `POST/PATCH/DELETE /api/matters` (docs/api.md §1.22). You can:

- **Create** a matter (name + optional `hint`).
- **Rename** it — the slug is immutable, so the `?matter=` filter and any saved
  links survive the rename.
- **Edit its `hint`.**
- **Archive** it (hidden from the pickers and the classifier's vocabulary, but
  membership and links are preserved) or **delete** it (memberships cascade away;
  the documents themselves are untouched).

**The `hint` field** is free text describing what belongs in the matter, and it
is fed verbatim to the classifier (as `slug: name — hint`) to decide membership.
A precise hint ("Motor insurance policies, renewals, claims") files documents
more accurately than a bare name.

**Writing good hints.** The `hint` is the classifier's primary instruction, so
the fastest way to improve accuracy is to make each hint state what belongs *and*
what does not. Precision problems ("car purchases and fines landing in Car
insurance") are usually fixed two ways: give the hint explicit **exclusions**
("motor insurance policies, premiums, renewals, claims — NOT purchases,
servicing, fines, or road tax"), and add the **sibling category** those documents
actually belong to (a "Car / Vehicle" matter) so the model has a correct home for
them instead of the nearest bucket.

**Operational workflow — re-file after a vocabulary change.** The classifier only
runs automatically at ingest, so an existing corpus does not react to a
newly-added matter or an edited hint on its own. After adding/renaming a matter or
changing a hint, re-file existing documents with the CLI:

```bash
# report how many documents would be queued, without enqueuing
library sweep-matters --dry-run
# queue every not-yet-classified document (the default, merge/add-only)
library sweep-matters
# re-classify EVERY non-deleted document, ADD-only (won't undo a wrong membership)
library sweep-matters --all
# re-file from scratch: REPLACE auto-assigned matters with a fresh prediction
library sweep-matters --reclassify
```

Which flag to use:

- **default** — only never-classified documents, merge mode (add-only). For a
  first run or picking up stragglers.
- **`--all`** — the whole corpus, still merge mode. Adds newly-applicable matters
  but **cannot remove** an earlier wrong one.
- **`--reclassify`** — the whole corpus in **replace** mode: each document's
  auto-assigned matters are cleared and re-predicted. **This is the flag for
  correcting mistakes** — the tuning loop is *sharpen a hint → `sweep-matters
  --reclassify` → inspect the homepage buttons → repeat*.

In every mode, a document whose matters were set by hand (via the document
editor) is skipped, so `--reclassify` only ever re-files auto-assigned
memberships and never overwrites your manual curation. The worker must be running
to do the work — the command only enqueues the jobs.

## 1.3 The admin views (frontend)

A single `/admin` route (`AdminView.vue`), reachable from an admin-only sidebar
link, with five tabs backed by the endpoints above: **System**, **Architecture**
(markdown → sanitised HTML via the shared marked + DOMPurify pipeline),
**Coverage**, **Users** (promote/demote/activate + create + delete, with inline
last-admin error handling; each row offers a two-step **Delete** confirm except
your own, which shows "You" instead), and **Metadata** — three
`TaxonomyCrudPanel`s (senders, recipients and kinds, §1.2.3) plus the
**Currencies** card and the **FX rates** subsection (§1.2.5, §1.2.6). Each
recipient row has an inline **Rename** (revealing a merge prompt on a `409`
collision) and an inline **Delete** (with a reassign-target picker for in-use
recipients); senders behave the same way, and kinds are rename-only. The router's `authGuard` redirects non-admins away from
`meta.adminOnly` routes, so the page is unreachable without the role even by deep
link.

## 1.4 Test-coverage pipeline

Coverage figures only exist as CI artifacts, not at runtime, so CI bakes them
into the image:

1. The backend and frontend jobs produce `coverage.json` and
   `frontend/coverage/coverage-summary.json`.
2. The image build job runs `scripts/coverage_summary.py` to merge them into a
   single `coverage-summary.json`, written into the build context. Each side
   (`backend`, `frontend`) carries its headline `pct` and `threshold` plus
   per-file detail: `files_total`, `files_below_gate`, and `worst_files` (the
   up-to-`MAX_WORST_FILES` lowest-covered files, ascending, each `{path, pct}`).
   **The two sides gate at different numbers**: backend **93%**
   (`fail_under` in `pyproject.toml`), frontend **85%** lines/statements/functions
   and 75% branches (`frontend/vitest.config.ts`). The backend figure was
   re-baselined from 85 once its coverage tracer was corrected — SQLAlchemy's
   asyncio layer runs ORM work inside a greenlet and the old C tracer lost
   coverage across the switch, so async handler bodies read as uncovered and the
   real total was ~6 points higher than reported. At 85 the gate had ten points
   of slack. The correction is now `core = "sysmon"` in `pyproject.toml`, not
   the `concurrency = ["greenlet", "thread"]` it originally shipped as: both
   report the same 95%, but declaring a concurrency mode forces the C tracer and
   made the backend suite take ~75% longer (551s against 310s over the full
   suite). `tests/test_coverage_config.py` guards the setting, since losing it
   changes no test result and shows up only in CI wall clock.
   The summary also carries `test_types` — the four kinds of test the CI
   pipeline runs (`backend`/`frontend` unit suites with line coverage, plus
   `e2e` (Playwright) and `compose-smoke`, which are pass/fail gates with no line
   coverage; `has_coverage` distinguishes them). The top level also has
   `generated_at` and `git_sha`. Older summaries without `test_types` or per-file
   detail still validate (those fields default to empty/null).
3. The `Dockerfile` `COPY`s it to `/app/coverage-summary.json` (the default
   `LIBRARY_COVERAGE_SUMMARY_PATH`) and sets `LIBRARY_GIT_SHA` from a build arg.
4. `GET /api/admin/coverage` reads that file; when absent (local dev) it reports
   `available: false`. The Coverage view renders one card per CI **test type**
   (in pipeline order): the two unit suites show the headline %, a gate
   **Pass / Below gate** badge, file counts and the lowest-covered files; `e2e`
   and `compose-smoke` show what they exercise and a **CI gate** badge (no line
   coverage). A footer records when/which build produced the numbers.

## 1.5 Configuration

| Setting (env `LIBRARY_*`) | Default | Purpose |
|---|---|---|
| `git_sha` | unset | build commit, shown in the System view (set by the image build) |
| `coverage_summary_path` | `coverage-summary.json` | where `GET /api/admin/coverage` reads from |
| `docs_dir` | `docs` | where the Architecture view reads markdown from |
