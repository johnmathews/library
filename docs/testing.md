# Testing

**Status:** active. **Last updated:** 2026-12-03 (§1.1: the suite runs under row-level security and the startup role check; §1.4, §1.5: row-level security took the catalog check and the document list and detail routes out of the ledger, which holds 121, and put the two routes in the bypass pass's `RLS_ONLY`). Earlier the same day: the backend suite's household rules, and the household isolation harness. Earlier entries are in this file's history.
**Last verified:** 2026-12-03 — method: partial, scoped to §1.1's row-level security paragraphs, §1.4 and §1.5. Read `tests/conftest.py`, `tests/isolation/ledger.py`, `ledger_bypass.py`, `recipes.py`, `test_proves_red.py` and `test_rls_catalog.py`; ran `pytest tests/isolation` in both passes, saw the old ledger's three entries fail as no longer leaking, and ran the full backend suite. The rest carries its earlier verifications forward.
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
- **The twin corpus** (`corpus.py`). B mirrors A row for row: the same sender,
  recipient, tag and kind names, the same file, the same money pair (amount,
  date and reference on a payment due and a payment made), and its own marker
  token in every title, OCR text, comment and note. A probe that confuses the
  households finds the other's marker.
- **Twin pending.** Sender, recipient, tag and kind names and file hashes are
  still unique across the whole instance, so B cannot hold A's exact values
  yet. `TWIN_PENDING` in `corpus.py` lists each such field once; B gets A's
  value with a suffix until the entry is deleted, after the instance-wide
  uniques are dropped.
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
with 124 of the 126 surfaces. Row-level security took out three: the catalog
check, and the document list and detail routes, whose probes now pass in the
`rls` pass (§1.5). It holds 121.

**Probes.** `recipes.py` holds a recipe per surface it can probe. A recipe acts
as A, or as M bound to A, and reports two facts: the control (the actor
reached its own household's twin) and the leak (it reached B's twin or the
decoy's). `test_ledger.py` asserts the control first, then:

- for a ledgered surface, that the leak is still there (`test_still_leaks`);
- for any other surface, that there is none (`test_isolated`).

Payment pairing and a job's household were never ledgered: their probes
passed from the start. The payment views pair documents by sender, and a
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
back too). The document list and detail probes are seen leaking in the
`bypass` pass, where nothing but row-level security isolates them.

## 1.5 Running the two passes

`LIBRARY_ISOLATION_PASS` picks the role the isolation app connects as and the
ledger it is judged against:

- `rls` (default): `library_app`, which is no superuser and cannot bypass
  row-level security, as in a deployment. Ledger: `ledger.py`.
- `bypass`: `library_system`, which has `BYPASSRLS`, so only the app's own
  filters isolate. Ledger: `ledger_bypass.py`, which adds `RLS_ONLY`: the
  surfaces only row-level security closes. Today that is the document list
  and detail routes, so this ledger holds 123. An entry leaves `RLS_ONLY`
  when the app filters it itself and its probe passes here too.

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
