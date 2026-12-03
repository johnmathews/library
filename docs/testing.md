# Testing

**Status:** active. **Last updated:** 2026-12-03 (§1.2, §1.4, §1.5: the isolation sweep of the MCP tools, the live event stream and the work the worker does: matching, purge, email routing and held-mail dedup. Every ledgered surface now has a probe; the ledger holds 20 and `RLS_ONLY` 97). Earlier the same day: the sweep of the taxonomy, money, settings and admin routes, the sweep of the documents, notes, comments, held-mail, jobs, Ask and saved-views routes, row-level security in the suite, the backend suite's household rules, and the household isolation harness. Earlier entries are in this file's history.
**Last verified:** 2026-12-03 — method: partial, scoped to §1.2's twin-pending bullet, §1.4 and §1.5. Read `tests/isolation/` (`recipes_mcp.py`, `recipes_events.py`, `recipes_pipeline.py`, both ledgers and the new test modules) and the code they probe (`mcp_server.py`, `events_broker.py`, `api/events.py`, `email_ingest.py`, `extraction/apply.py`, the purge job and route); ran `pytest tests/isolation` in both passes and the full backend suite; saw the MCP probes go red with row-level security disabled on `documents` and with a token's household forced to B, the tool-list check go red both ways, the stream, matching and routing probes go red once taken off the ledger, and the purge and held-mail probes go red once their twin-pending entries were removed. The rest carries its earlier verifications forward.
**Covers:** tests/conftest.py, tests/isolation/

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

Two rules from `tests/conftest.py` apply to every test:

- **`tenancy.STRICT` is on.** A row written with no `household_id` and no
  household set raises `NoHouseholdError` instead of landing in household 1.
- **Test-side code works in household 1.** Seed helpers, a test's own
  sessions and production functions a test calls directly run with
  `current_household` set to 1, where the suite's fixtures and seed data live.
  The app under test does not inherit it: `build_test_app` starts each request
  and the lifespan with no household, as a deployment does. A test of an entry
  point that must set its own household (a job, the CLI, the consume folder,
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
that household. A fixture that adds a household deletes only that
household's rows afterwards; it never truncates a shared table
(`second_household`).

## 1.2 The isolation harness

`tests/isolation/` checks household isolation on a database of its own,
`library_isolation`, created, migrated and seeded once per run (the package's
fixtures are package-scoped). The per-test truncation never touches it.

- **No default household.** After migrating, the `DEFAULT 1` of every
  `household_id` column is dropped, so a row written without a household
  fails instead of landing in household 1.
- **Households.** Household 1 is a decoy: it keeps what the migrations seed,
  holds one decoy document, and no actor belongs to it. Households A and B
  hold the corpus.
- **Actors.** `a` owns A, `b` owns B, and `m` is a member of both with an API
  token bound to A. None is an operator. Actors call the API with bearer
  tokens.
- **The admin bit.** Today one flag, `users.is_admin`, opens both the
  household-admin routes and the operator's. A probe of a household-admin
  route, or of creating a project or matter, holds it for its actors while it
  runs (`recipes.elevated`), and clears it after.
- **The twin corpus** (`corpus.py`). B mirrors A row for row: the same sender,
  recipient, tag and kind names, the same file, the same money pair (amount,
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
- **Twin pending.** Sender and recipient names, tag, kind, project and matter
  slugs, facet keys, chart names, file hashes and paperless ids are still
  unique across the whole instance, and so is an open hold's email
  Message-ID, so B cannot hold A's exact values yet.
  `TWIN_PENDING` in `corpus.py` lists each such field once; B gets A's value
  with a suffix until the entry is deleted, after the instance-wide uniques
  are dropped. No corpus row holds a paperless id: its entry only switches
  `test_collisions.py`'s probe of it.
- **The app** (`isolation_world`) is `create_app()` bound to the isolation
  database as the pass's role (§1.5), without the built frontend.

## 1.3 Route classes

`route_classes.py` puts every route of the live app in exactly one class:

| Class | Meaning | Routes |
| --- | --- | --- |
| `PUBLIC` | No sign-in; holds no household's data | 7 |
| `SELF` | The signed-in user's own account: who am I, sign out, tokens, OAuth consent, display preferences | 16 |
| `HOUSEHOLD` | One household's data, for any member | 80 |
| `HOUSEHOLD_ADMIN` | One household's data, for its admins: rename, merge and delete of shared taxonomy, permanent delete, currencies | 21 |
| `OPERATOR` | The instance: system pages, accounts, LLM backends, FX rate writes | 10 |

A route key is `"<METHOD> <path>"`, or `"MOUNT <path>"` for a mounted app.
The 134 keys are the 127 `/api` method and path pairs, `/healthz`,
`/metrics`, the four OpenAPI pages and the MCP mount. Routes that need an
admin today are placed where the planned operator and household roles will
put them, and are marked `# provisional` until those roles exist.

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
routing, a job's household, and the row-level security catalog). It started
with 124 of the 126 surfaces. Row-level security took out the catalog check
and, as probes were written for them, 36 routes of the documents, notes,
comments, held-mail, Ask and saved-views routers, 51 of the taxonomy,
projects, matters, facets, payments, spending, settings and admin routers,
and 16 of the 17 MCP tools. The storage purge left too: its probe passes in
both passes (below). It holds 20, and every one has a probe
(`RECIPES_PENDING` is 0).

All 20 still leak under row-level security:

- `GET /api/jobs` reads Procrastinate's tables with raw SQL and no household
  filter. Another household's jobs show (task, status, document id; the
  title is hidden, since the `documents` join is filtered), and
  `?document_id=` returns another household's job history where an unknown
  document returns `[]`.
- `GET /api/jobs/task-names` lists every household's task names.
- `dedup.sha256`: `documents.sha256` is still unique across the instance, so
  B uploading bytes A holds gets a `500` (a unique violation) where any other
  upload gets a `201`. That tells B the file exists elsewhere.
- Every route that files a row under a name or slug still unique across the
  instance, for the same reason. B naming a value only A holds is told it
  exists:

  | Route | Unique | B's reply for A's value |
  | --- | --- | --- |
  | `POST /api/kinds` | `kinds.slug` | `500` |
  | `POST /api/projects` | `projects.slug` | `500` |
  | `POST /api/matters` | `matters.slug` | `500` |
  | `POST /api/facets` | `facets.key` | `409` |
  | `POST /api/spending` | `charts.name` | `409` |
  | `PATCH /api/spending/{chart_id}` (rename) | `charts.name` | `500` |
  | `POST /api/admin/senders`, `PATCH` (rename) | `senders.name` | `500` |
  | `POST /api/admin/recipients`, `PATCH` (rename) | `recipients.name` | `500` |
  | `PATCH /api/documents/{document_id}` (sender, recipient, tags) | `senders.name`, `recipients.name`, `tags.slug` | `500` |

  With the instance-wide unique dropped, each of these probes passes: the
  per-household uniques beside them are all the app needs.
- `mcp.ingest_document`, for the same reason as `dedup.sha256`: A ingesting
  bytes only B holds makes the tool fail, where fresh bytes make a new
  document. With the unique dropped it passes.
- `GET /api/events` and `sse`: the broker hands every payload to every open
  stream, so A's stream, M's and B's each receive the other households'
  document events (id, status and title).
- `matching.user`: `users` has no household, so a username, display name or
  forwarding address resolves to another household's user, lowest id first.
  Email sender ownership resolves the same way.
- `matching.recipient`: creating a recipient B already holds under that name,
  or the recipient of a member of both households, hits the instance-wide
  `recipients.name` unique.
- `email.routing`: the email poll files every message in the one configured
  household, whatever plus-address it was sent to.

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
| Pipeline | `test_pipeline_isolation.py` | Matching, payment pairing, purge, email routing, a job's household |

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
  or M's bearer token, on the isolation app. They use the same shapes: by id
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
  The purge removes B's document through the route and through the daily job
  and must keep A's original and derived files (they can only share bytes
  once the file hash leaves `TWIN_PENDING`; until then the probe passes).
  Email routing polls a fake mailbox holding a message to A's plus-address
  with a `From:` of B's, and the reverse.
- **Held-mail dedup.** `test_held_mail_dedup` polls into B a message whose
  Message-ID A already holds for review, and pins that only A's copy is
  kept: the poll's duplicate check reads every household's holds, behind the
  instance-wide unique on an open hold's Message-ID. It turns into a check
  that both copies are kept once that entry leaves `TWIN_PENDING`.

Each module asserts the control first, then:

- for a ledgered surface, that the leak is still there (`test_still_leaks`);
- for any other surface, that there is none (`test_isolated`).

`pytest -rP` prints what each passing probe saw, such as how a ledgered
surface still leaks.

**Operator routes and a user's own settings** hold no household's rows and
so are not ledgered. `test_self_and_operator.py` checks every `OPERATOR`
route refuses A's owner, B's owner and M with a `403`, and that the same
actor with the admin bit is let through. It also pins, as still leaking,
that the admin bit a household owner needs for their own taxonomy opens the
operator's user list, which shows every household's accounts: no route reads
`household_memberships.role` yet. A `SELF` settings write (backed by
`users.preferences`) must change the writer's row alone.
`test_collisions.py` also probes `documents.paperless_id`, which only the
importer writes, the way the importer does it, in B's household.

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
The app's routes have no household filter of their own to break yet; instead
the documents probe is run over a hand-written query with no household
predicate and over the same query scoped to A, and must tell them apart. A
pytest subprocess then runs the scoped case with
`LIBRARY_TEST_SABOTAGE=documents`, which drops that predicate, and must fail.
The payment probe must see a payment paired across households once the
composite sender key is dropped (inside a rolled-back transaction); the job
probe must see a job run for another household once its household check is
stubbed out (in the `rls` pass row-level security then hides B's document
from the job, which fails instead of refusing, and that counts as a leak
too); and the catalog probe must report each table that loses its
protection, by not forcing it, disabling it or dropping its policy (rolled
back too). The probes of every route and MCP tool in `RLS_ONLY` (§1.5), by
id, writes and lists, are seen leaking in the `bypass` pass, where nothing
but row-level security isolates them.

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
this one. It holds 97 surfaces, grouped by router in the file: every documents
route that takes an id except the edit (which `ledger.py` holds), the
document list and trash, the notes, comments, held-mail, Ask and saved-views
routes, every taxonomy, projects, matters, facets, payments, spending,
spend-lines and admin currency route `ledger.py` does not hold, and the
recent email skips. It also holds 15 MCP tools: every tool but `create_note`
and `ingest_document` reads through a session with no household predicate of
its own. The Ask and saved-views routes filter by user but not by
household, so only M's probes see them leak. This ledger holds 117: the 20
of `ledger.py` and the 97. Five surfaces probed are isolated by the app
itself and are in neither ledger: `POST /api/documents`, `POST /api/notes`
and the `create_note` tool stamp the caller's household on the new row, and
`GET /api/settings/email-triage` and `GET /api/settings/llm-backends` read
instance-wide configuration that holds no household's rows.

In this pass a write on another household's document often fails with a
`500` instead of succeeding: the composite household keys refuse the child
row it writes (an audit event, a comment, a note version) in the caller's
household. The probe counts that as a leak, since an unknown id gets a
`404`.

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

CI's backend job runs the `rls` pass inside the full suite and the `bypass`
pass as a second, isolation-only step.
