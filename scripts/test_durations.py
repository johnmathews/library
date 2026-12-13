"""Write tests/test_durations.json from pytest JUnit reports: seconds per test file.

The backend suite's CI shards are balanced by these numbers (tests/sharding.py,
docs/testing.md §1.7). Regenerate when the shards' times drift apart, from the
reports of a CI run (the ``backend`` job uploads them as ``backend-test-reports``)
or a local run:

    uv run python scripts/test_durations.py pytest-report-*.xml

A testcase's time includes its setup, so a module's fixtures count against
its first test, which is the file they belong to.
"""

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path
from xml.etree import ElementTree

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tests.sharding import DURATIONS_FILE, unit_of


def _parse(report: Path) -> ElementTree.ElementTree:
    """Parse a JUnit report, refusing a DOCTYPE as scripts/check_engine_skips.py does."""
    raw = report.read_bytes()
    if b"<!DOCTYPE" in raw:
        raise ValueError(f"{report} contains a DOCTYPE declaration; refusing to parse it")
    return ElementTree.ElementTree(ElementTree.fromstring(raw))


def file_of(classname: str) -> str:
    """``tests.isolation.test_ledger.TestX`` → ``tests/isolation/test_ledger.py``.

    pytest's JUnit classname is the module path, then any test class.
    """
    parts = classname.split(".")
    for end in range(len(parts), 0, -1):
        candidate = Path(*parts[:end]).with_suffix(".py")
        if (Path(__file__).resolve().parent.parent / candidate).exists():
            return candidate.as_posix()
    return Path(*parts).with_suffix(".py").as_posix()


def durations(reports: list[Path]) -> dict[str, float]:
    seconds: dict[str, float] = defaultdict(float)
    for report in reports:
        for case in _parse(report).iter("testcase"):
            seconds[unit_of(file_of(case.get("classname", "")))] += float(case.get("time", 0))
    return {unit: round(total, 2) for unit, total in sorted(seconds.items())}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("reports", type=Path, nargs="+", help="pytest JUnit XML reports")
    parser.add_argument("-o", "--output", type=Path, default=DURATIONS_FILE)
    args = parser.parse_args(argv)
    result = durations(args.reports)
    args.output.write_text(json.dumps(result, indent=2) + "\n")
    print(f"wrote {len(result)} units, {sum(result.values()):.0f} s, to {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
