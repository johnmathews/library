# The backend suite in three CI shards

> Purpose: record why the backend suite now runs as three parallel CI jobs,
> how the split is made and checked, and what the first local runs found.

## 1. Why

The last green CI runs on main took about 21 minutes, and one job set that
pace: `backend`, whose test step ran the whole suite serially in 16 to 24
minutes. The e2e shards, the next longest, took 7 to 9. GitHub's standard
runners cost nothing for a public repository, so the extra jobs are free; the
saving is the wait.

## 2. Decisions

- **Three jobs, split by test file.** `backend-shard` is a matrix of three.
  Each sets `LIBRARY_TEST_SHARD=k/3`, and the collection hook in
  `tests/conftest.py` keeps the files `tests/sharding.py` assigns to shard
  `k`. A file is the unit, so a module's fixtures are set up in one job.
- **The isolation harness never splits.** `tests/isolation/` is one unit: its
  ledger test judges the probes the rest of the harness ran in the same
  session. The bypass pass runs in whichever shard got the harness, and the
  gathering job checks one did.
- **Balanced by measured time.** Files go longest first into the lightest
  shard, by the seconds in `tests/test_durations.json`, which
  `scripts/test_durations.py` writes from JUnit reports. A file missing from
  it counts as the median, so a new test file needs no bookkeeping. The first
  file came from a full local run: 216 units, about 1090 s, split 363/363/363.
- **`backend` became the gathering job.** It keeps its name, so `build`,
  `promote` and ci-gate read it as before. It runs even when a shard failed
  and fails then: a skipped `backend` would read as a path skip to `build` and
  to the gate. ci-gate also lists `backend-shard` itself.
- **The split is checked, not trusted.** `scripts/check_shards.py` fails
  unless the shards agree on the collected suite, their kept tests add up to
  it, no file is in two shards, and each JUnit report holds what its shard
  kept. A split that drops a file is otherwise silent: every shard green, the
  coverage a little lower, the gate perhaps still passing.
- **One coverage data file per shard.** `COVERAGE_FILE=.coverage.shard-k`,
  merged with `coverage combine`. The upload needs `include-hidden-files`,
  since upload-artifact leaves out a name that starts with a dot.

## 3. What the local runs found

- **A nested pytest inherited the shard.** `tests/isolation/test_proves_red.py`
  runs its sabotage target in a pytest subprocess, which inherited
  `LIBRARY_TEST_SHARD` and the summary path. It split its own one-test
  collection and overwrote the shard's summary ("collected 1"); on another
  shard it would have deselected its own target. The hook now removes both
  variables from the environment as it reads them, before any test runs,
  and a test in `tests/test_sharding.py` fails without that.
- **Three shards in parallel on a laptop** took 5 to 5½ minutes each, against
  18 for the serial run on the same machine.
