# The api holds no connection that bypasses row-level security

**Status:** accepted (2026-12-04). Supersedes the design, accepted with the households work in [0001](0001-open-signup-multi-household.md), in which the api was given `LIBRARY_SYSTEM_DATABASE_URL` and each of its uses of the system role was listed and covered by the isolation suite.

This is a point-in-time decision record. It is not kept in step with the code.
Its decision id (D1) and work-unit ids (W1) refer to the improvement plan of
run `manual-20261204T213619Z`, which is not part of the repository; the
decision is restated here in full.

## 1. Context

Row-level security is the floor of household isolation (ADR 0001, D1). It binds
`library_app` and does not bind `library_system`, which has `BYPASSRLS` and
runs the work that spans households. Until this decision the api held both
URLs. It opened a system session for:

- signup, the account mails it queues and the invite mail: the account
  tables, which carry no policy;
- the operator's pages that list every household's AI spend and storage, and
  set one household's cap or quota: `llm_spend` and `documents`, which do;
- the backlog count behind fair job scheduling, on every job a request
  queues: Procrastinate's tables, which carry no policy.

Each use was intended and tested, but the connection was there for any code
path to reach. A compromised webserver could read every household through it.
Issue #268 asked for the api to hold no such connection.

## 2. Decision

1. **D1: the api never uses the system role.** Only the worker and the CLI
   do.
   - A read of a table without a policy (the account tables, Procrastinate's)
     uses the app role in no household: `tenancy.no_household_session()`.
   - A read across households goes through a `SECURITY DEFINER` function
     owned by `library_system`, executable by `library_app` only, with its
     search path pinned, that returns only what the caller needs. The
     operator's pages read two (migration 0083):
     `llm_spend_by_household(since)` and `document_storage_by_household()`,
     each per-household totals and never a row's own columns. They join the
     three earlier functions (`documents_matching`,
     `household_invite_by_token`, `llm_spend_today`). Only operator routes
     call them.
2. **Enforced in the process, not only in its environment.** The api serves
   every request, its background tasks and its lifespan inside
   `db.refusing_system_role()` (the `RefuseSystemRole` middleware). There,
   asking for the system engine raises `SystemRoleRefusedError` and records
   the caller. The test suite fails any test in which the record is not
   empty, because a caller with a broad `except` can swallow the error.
3. **The api ignores the URL rather than refusing to start on it.** Its
   startup check reads only the app role, and it logs a warning when
   `LIBRARY_SYSTEM_DATABASE_URL` is set and differs from the app URL.
   `docker-compose.yml` blanks the variable for the api service.

## 3. Options considered

1. **Keep the system URL in the api, with each use listed and tested.** The
   previous design. Rejected: the floor then has a hole the code promises
   not to use, and a compromised process makes no promises.
2. **Refuse to start when the api is given a system URL.** Rejected: the
   server's webserver still had the variable when this shipped, so the
   deploy would have taken the api down until the host configuration
   changed. The warning names the change instead.
3. **A narrow function for every api lookup, the account tables included.**
   Rejected: those tables carry no policy, so the app role reads them
   already. A function would add an object to maintain and no isolation.

## 4. Consequences

- A compromised api process can call the five functions with any argument.
  The worst it learns across households is each household's AI spend and
  storage totals, an invite's household and role from its token's digest,
  and the instance's spend today. It reads no document, ledger row or file
  of another household.
- New code in the api that needs another household's rows must add a
  function in a migration. Opening a system session there fails at once in
  tests.
- `metering.instance_spend` lost its only caller. It is left for the
  stale-comments clean-up (#271), because removing it touches a file another
  lane was changing. (Note added 2026-12-05: #271 removed it, with
  `InstanceSpend`.)
- The host's webserver must stop receiving `LIBRARY_SYSTEM_DATABASE_URL`,
  and the `library_system` password with it: a process that holds the
  password can open the connection itself, whatever the api's code does.
  Until then the api logs the warning and still uses nothing but the app
  role.
