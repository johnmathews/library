"""Check the backend suite's CI shards ran every collected test exactly once.

Each ``backend-shard`` job writes a summary (tests/sharding.py: the shard, how
many tests the suite collected, how many this shard kept, and its test files)
and a JUnit report. The ``backend`` job runs this over all of them before it
trusts the merged coverage and the engine-skip floors, because a split that
drops a file is otherwise silent: every shard green, the dropped tests never
run, and coverage dips by an amount the gate may absorb.

Fails when:

- a shard is missing, or there are more summaries than the shard count;
- the shards disagree on how many tests the suite collected;
- the shards' kept tests do not add up to that number;
- two shards list the same test file;
- a shard's JUnit report (``pytest-report-<shard>.xml``) holds a different
  number of testcases than it kept.

    uv run python scripts/check_shards.py --summaries shard-*.json --reports pytest-report-*.xml
"""

import argparse
import json
from pathlib import Path
from xml.etree import ElementTree


def _parse(report: Path) -> ElementTree.ElementTree:
    """Parse a JUnit report, refusing a DOCTYPE as scripts/check_engine_skips.py does."""
    raw = report.read_bytes()
    if b"<!DOCTYPE" in raw:
        raise ValueError(f"{report} contains a DOCTYPE declaration; refusing to parse it")
    return ElementTree.ElementTree(ElementTree.fromstring(raw))


class ShardCheckError(Exception):
    pass


def check(summaries: list[Path], reports: list[Path]) -> str:
    """Raise ShardCheckError naming the first problem; return a one-line verdict."""
    loaded = [json.loads(path.read_text()) for path in summaries]
    if not loaded:
        raise ShardCheckError("no shard summaries")
    counts = {entry["count"] for entry in loaded}
    if len(counts) != 1:
        raise ShardCheckError(f"shards disagree on the shard count: {sorted(counts)}")
    (count,) = counts
    indexes = sorted(entry["shard"] for entry in loaded)
    if indexes != list(range(1, count + 1)):
        raise ShardCheckError(f"expected shards 1..{count}, got {indexes}")
    collected = {entry["collected"] for entry in loaded}
    if len(collected) != 1:
        raise ShardCheckError(f"shards collected different suites: {sorted(collected)}")
    (total,) = collected
    selected = sum(entry["selected"] for entry in loaded)
    if selected != total:
        raise ShardCheckError(f"shards kept {selected} tests between them, the suite has {total}")
    seen: dict[str, int] = {}
    for entry in loaded:
        for unit in entry["units"]:
            if unit in seen:
                raise ShardCheckError(f"{unit} is in shard {seen[unit]} and shard {entry['shard']}")
            seen[unit] = entry["shard"]
    by_shard = {entry["shard"]: entry["selected"] for entry in loaded}
    if len(reports) != count:
        raise ShardCheckError(f"expected {count} JUnit reports, got {len(reports)}")
    ran = 0
    for report in reports:
        stem = report.stem.rsplit("-", 1)[-1]
        if not stem.isdigit() or int(stem) not in by_shard:
            raise ShardCheckError(f"{report.name}: expected pytest-report-<shard>.xml")
        cases = sum(1 for _ in _parse(report).iter("testcase"))
        ran += cases
        if cases != by_shard[int(stem)]:
            raise ShardCheckError(
                f"{report.name} holds {cases} testcases; shard {stem} kept {by_shard[int(stem)]}"
            )
    if ran != total:
        raise ShardCheckError(f"the reports hold {ran} testcases, the suite has {total}")
    return f"ok: {count} shards ran {total} tests, each once, from {len(seen)} units"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--summaries", type=Path, nargs="+", required=True)
    parser.add_argument("--reports", type=Path, nargs="+", required=True)
    args = parser.parse_args(argv)
    try:
        print(check(args.summaries, args.reports))
    except ShardCheckError as error:
        print(f"error: {error}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
