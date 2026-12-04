# Fair job scheduling across households

> Purpose
>
> Records how the one worker shares its time between households: each job is ranked by how
> much its household already has waiting, so one household's large upload cannot hold up
> another household's single document.

**Date:** 2026-12-04
**Branch:** `worktree-eng-multi-household` (plan unit W28)
**Issues:** #253

## 1. The problem

Procrastinate runs the waiting job with the highest priority first and the oldest first within
one priority, and every job was queued at priority 0. A household that uploaded 500 documents
put 500 jobs ahead of anything another household uploaded after it, and the email poll and the
sweeps waited behind them too.

## 2. Decisions

1. **Rank by backlog at queueing time.** A household's job is queued at minus the number of its
   jobs already waiting, capped at 1,000,000. A household with nothing waiting queues at 0 and
   runs next, and two backlogs interleave. The ranking is done once, in `defer_in_household`, the
   one place every job is queued, so exports and held-mail jobs rank like document jobs.
2. **Follow-ups inherit.** A follow-up a household task queues in its own household (the
   thumbnail and matter classification after OCR and extraction) takes the running job's
   priority rather than the backlog's. A document's later stages keep the place its first job
   had, so the first document of a backlog finishes first.
3. **A wrapper, not new task signatures.** Procrastinate hands a task its job only when the task
   is registered with `pass_context`, and many tests call task functions directly. `_household_task`
   registers each household task with `pass_context` and strips the context before calling the
   body, which keeps every signature and every direct call as it was. A contextvar carries the
   priority while the body runs.
4. **Fixed priorities where waiting is wrong.** The eight periodic tasks declare priority 100 and
   the erasure 50. A test reads every periodic task from Procrastinate's registry, so a new one
   without the priority goes red.
5. **Best-effort ranking.** A backlog that cannot be read is logged and the job is queued at the
   default priority. Losing the ranking is better than losing the job.
6. **A partial index for the count.** Migration 0062 indexes the household argument, cast to
   `bigint`, over waiting jobs only. An earlier full expression index on the household argument
   made the Jobs list slower (`docs/jobs-and-notifications.md` §1.2.4). This one cannot be used by
   the list, which has no status condition. EXPLAIN ANALYZE on 20,000 synthetic jobs showed the
   list's plan and time unchanged, and Procrastinate's fetch still uses its own priority index.

## 3. Verification

- The acceptance test runs on a real Postgres with Procrastinate's own `procrastinate_fetch_job_v2`.
  Household A queues 50 jobs and B queues 1, and B's job is among the first two fetched. Without
  the ranking it is 51st.
- The email poll, queued by Procrastinate's own periodic deferrer behind a backlog, is fetched
  first. So is an erasure.
- Eight mutations (no ranking, no inheritance, inheritance across households, the poll or the
  erasure without its priority, the wrapper dropping the context, counting other households,
  counting running jobs) each turned at least one test red.
- The migration test asserts the household is the index condition of the backlog query's plan. A
  first version only checked that the index appeared in the plan, which a mismatched cast also
  passes, because Postgres can scan a partial index for its `WHERE` clause alone.

## 4. Left open

- `send_account_email` is in no household and queues at 0, beside a fresh household's work. A
  signup verification mail could wait behind several households' first jobs. That has not been
  seen; raise its priority if it is.
