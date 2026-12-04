# Isolation hardening: no system role in the api

Three follow-ups to the households work, from issues #268 and #267, done as one
lane of a parallel run: W1, W2 and W3 of its plan. The api no longer holds a
connection that bypasses row-level security, `household_of` follows the
household a block is writing in, and your own preferences work with no
household.

## What changed

- **W2: `household_of` honours an enclosing block.** Inside
  `transaction_in_household(session, h)`, `household_of(session)` used to
  return the session's own household while Postgres was told `h`. An app
  filter built from it would then name a different household from the
  policy's. It now uses the same order as the `after_begin` listener: the
  block's household, then the session's, then the context's.
- **W1: the api never uses `library_system`** ([ADR 0002](../docs/adr/0002-api-holds-no-system-role.md)).
  - Signup, the account mails, the invite mail and the job backlog count read
    tables that have no policy, so they use `tenancy.no_household_session()`:
    the app role in no household.
  - The operator's AI-spend and storage pages read totals across households
    through two `SECURITY DEFINER` functions (migration 0083),
    `llm_spend_by_household(since)` and `document_storage_by_household()`.
  - The `RefuseSystemRole` middleware runs every request, background task and
    the lifespan inside `db.refusing_system_role()`. There, asking for the
    system engine raises and is recorded, and `tests/conftest.py` fails any
    test that leaves a record.
  - The api checks only its app role at startup, and warns when it is given
    `LIBRARY_SYSTEM_DATABASE_URL`. Compose blanks that variable for the api.
  - Operator and evaluation CLI commands run in the worker container, the
    only one with the system URL. In the api container they stop with a
    message that names the worker. The docs, README and CI moved with them.
- **W3: preferences without a household.** `GET`/`PUT /api/settings` and the
  `PUT` routes for appearance, the Ask profile, kind colours and notifications
  have their own router, mounted outside the household router. Paths and
  bodies are unchanged. The household's settings beside them still need a
  household.

## Decisions

- **The api ignores the system URL instead of refusing to start on it.** The
  server's webserver still had the variable when this was written, so a
  refusal would have taken the api down on deploy until the host changed.
  The warning names the change instead.
- **A function only where a policy is in the way.** The account tables and
  Procrastinate's have no policy, so the app role reads them already. Only
  `llm_spend` and `documents` needed narrow functions, and those return
  per-household totals, never a row's own columns.
- **The refusal is recorded as well as raised.** `job_priority` catches every
  exception and queues at the default priority. So a refused backlog count
  would only have ranked jobs wrongly, without failing a test. The record is
  what makes the swallowed case fail. The backlog count itself was found by
  listing every system-session caller before writing any code; the plan had
  missed it, since it runs on every job a request queues.
- **The route-policy sweep was tightened, not given a new exception.** It used
  to let any `SELF` route answer "no household". Now only token creation may,
  because a token is bound to the household it is made in.

## What is left

- **A host change, for the owner to decide who applies.** The webserver must
  stop receiving the system role's URL and its password. Today both come from
  an env file the webserver shares with the worker. Removing only the URL
  leaves the password, and a process that holds the password can connect as
  the role itself. The exact two-part change to the host's ansible role is
  written in the run's status file. Until it is applied, the api logs the
  warning and still uses nothing but the app role.
- `metering.instance_spend` has no caller any more. It is left for #271.
