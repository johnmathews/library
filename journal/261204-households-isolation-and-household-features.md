# Households, part 2: isolation and the household features

> Purpose
>
> Records the second pull request that turns Library into an archive many households share
> without seeing each other's data. It turns on row-level security, closes every leak the
> isolation harness ledgered except mail routing, and adds what a household needs to live on its
> own: members, invites, switching, export, erasure, an AI spend cap, Ask on the API key and PDF
> passwords of its own. Part 1 is [261203-households-foundation.md](261203-households-foundation.md).

**Date:** 2026-12-04
**Branch:** `eng-multi-household-pr2`
**Issues:** #253

## 1. Why it could ship now

Row-level security only works when the app connects as a role that is neither a superuser nor
exempt from it, and the app now refuses to start otherwise. Server step B gave the api and worker
the `library_app` and `library_system` logins, and `/healthz` reported `db_role` false/false on
the live server before this merge.

## 2. What it carries

1. **Row-level security** (migration 0049 onward) on every household table, with one policy: a
   row is visible only in its own household. The app's own filters stay on top of it.
2. **The isolation sweeps.** Every route, MCP tool, the event stream and the pipeline are probed
   against two twin households and a decoy. The ledger of known leaks is down to one entry,
   `email.routing`, which the next pull request closes.
3. **Per-household data.** Storage roots and duplicate detection, money and charts, the taxonomy
   and its defaults, name and address matching, full-text and semantic search, Ask and saved
   views, MCP tokens and connections, events and jobs.
4. **Roles.** The operator runs the instance; household owners, admins, members and viewers run a
   household.
5. **Household features.** Members and invites, switching the household a browser session works
   in, exporting a household, erasing it, and deleting your own account.
6. **AI spend.** Every model call goes through one metered ledger, and each household has a
   monthly cap. Household 1 starts with $50 of its own (migration 0060), because it already had a
   month of spend when caps arrived; every other household starts on the $5 default.
7. **A write from a stale page is refused.** A browser request that names a household other than
   the one the session works in gets `409 household_changed` before any work.
8. **Ask outside the operator's household** runs on the API key, never the subscription.
9. **PDF passwords per household**, encrypted with `LIBRARY_SECRET_KEY` and tried only on that
   household's uploads.

## 3. Decisions made while shipping

1. **W25 and W26 ride along.** Both work on the live server without new settings: without
   `LIBRARY_SECRET_KEY`, households' password lists stay empty and household 1 keeps the
   environment list, so server step C can follow the merge.
2. **The database image pin follows live.** The compose file and the test container now pin the
   pgvector digest the server runs. On it, the MCP `library_stats` tool returned its counts in a
   different key order, which the isolation probe read as a change; both maps now come in a fixed
   order.
3. **One push.** Every `ci.yml` job ran locally on the final tree first.

## 4. Next

Server step C (`LIBRARY_SECRET_KEY` and the mail-in settings), then the pull request that routes
mail by each household's plus-address and empties the ledger.
