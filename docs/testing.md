# Testing

**Status:** active. **Last updated:** 2026-12-23 (`test_consume.py` is now `test_inbox.py`). Before that, 2026-12-22 (§1.6: a second audit hold, pillow on 13.0.0). Before that, 2026-12-13 (§1.7, new: the backend suite runs as three CI shards, split by `tests/sharding.py` and checked by `scripts/check_shards.py`; §1.5: the bypass pass runs in the shard holding `tests/isolation`; earlier the same day, §1.3: `POST /api/documents/{id}/findings/resolve` and `/findings/reopen`, `HOUSEHOLD` 93, 186 keys, 174 `/api` pairs; the new probes in `recipes_documents.py`). Before that, 2026-12-07 (§1.3: `GET /api/stats/documents-over-time`, `HOUSEHOLD` 91, 184 keys, 172 `/api` pairs; the bypass-pass list: the MCP `documents_over_time` tool and that route, 18 MCP tools). Before that, 2026-12-05 (§1.3: the two demo-login routes, `PUBLIC` 20; the counts the storage-quota routes had already moved, `HOUSEHOLD` 90 and `OPERATOR` 18; 183 keys, 171 `/api` pairs). Before that, 2026-12-04 (§1.6: the `dependency-audit` job; §1.1 and §1.2: no `STRICT` switch; §1.3 and §1.4: the mail-in routes and the empty ledger). Earlier entries are in this file's history.
**Last verified:** 2026-12-23 — method: partial, the renamed test module read against `tests/` and `tests/test_durations.json`. Before that, 2026-12-22 — method: partial, §1.6's allowlist bullet read against the `dependency-audit` job, with `tests/test_ci_workflow.py` passing and both audit commands run locally. Before that, 2026-12-13 — method: partial, §1.7 read against `tests/sharding.py`, the hook in `tests/conftest.py`, `scripts/check_shards.py` and the `backend-shard` and `backend` jobs in `ci.yml`, with `tests/test_sharding.py` and `tests/test_ci_workflow.py` passing and three shards run in parallel locally, checked by `check_shards.py` and their coverage combined. Earlier the same day, §1.3's table and key count checked against `CLASS_COUNTS` and `API_ROUTE_PAIRS` (20, 23, 93, 32, 18; 174 pairs plus the 12 non-`/api` keys) with the classification test and the isolation suite passing. Before that, 2026-12-07 — method: partial, §1.3's table and key count checked against `CLASS_COUNTS` and `API_ROUTE_PAIRS` (20, 23, 91, 32, 18; 172 pairs plus the 12 non-`/api` keys) with the classification test passing, and the new probes in `recipes_documents.py` and `recipes_mcp.py` seen red in the `bypass` pass with the household condition taken out of the series query. Before that, 2026-12-05, partial, §1.3's table and key count checked against `CLASS_COUNTS` and `API_ROUTE_PAIRS` in `tests/isolation/test_route_classification.py` (20, 23, 90, 32, 18; 171 pairs plus the 12 non-`/api` keys) and the storage routes added to `auth/route_policy.py` by #262, with the classification test passing. Before that, 2026-12-04, partial, §1.6 read against the `dependency-audit` job in `ci.yml` and `tests/test_ci_workflow.py`, §1.1 and §1.2 against `tests/conftest.py`, `tests/isolation/conftest.py` and migration 0082, and §1.4's ledger paragraph against `tests/isolation/ledger.py`. The rest carries its earlier verifications forward (in this file's history).
**Covers:** tests/conftest.py, tests/isolation/, tests/sharding.py, scripts/check_shards.py, scripts/test_durations.py

> Purpose
>
> How the backend suite is organised around households, and how it proves that
> one household cannot reach another's data. Read it before adding a route, a
> surface that touches household data, or a test that seeds rows.

## 1.1 The backend suite and households

The backend suite is pytest over a real Postgres (testcontainers, the image
`docker-compose.yml` pins). Most API tests share one migrated database,
`library_api`, emptied after every test that asked for it. Run it with
`uv run pytest`.

Two rules apply to every test:

- **No row lands in household 1 for want of a household.** The database
  default of every `household_id` is the transaction's household (migration
  0082), so a row written with no `household_id` and no household set is
  refused (`NOT NULL`), in the suite as in a deployment.
- **Test-side code works in household 1.** Seed helpers, a test's own
  sessions and production functions a test calls directly run with
  `current_household` set to 1, where the suite's fixtures and seed data live.
  The app under test does not inherit it: `build_test_app` starts each request
  and the lifespan with no household, as a deployment does. A test of an entry
  point that must set its own household (a job, the CLI, the inbox folder,
  the email poll, an MCP tool call) is marked
  `@pytest.mark.no_test_household` and starts with none.

The suite runs under row-level security
([architecture.md §1.5.3](architecture.md)). The app under test (`api_app`,
the clients, and the OAuth apps of `test_mcp_oauth.py` and
`test_ratelimit.py`) connects as `library_app` with `library_system` as its
system role, and so does `worker_database`. A test that reads or writes
through the app role outside a request needs a household: open an ORM
session (the listener sets household 1), or run
`set_config('app.household_id', …, true)` in the transaction first. A plain
connection on the app role with no household sees no rows and cannot
insert. Reading as the owner (`api_database_url`, as `fetch_all` callers
do) is not filtered, and neither is a system session.

The api and the worker refuse to start on the wrong database roles
([deployment.md §1.1.3](deployment.md)), so an app whose lifespan runs must
connect as `library_app` with `library_system` beside it. The `app` fixture
and `tests/test_spa.py` build `create_app()` with no database, whose host
does not resolve; they set `LIBRARY_UNSAFE_SKIP_DB_ROLE_CHECK` so the
lifespan starts anyway.

`create_user` and `seed_document` (in `tests/test_documents_api.py`) take an
optional `household_id`, default 1, and look up or create taxonomy only in
that household. `second_household` adds a household and seeds it as a new
household is (`households.seed.seed_household`: the default kinds and the
facet vocabulary), so it shares every kind slug and facet key with household
1. A fixture that adds a household deletes only that household's rows
afterwards; it never truncates a shared table.

## 1.2 The isolation harness

`tests/isolation/` checks household isolation on a database of its own,
`library_isolation`, created, migrated and seeded once per run (the package's
fixtures are package-scoped). The per-test truncation never touches it.

- **No default household.** The corpus is seeded with no household set, so
  a row that does not name its household is refused by the column default
  (migration 0082) instead of landing in household 1.
- **Households.** Household 1 is a decoy: it keeps what the migrations seed,
  holds one decoy document, and no actor belongs to it. Households A and B
  are seeded as a new household is (`seed_household`), and hold the corpus.
- **Actors.** `a` owns A, `b` owns B, and `m` is a member of both with an API
  token bound to A. `m` also holds an OAuth connection tied to A, with an
  access token of its own (`m_oauth`), which the MCP probes call with as
  well, so the household an OAuth connection is tied to is probed like a
  static token's. None is an operator. Actors call the API with bearer
  tokens. The isolation app runs with OAuth on, as a deployment does
  (`LIBRARY_PUBLIC_BASE_URL` is `https://testserver`).
- **Roles.** A household-admin route reads the caller's membership role.
  A probe of one raises its actors' `member` memberships to `admin` while it
  runs (`recipes.elevated`), and puts them back after; `a` and `b` are owners
  already. The operator flag, `users.is_admin`, is a separate helper
  (`recipes.as_operator`), used only where a probe needs the operator.
- **The twin corpus** (`corpus.py`). B mirrors A row for row: the same sender
  and recipient names, the same tag, kind, project and matter slugs and facet
  key, the same file bytes (so the same `sha256`,
  stored once under each household's root), the same money pair (amount,
  date and reference on a payment due and a payment made), and its own marker
  token in every title, OCR text, comment and note. A probe that confuses the
  households finds the other's marker. Each household also holds a
  soft-deleted document, an email held for review, a page of markdown and two
  derived files (a searchable PDF and a thumbnail) for its letter, each with
  its marker; the decoy holds a held email too.
- **Taxonomy and money twins.** Each household also holds a project and a
  matter its letter belongs to, a facet with one value and an alias, labels on
  its letter and money pair, a pending facet suggestion, a spending chart over
  all its spending, and an email selection trace. A's chart answers with A's
  money pair alone: one payment of 48.00 over two documents.
- **Per-user rows.** Ask threads and saved views belong to a user as well as
  a household. Each household holds one of its owner's and one of M's, so a
  probe as M can tell "M's own row" from "M's row in the household M is not
  working in".
- **Twin pending.** `TWIN_PENDING` in `corpus.py` lists each field B
  cannot share with A while an instance-wide unique stands behind it; B
  would get A's value with a suffix. It is empty: migration 0050 dropped the
  uniques on file hashes, paperless ids and an open hold's Message-ID, 0051
  a chart's name's, and 0052 those on sender and recipient names, tag, kind,
  project and matter slugs and facet keys. Every B value is A's exact value.
- **The app** (`isolation_world`) is `create_app()` bound to the isolation
  database as the pass's role (§1.5), without the built frontend.

## 1.3 Route classes

`route_classes.py` puts every route of the live app in exactly one class. It
derives the classes from the app's own route policy
(`src/library/auth/route_policy.py`, [admin.md §1.1.3](admin.md)), so the two
cannot drift: `PUBLIC` and `SELF` are the policy's own, `viewer` and `member`
routes are `HOUSEHOLD`, `household_admin` and `household_owner` routes
`HOUSEHOLD_ADMIN`, and `operator` routes `OPERATOR`.

| Class | Meaning | Routes |
| --- | --- | --- |
| `PUBLIC` | No sign-in; holds no household's data: signing in, the demo login, the account email and password links, signup and the legal pages | 20 |
| `SELF` | The signed-in user's own account: who am I, sign out, changing its password, deleting it, tokens, OAuth consent, display preferences, its households and invites | 23 |
| `HOUSEHOLD` | One household's data, for any member (some routes only for members who are not viewers) | 93 |
| `HOUSEHOLD_ADMIN` | One household's data, for its admins and owners: members and invites, rename, merge and delete of shared taxonomy, permanent delete, currencies, the PDF passwords, the mail-in address and allowed senders; or for its owners only: export and erasure | 32 |
| `OPERATOR` | The instance: system pages, accounts, LLM backends, FX rate writes, every household's AI spend and cap, every household's storage and quota, and the API docs | 18 |

A route key is `"<METHOD> <path>"`, or `"MOUNT <path>"` for a mounted app.
The 186 keys are the 174 `/api` method and path pairs, `/healthz`,
`/metrics`, the three OpenAPI pages, the six OAuth discovery routes under
`/.well-known/` (the isolation app runs with OAuth on) and the MCP mount.

`tests/test_route_policy.py`, outside the harness, calls every route as a
viewer, a member, an admin, an owner, an operator with no household and an
operator who is a member, and checks each answer against the policy: through
the gate, or refused with the role's `403`. It runs on the suite's own app
and database, and covers a new route as soon as the policy lists it.

`test_route_classification.py` compares the map with the live app in both
directions and pins the count of each class, so a new route without a class
fails. The anonymous sweep in `tests/test_auth.py` reads its exemptions from
the `PUBLIC` class.

The MCP mount is one `HOUSEHOLD` route, but its tools are what touch data,
so the ledger tracks each tool as `mcp.<tool>`. A test checks those ids
against the live tool list.

## 1.4 The ledger

**What it is.** `ledger.py` lists, in `UNSCOPED`, every surface still known or
assumed to let one household reach another's data. A surface is a
`HOUSEHOLD` or `HOUSEHOLD_ADMIN` route key, an MCP tool, or a path no route
reaches on its own (`NON_HTTP_SURFACES`: the event stream's fan-out, recipient
and user matching, payment pairing, file-hash dedup, the storage purge, email
routing, a job's household, the row-level security catalog, the household
export and erasure jobs, and the AI spend cap). It started
with 124 of the 126 surfaces. Row-level security took out the catalog check
and, as probes were written for them, 36 routes of the documents, notes,
comments, held-mail, Ask and saved-views routers, 51 of the taxonomy,
projects, matters, facets, payments, spending, settings and admin routers,
and 16 of the 17 MCP tools there were then. The storage purge left too: its probe passes in
both passes (below). File-hash dedup and the MCP `ingest_document` tool left
once dedup and storage became per household, the two chart-name
collisions once a chart's name became unique per household, and the ten
taxonomy collisions (below) once the taxonomy's names, slugs and keys became
unique per household. User matching (`matching.user`) left once a name or an
address resolved only among the household's members (below). The two jobs
routes left once they filtered on the household each job names in its
arguments, and `GET /api/events` and `sse` once every event named its
household and the broker gave it to that household's streams alone
([jobs-and-notifications.md](jobs-and-notifications.md) §1.2.4).
`email.routing`, the last, left once each household had its own address and
the poll filed a message in the household whose address it was delivered to
(migration 0061). The ledger is empty: `LEDGER_BASELINE` is 0 in both
passes, and `RECIPES_PENDING` is 0.

Until they left, the jobs routes showed another household's jobs (task,
status, document id) and returned another household's job history where an
unknown document returned `[]`, and the event stream gave A's stream, M's and
B's each the other households' document events (id, status and title).

The taxonomy collisions that left: `POST /api/kinds`, `/api/projects`,
`/api/matters`, `/api/facets`, `/api/admin/senders` and
`/api/admin/recipients`, the admin sender and recipient renames,
`PATCH /api/documents/{document_id}` naming a sender, recipient or tag, and
`matching.recipient`. Each refused, with a `409` or a `500`, a name, slug or
key only another household held, because it was unique across the
instance. Migration 0052 dropped those uniques; the per-household ones
beside them (0047) still refuse a duplicate within a household, and
`POST /api/facets` still answers that with the same `409` and message.

`matching.user` leaked because `users` has no household: a username,
display name or forwarding address resolved to another household's user,
lowest id first, and email sender ownership resolved the same way. Matching
now joins `household_memberships` on the household worked in, so B's
username, B's address and a display name A's and B's users share resolve,
in A, to no one, no one and A's user ([ingestion.md](ingestion.md),
"Applying results").

**Probes.** A recipe acts as A, or as M bound to A, and reports two facts:
the control (the actor reached its own household's twin) and the leak (it
reached B's twin or the decoy's). Each recipe has a kind, and each kind runs
in its own test module:

| Kind | Module | Probe |
| --- | --- | --- |
| Surface | `test_ledger.py` | The row-level security catalog |
| Cross access | `test_cross_access.py` | Routes that take an id, or create a row |
| List and aggregate | `test_list_aggregate.py` | Lists, counts and filter options |
| Collision | `test_collisions.py` | B writing a value A holds |
| MCP tool | `test_mcp_isolation.py` | Each MCP tool, over the MCP mount |
| Event stream | `test_sse_isolation.py` | `GET /api/events` and the broker's fan-out |
| Pipeline | `test_pipeline_isolation.py` | Matching, payment pairing, purge, email routing, a job's household, the household export and erasure, the AI spend cap |

The recipes are in `recipes.py` (the shared machinery and the surfaces),
`recipes_documents.py` (documents, notes, comments, file-hash dedup),
`recipes_activity.py` (held mail, jobs, Ask, saved views),
`recipes_taxonomy.py` (kinds, senders, recipients, tags, projects, matters,
facets, and the admin taxonomy routes), `recipes_money.py` (payments,
spending charts, spend lines), `recipes_admin.py` (the settings reads and
the currency routes), `recipes_mcp.py` (the MCP tools), `recipes_events.py`
(the event stream) and `recipes_pipeline.py` (matching, purge, email
routing). Their shapes:

- **By id.** A's own row must read `200` with A's marker. B's twin and the
  decoy's row must read exactly like an id no row has, status and body, so
  neither a `403` nor a different message gives the row away.
- **Writes** act on throwaway rows the probe makes as the owner (`Scratch`)
  and deletes after, so the shared corpus never changes. The write must
  succeed on A's row. On B's and the decoy's it must be refused like an
  unknown id, and the row, read back as the owner, must be unchanged, with no
  job queued for it.
- **Creates** must land in A's household, read as the owner.
- **Lists and aggregates** take a differential snapshot. The list is read,
  hostile rows are written into B and the decoy household carrying A's own
  marker, and the list is read again. The two replies must be byte-identical
  and show no foreign marker, so a leak a marker grep would miss (a count, a
  task name, a row that looks like A's) still moves the snapshot. The money
  aggregates also check A's answer is A's money alone, since B's twin money
  is there from the start, and the currency counts are compared with A's own,
  counted as the owner.
- **Collisions** (`probe_collision`). B writes a value no household holds,
  then one only A holds. The two replies must match once values, ids and
  timestamps are blanked, both households must then hold the value, and A's
  row must be unchanged. Renames, and the names a document edit files, are
  probed the same way inside their routes' recipes.
- **Routes by slug or key** (projects, matters, kinds, facets) are probed on
  throwaway rows whose slugs only B or the decoy holds, so the probe keeps
  its meaning once B's slugs equal A's.
- **Ask threads and saved views** belong to a user as well as a household.
  A never owns B's, so it is M, with its own rows in both households, whose
  probes tell the households apart. `POST /api/ask` runs with the model
  stubbed out, and also checks that the archive context and history handed
  to the model name nothing of B's or the decoy's.
- **MCP tools** are called as JSON-RPC `tools/call` posts to `/mcp/` with A's
  token, M's API token or M's OAuth access token, on the isolation app. They use the same shapes: by id
  (a tool error for B's row must read exactly like the one for an unknown
  id), writes, creates and differential snapshots. `money_query` must also
  answer A's money alone and cite only A's documents. `ingest_document` uses
  bytes a throwaway document of B's holds. `test_every_tool_has_a_recipe`
  compares the live tool list with the MCP recipes in both directions.
- **The event stream.** Streams are opened (`GET /api/events` through the
  app's ASGI interface with A's and M's tokens; the fan-out directly in A and
  in B), then the decoy's, B's and A's document events are sent the way the
  worker sends them, in that order. Each stream must receive its own
  household's event within 5 s (the control) and nothing of another's in a
  further 1 s. One second is enough: notifications reach the listener in
  commit order, the broker hands each to every queue in one synchronous pass
  and a stream relays its queue first in, first out, so a stream that has
  A's event (sent last) already has anything sent before it. Delivery takes a
  few milliseconds, which the probe reports. Every stream is closed after,
  and the broker must hold none of them.
- **Pipeline probes** call the worker's functions as the worker does. User
  and recipient matching run in A's household with B's names and addresses.
  The purge removes B's document, which holds the same bytes as one of A's,
  through the route and through the daily job, and must keep A's original
  and derived files.
  Email routing polls a fake mailbox holding a message to A's plus-address
  with a `From:` of B's, and the reverse.
- **Held-mail dedup.** `test_held_mail_dedup` polls into B a message whose
  Message-ID A already holds for review, and checks that B holds its own
  copy and A's is kept: the poll's duplicate check looks only in the
  household the message is filed into.

Each module asserts the control first, then:

- for a ledgered surface, that the leak is still there (`test_still_leaks`);
- for any other surface, that there is none (`test_isolated`).

`pytest -rP` prints what each passing probe saw, such as how a ledgered
surface still leaks.

**Operator routes and a user's own settings** hold no household's rows and
so are not ledgered. `test_self_and_operator.py` checks every `OPERATOR`
route refuses A's owner, B's owner and M with a `403`, and that the same
actor with the operator flag is let through. It also checks the two
authorities are separate: A's owner curates A's senders by their membership
role and is refused the operator's user list, which shows every household's
accounts, and M with the operator flag is still refused A's household-admin
routes. A `SELF` settings write (backed by `users.preferences`) must change
the writer's row alone.

**A write from a page that shows another household** is not ledgered either:
it is one rule over every route, not a surface.
`test_expected_household.py` signs A in with a browser session and sends
every state-changing `HOUSEHOLD` and `HOUSEHOLD_ADMIN` route, read from the
route policy, with `X-Library-Expected-Household` naming B (api.md §1.9.5).
Each must answer `409 household_changed` before any work: a hash of every
table's rows, read as the owner, is the same after the sweep, and no job is
queued.
`test_collisions.py` also probes `documents.paperless_id`, which only the
importer writes, the way the importer does it, in B's household: B imports
the paperless id A holds, as it would one no household holds.

Payment pairing and a job's household were never ledgered: their probes
passed from the start. Two documents paired into one payment stay one
payment in their own household. The payment views pair documents by sender, and a
document can only
point at a sender in its own household. A document job refuses a document of
another household before doing any work.

**Why it can only shrink.** Each of these fails in both directions:

- `UNSCOPED` must be a subset of `INITIAL_SNAPSHOT`, which is frozen by a
  digest. Nothing new can be ledgered: a surface added later must be
  isolated from the start.
- `len(UNSCOPED)` must equal `LEDGER_BASELINE`. When a fix closes a leak,
  `test_still_leaks` goes red; the entry comes out and the baseline goes down
  in the same change, and the surface's probe then runs as `test_isolated` on
  every run.
- Every ledgered surface has a recipe or a `PENDING` mark, and every tenant
  surface is ledgered or probed. `RECIPES_PENDING` has its own baseline, so
  writing a recipe removes the mark and lowers that baseline too.

Nothing in the harness is skipped or marked expected-to-fail.

**The gate.** `test_ledger_is_empty` stays red until `UNSCOPED` is empty, so
it is marked `ledger_gate` and deselected unless pytest is given
`--ledger-gate` (the hook is in `tests/conftest.py`). That is not a hidden
skip: the summary line counts it as deselected, the ratchet tests above pin
the ledger's exact size on every run, and the gate is run on purpose before
signup is opened:

```console
uv run pytest tests/isolation --ledger-gate -m ledger_gate
```

**Proving the probes red.** `test_proves_red.py` shows each probe can fail.
Rather than break a route's own filter, it runs the documents probe over a
hand-written query with no household predicate and over the same query
scoped to A, and the probe must tell them apart. A
pytest subprocess then runs the scoped case with
`LIBRARY_TEST_SABOTAGE=documents`, which drops that predicate, and must fail.
The payment probe reads the money views as the owner, once in each
household. It must see a payment paired across households once the composite
sender key is dropped and the views are put back as they were before
migration 0051, with no household predicates (inside a rolled-back
transaction), and must see none with the key dropped and the views as they
are; the job
probe must see a job run for another household once its household check is
stubbed out (in the `rls` pass row-level security then hides B's document
from the job, which fails instead of refusing, and that counts as a leak
too); and the catalog probe must report each table that loses its
protection, by not forcing it, disabling it or dropping its policy (rolled
back too). The probes of every route and MCP tool in `RLS_ONLY` (§1.5), by
id, writes and lists, are seen leaking in the `bypass` pass, where nothing
but row-level security isolates them. The documents, notes and comments
routes were seen leaking there too until they loaded their rows through
`get_in_household` ([architecture.md §1.5.2](architecture.md)), and
`tests/test_household_loads_guard.py` fails if one of their modules goes
back to `session.get` on a household table.

## 1.5 Running the two passes

`LIBRARY_ISOLATION_PASS` picks the role the isolation app connects as and the
ledger it is judged against:

- `rls` (default): `library_app`, which is no superuser and cannot bypass
  row-level security, as in a deployment. Ledger: `ledger.py`.
- `bypass`: `library_system`, which has `BYPASSRLS`, so only the app's own
  filters isolate. Ledger: `ledger_bypass.py`, which adds `RLS_ONLY`: the
  surfaces only row-level security closes. An entry leaves `RLS_ONLY` when
  the app filters it itself and its probe passes here too.

**Reading `RLS_ONLY`.** It is the list of routes that still lack an app
filter of their own: each passes its probe in the `rls` pass and leaks in
this one. It is empty: the last to leave were the four held-mail routes and
the recent email skips. This ledger holds 1, the one of `ledger.py`.

**What this pass proves.** A surface in neither ledger is isolated by the
app's own filters, with row-level security out of the way. Besides payment
pairing, a job's household and the catalog check (§1.4), that covers every
other surface:

- The 19 documents, notes and comments routes that read, write or list
  existing rows, all but the edit. They load their rows through
  `get_in_household`, and the document list and trash filter on the
  household ([architecture.md §1.5.2](architecture.md)). The edit,
  `PATCH /api/documents/{document_id}`, is counted with the taxonomy below.
- `POST /api/documents`, `POST /api/notes` and the `create_note` tool stamp
  the caller's household on the new row.
- The `add_comment` tool goes through the same service as the comments
  route.
- File-hash dedup (`dedup.sha256`) and the `ingest_document` tool look for a
  duplicate only in the caller's household.
- `GET /api/settings/email-triage` and `GET /api/settings/llm-backends`
  read instance-wide configuration that holds no household's rows.
- The storage purge: each household's files are under its own root.
- User and recipient matching (`matching.user`, `matching.recipient`): a
  name or an address resolves only among the members of the household
  worked in, and a member's recipient is the one in that household, so M's
  recipient in A is never the one M has in B.
- The 17 payments, spending and spend-lines routes, the chart-name
  collisions among them. The money views filter by household themselves
  (migration 0051, [money-facts.md §4.4](money-facts.md)), and the routes
  load charts and documents through `get_in_household` and filter their
  lists and lookups by household ([architecture.md §1.5.2](architecture.md)).
  A chart's name is unique per household, so B saves or renames to A's.
- The three admin currency routes: the currencies list, the FX status list
  and the rename count and rewrite only the household's documents.
- `GET /api/facets/counts`, which counts over the money views.
- The 38 taxonomy, projects, matters, facets and admin taxonomy routes (a
  document's labels and the document edit among them, which file and read
  the household's own taxonomy) and the six MCP list tools, which share
  their services. Every select of a kind, sender, recipient, tag, project,
  matter or facet names the household, a row by id loads through
  `get_in_household`, and every insert names the household
  ([architecture.md §1.5.2](architecture.md)). Names, slugs and keys are
  unique per household (migration 0052), so B creates or renames to A's.
- The 5 Ask routes and the 5 saved-views routes. A thread, its turns and a
  saved view load and list by household and user, so M, a member of both,
  reaches in A none of what it owns in B, and a new view is numbered among
  M's views in A only ([architecture.md §1.5.2](architecture.md)).
- The MCP `search_documents`, `semantic_search` and `get_library_context`
  tools. They share `search.py` and `ask/context.py`, which name the
  household in every statement: the document query, both legs of the hybrid
  retrieval, its coverage counts and the vocabulary.
- The MCP `get_document`, `get_document_file`, `update_document_metadata`,
  `library_stats`, `money_query` and `documents_over_time` tools, and
  `GET /api/stats/documents-over-time`. The first three load the document
  through `get_in_household`; the statistics, every `money_query` answer
  (the total, the senders and the list) and the documents-over-time series
  (on either date, split by source) count only the household's documents.
  So all 18 MCP tools are isolated by the app's own filters.
- The 4 held-mail routes and `GET /api/settings/email-triage/recent-skips`.
  A held email loads through `get_in_household` and the list, its count and
  the recent skips name the household, so another household's held email
  answers `404` on read, ingest and dismiss like an unknown one.
- `GET /api/jobs` and `GET /api/jobs/task-names`. Procrastinate's tables
  have no row-level security at all, so these were never isolated by it:
  they filter on the household each job names in its arguments.
- `GET /api/events` and `sse`. A `NOTIFY` is not filtered by row-level
  security either: the broker gives each event to the streams of the
  household it names.
- `GET /api/household/ai-usage` and the AI spend cap (`llm.cap`). Every sum
  of the ledger names the household, and its advisory lock is taken per
  household, so B over its cap, or holding its lock, neither refuses nor
  holds up a call of A's ([llm-backends.md §9](llm-backends.md)).

In this pass a write on another household's document by a route in
`RLS_ONLY` (none now) often fails with a `500` instead of succeeding: the composite
household keys refuse the child row it writes (a document label, say) in
the caller's household. The probe counts that as a leak, since an unknown id
gets a `404`.

The api refuses to start as a `BYPASSRLS` role
([deployment.md §1.1.3](deployment.md)), so the isolation app of the `bypass`
pass sets `LIBRARY_UNSAFE_SKIP_DB_ROLE_CHECK`. It is the only test app that
runs on a role the check refuses on purpose.

`test_db_role.py` checks the role really is the pass's: never a superuser,
and bypassing row-level security only in the `bypass` pass.

```console
uv run pytest tests/isolation                                  # rls pass; also part of `uv run pytest`
LIBRARY_ISOLATION_PASS=bypass uv run pytest tests/isolation    # bypass pass
```

In CI the `rls` pass runs inside the backend shard that holds
`tests/isolation` (§1.7), and that shard runs the `bypass` pass after it as an
isolation-only step. The `backend` job checks one shard did.

## 1.6 The dependency audit

CI's `dependency-audit` job fails on any known vulnerability in either
lockfile, and `ci-gate` requires it to succeed (#166). It runs on every push,
with no path filter: an advisory is published against a lockfile nobody
changed.

- **Python.** `uv export --frozen --all-groups` writes `uv.lock`'s whole
  pinned closure, dev tools included, and `pip-audit` checks it against OSV,
  which carries the GitHub advisories Dependabot raises. It reads the pins
  as they are (`--no-deps --disable-pip`), so nothing is resolved or
  installed. pip-audit's version is pinned in the job; Dependabot does not
  move it.
- **Frontend.** `npm audit --package-lock-only --audit-level=low` reads
  `frontend/package-lock.json` alone, dev dependencies included, and fails at
  any severity.
- **The allowlist.** `PIP_AUDIT_IGNORE` in the job lists the advisories that
  are known, read and held, with a comment per hold. Today there are two
  holds: mcp on 1.28.1 and its five advisories ([mcp.md §1.2](mcp.md) says why
  none reaches this server), and pillow on 13.0.0 and GHSA-rr9w-vmjp-9cg9, a
  crash in `PIL.ImageMath`, which neither Library nor any package it installs
  uses. Drop the pillow hold when 13.1.0 is released. `tests/test_ci_workflow.py` fails if the list holds
  anything but the documented holds, or once a held package moves off its
  version, so an entry cannot outlive its reason.
- **When it goes red.** Upgrade the package (`uv lock --upgrade-package …`,
  or `npm update …` in `frontend/`), as for a Dependabot security PR
  ([deployment.md §1.7.3](deployment.md)). If the advisory does not reach
  Library and the upgrade is not wanted yet, add it to the allowlist with a
  comment and a hold in the test, and dismiss the Dependabot alert with the
  same reason. npm has no per-advisory ignore: an npm advisory with no fix is
  handled with an `overrides` entry in `frontend/package.json` or by dropping
  the package. Never by raising `--audit-level`.
- **Running it locally.** The job's two commands work as they are from the
  repo root; set `RUNNER_TEMP` to a scratch folder and `PIP_AUDIT_IGNORE` to
  the job's list. Both tools ask a public service, so an outage of OSV or the
  npm registry fails the job; rerun it (`gh run rerun <id> --failed`).

## 1.7 The backend suite in CI: shards

Run serially, the suite took about 17 minutes in CI, the longest job in every
run. So CI runs it as three parallel `backend-shard` jobs, and the `backend`
job gathers them into one verdict.

- **The split.** Each shard sets `LIBRARY_TEST_SHARD=k/3`, and the
  collection hook in `tests/conftest.py` keeps only the test files
  `tests/sharding.py` assigns to shard `k`. A file is the unit, so a module's
  fixtures are set up in one job; `tests/isolation/` is one unit, because its
  ledger test judges the probes the rest of the harness ran in the same
  session. Unset, nothing is split: a local `uv run pytest` is the whole
  suite.
- **The balance.** Files are placed longest first into the lightest shard,
  by the seconds in `tests/test_durations.json`. A file missing from it
  counts as the median, so a new test file needs nothing. When the shards'
  times drift apart, download the `backend-test-reports` artifact of a run
  and write the file again:
  `uv run python scripts/test_durations.py pytest-report-*.xml`.
- **What `backend` checks.** It runs even when a shard failed, and fails
  then, so a red shard never reads as a path skip. Then, in order: lint;
  `scripts/check_shards.py`, which fails unless the shards agree on the
  collected suite, their kept tests add up to it, no file is in two shards
  and each JUnit report holds what its shard kept; `coverage combine` over the
  shards' data files and the 93% gate; the engine-skip and golden-corpus
  floors over every shard's report; and that the isolation suite ran.
- **Changing the count.** The matrix in `ci.yml` is the count. The shard's
  `LIBRARY_TEST_SHARD` and job name repeat it, and
  `tests/test_ci_workflow.py` fails if they disagree.
- **Running a shard locally.** The same variables work outside CI:
  `LIBRARY_TEST_SHARD=2/3 LIBRARY_TEST_SHARD_SUMMARY=shard-2.json uv run pytest`.
