"""Split the backend suite across CI jobs: which test files run in which shard.

CI runs the suite as several parallel ``backend-shard`` jobs (docs/testing.md
§1.7). Each sets ``LIBRARY_TEST_SHARD=k/n``, and ``tests/conftest.py`` keeps
only the tests of the files assigned to shard ``k``. Unset, nothing is split:
a local run is the whole suite.

The unit of splitting is a test file, so a module's fixtures are set up in one
job only. ``tests/isolation/`` is one unit: its ledger test judges the probes
the rest of the harness ran in the same session, so the harness never splits.

Files are balanced by the seconds each took, from ``tests/test_durations.json``
(``scripts/test_durations.py`` writes it from a JUnit report). A file missing
from it counts as the median, so a new test file needs no bookkeeping; the
balance drifts as files grow, and regenerating the file restores it. Every job
computes the same assignment from the same collection, so the shards are
disjoint and together cover every test; the ``backend`` job checks that from
each shard's summary (``scripts/check_shards.py``).
"""

import json
import os
import statistics
from collections.abc import Iterable, Mapping, MutableMapping
from dataclasses import dataclass
from pathlib import Path

#: The environment variable a CI job sets to run one shard, as ``k/n``.
SHARD_ENV = "LIBRARY_TEST_SHARD"

#: Where a shard writes what it selected, for scripts/check_shards.py.
SUMMARY_ENV = "LIBRARY_TEST_SHARD_SUMMARY"

#: Seconds per unit, from the last CI run (scripts/test_durations.py).
DURATIONS_FILE = Path(__file__).resolve().parent / "test_durations.json"

#: Directories that run as one unit, never split across shards.
WHOLE_DIRECTORIES: tuple[str, ...] = ("tests/isolation",)


class ShardSpecError(ValueError):
    """``LIBRARY_TEST_SHARD`` is not ``k/n`` with ``1 <= k <= n``."""


@dataclass(frozen=True)
class Shard:
    index: int  # 1-based
    count: int


def parse_shard(spec: str) -> Shard:
    """Read ``k/n``; refuse anything else rather than run a wrong slice."""
    parts = spec.strip().split("/")
    if len(parts) != 2 or not all(part.isdigit() for part in parts):
        raise ShardSpecError(f"{SHARD_ENV}={spec!r}: expected k/n, like 2/3")
    index, count = int(parts[0]), int(parts[1])
    if not 1 <= index <= count:
        raise ShardSpecError(f"{SHARD_ENV}={spec!r}: k must be between 1 and n")
    return Shard(index, count)


def shard_from_env(environ: Mapping[str, str] = os.environ) -> Shard | None:
    spec = environ.get(SHARD_ENV, "").strip()
    return parse_shard(spec) if spec else None


def take_from_env(environ: MutableMapping[str, str] = os.environ) -> tuple[Shard | None, str]:
    """Read the shard and the summary path, and remove both from the environment.

    Removed so a pytest the suite starts itself (tests/isolation's
    test_proves_red runs its sabotage target in a subprocess) runs its own
    collection whole: inheriting the variables, it would split a one-test
    collection, maybe deselect that test, and overwrite this shard's summary.
    """
    shard = shard_from_env(environ)
    summary = environ.get(SUMMARY_ENV, "").strip()
    environ.pop(SHARD_ENV, None)
    environ.pop(SUMMARY_ENV, None)
    return shard, summary


def unit_of(path: str) -> str:
    """The unit a test file belongs to: its own path, or its whole directory."""
    for directory in WHOLE_DIRECTORIES:
        if path == directory or path.startswith(directory + "/"):
            return directory
    return path


def load_durations(path: Path = DURATIONS_FILE) -> dict[str, float]:
    if not path.exists():
        return {}
    loaded = json.loads(path.read_text())
    return {str(unit): float(seconds) for unit, seconds in loaded.items()}


def assign(units: Iterable[str], durations: Mapping[str, float], count: int) -> dict[str, int]:
    """Place each unit in a shard (1-based), longest first into the lightest.

    Deterministic: the same units and durations give the same answer on every
    machine. Ties on weight break by name, ties on load by shard number.
    """
    unique = sorted(set(units))
    known = [durations[unit] for unit in unique if unit in durations]
    fallback = statistics.median(known) if known else 1.0
    weight = {unit: durations.get(unit, fallback) for unit in unique}
    loads = [0.0] * count
    placed: dict[str, int] = {}
    for unit in sorted(unique, key=lambda u: (-weight[u], u)):
        lightest = min(range(count), key=lambda shard: (loads[shard], shard))
        loads[lightest] += weight[unit]
        placed[unit] = lightest + 1
    return placed
