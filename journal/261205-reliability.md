# Household follow-ups: the reliability lane

The reliability lane of the household follow-ups run (tracking issue #272):
five units from #269, #270, #166 and the spend-day item of #267, worked in
the order W7, W4, W6, W5, W8 on one branch. There is no lane PR: the
coordinator merges the three lanes on an integration branch, runs the full
suite once and opens one PR.

## What changed

- **W7, flaky tests (#270).**
  - `tests/test_consume.py` now uses `runtime_engines`. A task's backlog
    count opened a system session, which cached an engine built from the
    default URL, and a later test reused it.
  - The MCP search-cap test attaches all three tool results to every
    assertion. Its bare "expected a tool error" had hidden what came back.
  - The migration cycle test adds `pg_stat_activity` and `pg_locks`, with
    relation names, to any failure. A new test holds a lock from a second
    session and checks that the report names the session, the lock and the
    table.
- **W4, money queries without JIT (#269).** Migration 0090 sets `jit = off`
  for `library_app` in the database. One setting covers every reader of the
  money views, readers added later included. The owner and the system role
  keep the server default. `tests/test_money_jit.py` forces JIT to qualify
  (`jit_above_cost = 0`), shows the owner's plan compiling and the app
  role's not, and round-trips 0090.
- **W6, the Amsterdam day and month (#267).**
  - Migration 0092 makes the instance's daily AI budgets count from midnight
    in `Europe/Amsterdam`, through a new `llm_spend_day_start(timestamptz)`.
    `llm_spend_today` keeps its owner, grants and `SECURITY DEFINER`.
  - The household's monthly cap counts the Amsterdam month too
    (`metering.month_start`). The budget backfill's own check binds that
    function rather than keeping a second UTC copy in SQL.
  - Tests place their rows at independently computed boundaries, across
    both clock changes (23- and 25-hour days).
- **W5, the job table, event streams and guarded loads (#269).**
  - A daily `prune_finished_jobs` (`library.job_retention`) deletes jobs that
    finished more than 30 days ago. It never touches waiting or running
    ones.
  - An open event stream checks its sign-in and its user's membership every
    30 s by the clock. It ends after sign-out, a revoked token, an expired
    session or a disabled user.
  - `jobs.py`'s six document loads go through `get_in_household`, and the
    file joins the load guard.
- **W8, a dependency gate (#166).** A `dependency-audit` job runs pip-audit
  over `uv export` and `npm audit` over the frontend lockfile, and fails on
  any finding. `ci-gate` requires it to succeed. The mcp 1.28.1 hold is an
  explicit, commented allowlist, and a test fails once mcp moves off that
  version.
- **Production, by hand (#269).** With the user's yes, `template1` and
  `postgres` had their recorded collation version refreshed to the OS's.
  Neither held a user index. All four databases now record the same version
  as the OS.

## Decisions

- **JIT off for the role, not `SET LOCAL` in each reader.** Every money
  reader is covered at once, readers added later included. The cost: a plain
  `pg_dump` restore drops the setting (`pg_dump --create` and `pg_dumpall`
  keep it), so docs/money-facts.md §6.3 says to re-run the migration's
  statement after one.
- **One definition of the cap's month.** The backfill binds
  `metering.month_start` instead of copying it into SQL. A test pins the
  Python zone to 0092's zone string, so the day and the month cannot drift
  apart.
- **Not Procrastinate's `remove_old_jobs`.** It sorts every job's events in
  one statement, deletes everything at once and leaves each periodic tick's
  record behind. Procrastinate's own trigger unlinks that record when its
  job is deleted, so the sweep deletes unlinked records past the same 30
  days. The retention period is a constant, not a setting.
- **The stream check runs by the clock.** The old membership check ran only
  after 30 quiet seconds, so a household whose events never paused was never
  checked. A test with an event every 20 ms showed that.
- **A credential of an unknown kind fails the check.** A stream never
  outlives a sign-in it cannot verify.
- **pip-audit, not `uv audit`.** uv 0.13's `audit` works but warns that it is
  experimental and may change without notice, and CI takes the latest uv.
  pip-audit is pinned in the job. OSV is the service because it carries the
  GitHub advisories that Dependabot raises.
- **The audit job has no path filter.** An advisory is published against a
  lockfile nobody changed. The gate is given `expect.dependency-audit=true`,
  so a skip is not a pass.

## Not reproduced

- **#269's canonical-sum timing (243 ms against 43 ms) was not reproduced.**
  On the synthetic shapes built here, the canonical sum's estimate stayed
  under `jit_above_cost`, so it never compiled. The measured gain is on
  `sum_amount`'s two statements: 899 ms against 417 ms, and 506 ms against
  213 ms. The gap in the issue stays unexplained. The setting covers the
  canonical sum either way, and the test forces JIT to show it.

## Gotchas

- **A test that runs app code in its own `asyncio.run`** leaves the
  process-wide engines' pooled connections bound to that loop. Every later
  test that reuses them fails with "attached to a different loop". 29 tests
  failed when the isolation suite ran after the new event stream tests, and
  all passed on their own. Dispose the
  engines inside the same loop (`library.db.dispose_engine`), as
  `runtime_engines` does.
- **asyncpg binds an interval from a `timedelta`, not a string.**
- **A red check run in a `&&` chain** stops at the first failing command,
  lint included, and then proves nothing. Run mutations from a script with a
  trap that restores the file, and look at which tests failed, not only how
  many.
- **`uv run` against a hand-edited `uv.lock`** does not run the tests. To
  mutate the lockfile in a red check, call `.venv/bin/pytest` directly.

## Follow-ups

- When #166 closes, say that its body is out of date: it says Dependabot
  covers only Docker and GitHub Actions, but `uv` and `npm` were already
  configured there (security updates, grouped).
- `promote` does not need `dependency-audit`, on purpose: the audit gates
  merges, and a new advisory on `main` does not stop an unrelated fix from
  deploying.
- `scripts/ci_gate.sh`'s message for a required job that did not succeed
  names `changes.outputs.<job>`, which is wrong for `dependency-audit`, a
  literal expectation. The wording is cosmetic.
