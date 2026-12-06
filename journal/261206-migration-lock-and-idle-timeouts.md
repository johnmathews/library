# Migration lock timeout, the app role's idle timeout, and the events stream's transaction

On 2026-12-06 the deploy of #286 hung for 19 minutes: migration 0093's
`ALTER TABLE households` waited on a `library_app` connection idle in
transaction for 14 hours, and every signed-in request queued behind the
`ALTER` (#287). This entry records the fix for all three parts of #287.

## 1. What changed

- **Migrations give up on a lock after 5 seconds.** `migrations/env.py` opens
  its engine with `lock_timeout = 5s` in asyncpg's `server_settings`, so every
  migration connection has it from connect time and no migration can opt out.
  A blocked migration now fails and rolls back, and WUD's script stops before
  it recreates the webserver and worker. The runbook (`docs/runbooks/deploy.md`
  §1.3) says how to find and clear the blocker and deploy again.
- **`library_app` transactions idle for 30 minutes end** (migration 0094,
  `ALTER ROLE library_app IN DATABASE ... SET idle_in_transaction_session_timeout = '30min'`),
  built like 0090's `jit = off`.
- **`GET /api/events` closes the request's session before streaming.** That
  was the leak. FastAPI 0.136 keeps a yield-dependency open until the response
  ends, and for an SSE stream that is when the tab closes. `current_user` and
  `current_household` had read `users`, `sessions`, `households` and
  `household_memberships` and set the household, so each open tab held a
  transaction and its `AccessShareLock`s for hours. Production showed three such
  connections (19, 19 and 2 minutes old) when this was checked, each last
  running the household `set_config`, which matches the incident.

## 2. Decisions

- **30 minutes, not the 5 asked for.** An audit found worker stages (extract,
  markdown, embed, matter classify, export, OCR on resume) and the Ask and
  spending-draft routes holding a `library_app` transaction across LLM,
  embedding, OCR or zip calls. One LLM attempt may take 600 s, and 1 of the
  last 95 production documents took 10 minutes. At 5 minutes Postgres would
  kill that work. John chose 30 minutes now, with #289 to move the slow calls
  out of their transactions and then lower the setting to 5.
- **`lock_timeout` in `server_settings`, not a `SET` statement.** A `SET`
  executed on the connection before `context.begin_transaction()` autobegins a
  transaction, which Alembic then treats as the caller's to commit. The
  connect-time setting needs no transaction at all.
- **Only `library_app`.** The owner runs migrations and the system role runs
  cross-household work; neither was implicated, so both keep no timeout.

## 3. Tests, each seen red

- `tests/test_db_timeouts.py`
  - The app role connects with the idle timeout and the owner does not. Red
    with 0094 removed (`'0' == '30min'` failed).
  - 0094's downgrade removes the setting and leaves 0090's `jit=off`.
  - The incident replayed: a transaction holds `households`, 0093 runs, and a
    reader queries `households` behind it. The migration must fail on its lock
    within 20 s, leave the database at 0092, and let the reader through. Red
    with the `lock_timeout` removed: the migration was still waiting at 30 s.
    The test frees the blocker on failure, so it fails instead of hanging.
- `tests/test_events_sse.py::test_an_open_stream_holds_no_transaction`: no
  backend sits idle in transaction while a stream is open. Red before the
  `events.py` fix (one idle-in-transaction pid).
- `tests/test_money_jit.py` read the role's settings as exactly `["jit=off"]`
  after `upgrade head`; it now checks membership, since 0094 adds a second.
