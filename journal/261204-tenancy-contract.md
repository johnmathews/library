# The tenancy contract

W37 of the multi-household plan: the last step of expand, code, contract.
Every image from this release writes each row's household itself, so what was
kept for the image before households goes. Migration 0082, plus the code that
relied on it.

## What changed

- **The `household_id` default.** The 34 columns that defaulted to 1 now
  default to `app_household_id()`, the household of the transaction. With
  none set, a row is refused (`NOT NULL`) instead of being filed into
  household 1. The Python-side default (`tenancy.household_id_default`, with
  its `STRICT` switch and its fallback to 1) is gone: the database default is
  the only one.
- **The 28 single-column foreign keys** between household tables, each
  doubled by the composite key migration 0047 added, are dropped.
- **Household tasks require `household_id`.** A job without one fails before
  any work with `JobHouseholdMissingError`, not retried. 0082 gives every
  waiting `todo` or `doing` household job the household of its document, held
  email or export, and cancels a `todo` one whose row is gone.
- **The legacy storage fallback is gone.** Nothing reads or deletes
  `{data_dir}/originals` or `{data_dir}/derived`. The api and the worker
  refuse to start while a file is left there. The host had already run
  `adopt-legacy` (server step C1).
- **`library user add` needs a household:** `--new-household`,
  `--household-of` or `--household`. CI's e2e and smoke users pass
  `--household 1`.

## Decisions

1. **The 11 instance-wide uniques were already gone.** The plan put them in
   W37, but the W14 and W16 amendments had 0050, 0051 and 0052 drop them. 0082
   drops none. A head catalog test pins all 11 absent and the signup startup
   check passing, and checks that the same check finds all 11 at 0049.
2. **No tenancy index is redundant at head.** The only prefix-redundant btree
   indexes (`ix_documents_sender_id`, `ix_fx_rates_currency`) predate
   households and were left alone.
3. **A session with no household of its own follows the context.** This was
   the one real hazard of removing the Python default. That default stamped
   rows from `current_household` at flush time. The database default stamps
   from the Postgres setting, which a system session never had. The email
   poll runs on system sessions inside `household_context(h)`, and erasure
   reseeds inside one too, so both relied on the Python default. The setting
   now follows the context in any session without
   `session.info["household_id"]`. It is set when the transaction begins and
   again before a flush or an ORM `INSERT` once the context has changed. A
   per-session cache keeps that to one statement per change. It is dropped
   when the transaction or a savepoint ends, because a rollback undoes the
   setting. It is kept when the subtransaction SQLAlchemy opens inside every
   flush ends: that is no savepoint. The first version dropped it there too,
   which was safe but sent the setting before every flush; a mutation run
   showed the savepoint test could not tell, so a test now counts the
   statements. A session bound to a household keeps its own, which row-level
   security checks.
4. **Backfill rather than refuse.** WUD runs the migration unattended, so a
   queue that has not drained must not stop the upgrade or leave the stack
   down. `doing` jobs are backfilled too, because a failed attempt goes back
   to `todo` with the same arguments. A job whose row is gone could only have
   failed, so it is cancelled the way Procrastinate's own cancel does it.
5. **The rollout window.** While migrate runs, the previous image still runs.
   Its only path that queues a household job without a household is a job
   for a document that no longer exists. That job would fail anyway, and now
   it fails at once with a clear error. A real worker run in the tests fails
   such a job and then processes the next one.
6. **The downgrade is one-way in practice.** Back to 0063, the revision before it, always works.
   Further back, 0052's downgrade cannot recreate `uq_senders_name` once two
   households share a sender name. The whole chain is one transaction, so
   nothing is applied, 0082's downgrade included, and a test pins that.

## How it was checked

- The 0082 tests in `tests/test_migrations.py`, all against real Postgres:
  - The round trip, twice. The 28 keys come back byte for byte, every other
    key is untouched, and the defaults go back to 1.
  - The guard refuses a missing composite twin.
  - An insert naming every required column but `household_id`, on each of
    the 34 tables. It is refused with no household set and stamped 2 with
    household 2 set. At 0063 both cases went into 1.
  - The job backfill, including orphans, finished jobs and non-household
    tasks.
  - The one-way downgrade.
- `tests/test_tenancy_context.py`:
  - With no household set, a row is refused.
  - A link row the ORM writes for household 2 lands in household 2.
  - A system session writes inside `transaction_in_household` and is refused
    after it.
  - A system session opened with no household files each flush in the
    household of the context around it (the email poll's shape), sends the
    setting once per change of household rather than once per flush, and a
    rolled-back savepoint does not leave a stale setting behind.
- `tests/test_job_households.py`: every household task refuses a call
  without its household, and the real worker run described in decision 5.
- `tests/test_legacy_storage_startup.py`: the api and the worker refuse a
  legacy file, and the api starts once the file is moved.
- Eleven mutations, each turning a named test red on an assertion: the default
  left at 1, no job backfill, no cancel, no twin guard, no re-sync before a
  flush, the cache kept past a savepoint, the cache dropped after every flush,
  no job refusal, the api or the worker starting beside a legacy file, and
  `user add` without a household.
- Tests that wrote rows with raw SQL and no `household_id` relied on
  `DEFAULT 1`; they now name household 1, as the suite's fixtures do.

## After the gate

The reviewer found two gaps, both latent (no code hits them today):

- **A savepoint inside `transaction_in_household`.** `after_begin` fires for
  a savepoint too, and handed Postgres the session's own household, not the
  block's. A session bound to household 1 seeding a new household inside a
  savepoint would have had the seed refused, or a defaulted row filed into
  household 1. The block's household now sits in `session.info` and outranks
  the session's own; a test seeds inside a savepoint inside the block, and is
  red without the fix.
- **A raw `text()` `INSERT`.** The ORM listeners cannot read one, so it is not
  handed the context's household. `src/` has none; a source scan
  (`tests/test_household_raw_inserts.py`) keeps every one into a household
  table naming `household_id`, and is shown red by a probe line.

## A race in a dashboard spec

CI's mobile shard went red on `dashboard-layouts.spec.ts` ("the table shows
where it fits…") on both attempts. W37 does not cause it. `settledLayout` reads
`data-layout`, then measures the table. When the first read lands in the one
frame before the fit check switches to the list, the table is unmounted
before it can be measured. `evaluate` then waits for a `doc-table` with no
timeout, so its `.catch` never fires, and the poll times out. The spec now
gives `evaluate` a 1 s timeout. A throwaway spec showed the hang without it
and `-1` with it.
