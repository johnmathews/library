# Households, part 1: the foundation

> Purpose
>
> Records the first of several pull requests that turn Library into an archive many households
> share without seeing each other's data. This one carries the groundwork that is safe to deploy
> while the database still runs as its owner: the decision record, login hardening, the database
> roles, the household schema, the household on every request and job, and the isolation test
> harness. Row-level security, which needs the new roles live first, comes in the next one. The
> decision is [ADR 0001](../docs/adr/0001-open-signup-multi-household.md); the testing rules are
> [docs/testing.md](../docs/testing.md).

**Date:** 2026-12-03
**Branch:** `eng-multi-household-pr1`
**Issues:** #253

## 1. Why it ships in pieces

The plan builds the whole change on one branch, but the server has to change between parts of it.

1. **This pull request** runs unchanged on today's server. Every new database setting falls back
   to `LIBRARY_DATABASE_URL`, so production keeps connecting as the owner, and the new household
   columns default to household 1.
2. **Server step B** then gives `library_app` and `library_system` a login and points the api and
   worker at them. It needs this pull request's migration 0045, which creates the roles.
3. **The next pull request** turns on row-level security. The app then refuses to start as a
   superuser, so it cannot deploy before step B.

Server step A, the proxy networks the login hardening trusts for the client-IP header, went live
before this merge. Without it, every public client would share one rate-limit bucket.

## 2. What it carries

1. **Decision record.** ADR 0001 for open signup with many households. The old "no per-user
   ownership" section moves to `docs/archive/`.
2. **Login hardening.** A dummy hash for unknown accounts, a 90-day absolute session lifetime, a
   per-device lockout, the client-IP header trusted only from configured proxies, a password
   policy, and rate limits on the MCP authorize and revoke routes.
3. **Database roles** (migration 0045). `library_app` has no superuser and no `BYPASSRLS`;
   `library_system` has `BYPASSRLS` for work across households. `/healthz` reports the connected
   role.
4. **Household schema** (0046, 0047). Households, memberships and settings; a `household_id` on 29
   tables; composite foreign keys so no row can point into another household; per-household
   uniques beside the old global ones, which stay until the contract step.
5. **The household in every context.** API requests, document jobs, CLI commands, MCP tool calls,
   the consume folder and the email poll each name their household and set it in the database
   transaction. Migration 0048 gives any user still without a membership one in household 1.
6. **The isolation harness.** `tests/isolation` runs as the app role against two twin households
   and a decoy, classifies every route and MCP tool, and keeps a ledger of surfaces that still
   leak. The ledger's size is pinned both ways, so it can only shrink. CI runs it a second time
   with row-level security bypassed.

## 3. Decisions made while shipping

1. **Cut at the harness commit.** Everything up to the isolation harness deploys safely as the
   owner; the row-level security commit right after it does not.
2. **One push.** Every `ci.yml` job ran locally on the final tree first, as this repo does to keep
   GitHub runs down.

## 4. Next

Server step B, then the second pull request: row-level security and the isolation sweeps that
empty most of the ledger.
