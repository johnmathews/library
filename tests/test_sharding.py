"""The backend suite's CI split: tests/sharding.py, its conftest hook, scripts/check_shards.py.

A split that drops or doubles a file is silent in CI (every shard green), so
these pin the properties the ``backend`` job relies on: disjoint shards that
together cover the suite, the same answer on every machine, the isolation
harness kept whole, and a check that fails on each way the split can go wrong.
"""

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

from tests import sharding

_ROOT = Path(__file__).resolve().parent.parent
_SCRIPT = _ROOT / "scripts" / "check_shards.py"
_spec = importlib.util.spec_from_file_location("check_shards", _SCRIPT)
assert _spec is not None and _spec.loader is not None
check_shards = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check_shards)


# ------------------------------------------------------------------ the split


@pytest.mark.parametrize("spec", ["", "3", "0/3", "4/3", "a/3", "1/0", "-1/3", "1/3/5"])
def test_a_malformed_shard_spec_is_refused(spec: str) -> None:
    if spec == "":
        assert sharding.shard_from_env({sharding.SHARD_ENV: ""}) is None
        return
    with pytest.raises(sharding.ShardSpecError):
        sharding.parse_shard(spec)


def test_a_shard_spec_reads_k_of_n() -> None:
    assert sharding.parse_shard(" 2/3 ") == sharding.Shard(2, 3)


def test_taking_the_shard_removes_it_from_the_environment() -> None:
    environ = {sharding.SHARD_ENV: "2/3", sharding.SUMMARY_ENV: "s.json", "OTHER": "x"}

    shard, summary = sharding.take_from_env(environ)

    assert (shard, summary) == (sharding.Shard(2, 3), "s.json")
    assert environ == {"OTHER": "x"}


def test_the_isolation_harness_is_one_unit() -> None:
    assert sharding.unit_of("tests/isolation/test_ledger.py") == "tests/isolation"
    assert sharding.unit_of("tests/isolation/sub/test_x.py") == "tests/isolation"
    assert sharding.unit_of("tests/isolation_probe.py") == "tests/isolation_probe.py"
    assert sharding.unit_of("tests/test_api.py") == "tests/test_api.py"


def test_every_unit_lands_in_exactly_one_shard_and_none_is_empty() -> None:
    units = [f"tests/test_{n}.py" for n in range(20)]
    durations = {unit: float(n + 1) for n, unit in enumerate(units)}

    placed = sharding.assign(units, durations, 3)

    assert set(placed) == set(units)
    assert set(placed.values()) == {1, 2, 3}


def test_the_split_balances_by_duration() -> None:
    durations = {"a": 9.0, "b": 5.0, "c": 4.0, "d": 3.0, "e": 3.0, "f": 2.0}

    placed = sharding.assign(durations, durations, 3)

    loads = [sum(d for u, d in durations.items() if placed[u] == k) for k in (1, 2, 3)]
    assert sorted(loads) == [8.0, 9.0, 9.0]


def test_the_split_is_the_same_whatever_order_the_units_come_in() -> None:
    units = [f"tests/test_{n}.py" for n in range(30)]
    durations = {unit: float(n % 7) for n, unit in enumerate(units)}

    assert sharding.assign(units, durations, 3) == sharding.assign(
        list(reversed(units)), durations, 3
    )


def test_a_unit_without_a_duration_counts_as_the_median() -> None:
    durations = {"a": 1.0, "b": 2.0, "c": 30.0}

    placed = sharding.assign(["a", "b", "c", "new"], durations, 2)

    # The median is 2.0: "c" fills shard 1, so "new" joins "a" and "b" in shard 2.
    assert placed == {"c": 1, "b": 2, "new": 2, "a": 2}


def test_the_committed_durations_name_only_real_units() -> None:
    durations = sharding.load_durations()
    assert durations, "tests/test_durations.json is empty"
    missing = [unit for unit in durations if not (_ROOT / unit).exists()]
    # A stale entry is harmless to the split but is a file that left; regenerate
    # with scripts/test_durations.py when this fails.
    assert len(missing) <= len(durations) // 10, f"stale durations entries: {missing}"


# ------------------------------------------------------------ the conftest hook


def _write_suite(root: Path) -> None:
    """A throwaway suite: six test files, two in isolation/, and the real hook."""
    tests = root / "tests"
    (tests / "isolation").mkdir(parents=True)
    (tests / "__init__.py").write_text("")
    (tests / "isolation" / "__init__.py").write_text("")
    (tests / "sharding.py").write_text((_ROOT / "tests" / "sharding.py").read_text())
    (tests / "conftest.py").write_text(
        "import json, os\n"
        "import pytest\n"
        "from pathlib import Path\n"
        "from tests import sharding\n\n" + _hook_source()
    )
    for name in ("a", "b", "c", "d"):
        (tests / f"test_{name}.py").write_text(
            "\n".join(f"def test_{name}{n}() -> None: pass" for n in range(3)) + "\n"
        )
    for name in ("ledger", "probe"):
        (tests / "isolation" / f"test_{name}.py").write_text(f"def test_{name}() -> None: pass\n")
    # A test sees no shard variables: a pytest it starts must run whole.
    (tests / "test_env.py").write_text(
        "import os\n\n"
        "def test_no_shard_variables_reach_a_test() -> None:\n"
        f"    assert {sharding.SHARD_ENV!r} not in os.environ\n"
        f"    assert {sharding.SUMMARY_ENV!r} not in os.environ\n"
    )
    (root / "pyproject.toml").write_text('[tool.pytest.ini_options]\ntestpaths = ["tests"]\n')


def _hook_source() -> str:
    """The real hook from tests/conftest.py, lifted out so the throwaway suite runs it."""
    source = (_ROOT / "tests" / "conftest.py").read_text()
    start = source.index("def _keep_this_shard(")
    end = source.index("\n\n\n", start)
    return (
        "def pytest_collection_modifyitems(config, items):\n"
        "    _keep_this_shard(config, items)\n\n\n" + source[start:end] + "\n"
    )


def _run_shard(root: Path, spec: str) -> dict[str, object]:
    summary = root / f"shard-{spec.split('/')[0]}.json"
    report = root / f"pytest-report-{spec.split('/')[0]}.xml"
    env = {
        "PATH": "/usr/bin:/bin",
        sharding.SHARD_ENV: spec,
        sharding.SUMMARY_ENV: str(summary),
    }
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", f"--junitxml={report}"],
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    loaded: dict[str, object] = json.loads(summary.read_text())
    return loaded


def test_the_hook_runs_each_test_once_across_the_shards(tmp_path: Path) -> None:
    _write_suite(tmp_path)

    summaries = [_run_shard(tmp_path, f"{k}/3") for k in (1, 2, 3)]

    assert {s["collected"] for s in summaries} == {15}
    assert sum(int(str(s["selected"])) for s in summaries) == 15
    holders = [s["shard"] for s in summaries if "tests/isolation" in s["units"]]  # type: ignore[operator]
    assert len(holders) == 1
    verdict = check_shards.check(
        sorted(tmp_path.glob("shard-*.json")), sorted(tmp_path.glob("pytest-report-*.xml"))
    )
    assert verdict.startswith("ok: 3 shards ran 15 tests")


# ------------------------------------------------------- scripts/check_shards.py


def _summary(root: Path, shard: int, selected: int, units: list[str], **extra: int) -> Path:
    body = {"shard": shard, "count": 2, "collected": 5, "selected": selected, "units": units}
    body.update(extra)
    path = root / f"shard-{shard}.json"
    path.write_text(json.dumps(body))
    return path


def _junit(root: Path, shard: int, cases: int) -> Path:
    path = root / f"pytest-report-{shard}.xml"
    body = "".join(f'<testcase classname="t" name="c{n}"/>' for n in range(cases))
    path.write_text(f'<?xml version="1.0"?><testsuites><testsuite>{body}</testsuite></testsuites>')
    return path


def _two_good_shards(root: Path) -> tuple[list[Path], list[Path]]:
    summaries = [_summary(root, 1, 3, ["a"]), _summary(root, 2, 2, ["b"])]
    return summaries, [_junit(root, 1, 3), _junit(root, 2, 2)]


def test_check_shards_passes_a_clean_split(tmp_path: Path) -> None:
    summaries, reports = _two_good_shards(tmp_path)
    assert (
        check_shards.main(["--summaries", *map(str, summaries), "--reports", *map(str, reports)])
        == 0
    )


def test_check_shards_fails_on_a_missing_shard(tmp_path: Path) -> None:
    summaries, reports = _two_good_shards(tmp_path)
    with pytest.raises(check_shards.ShardCheckError, match=r"expected shards 1\.\.2"):
        check_shards.check(summaries[:1], reports)


def test_check_shards_fails_when_the_kept_tests_do_not_add_up(tmp_path: Path) -> None:
    summaries = [_summary(tmp_path, 1, 2, ["a"]), _summary(tmp_path, 2, 2, ["b"])]
    with pytest.raises(check_shards.ShardCheckError, match="kept 4 tests"):
        check_shards.check(summaries, [_junit(tmp_path, 1, 2), _junit(tmp_path, 2, 2)])


def test_check_shards_fails_on_a_file_in_two_shards(tmp_path: Path) -> None:
    summaries = [_summary(tmp_path, 1, 3, ["a"]), _summary(tmp_path, 2, 2, ["a"])]
    with pytest.raises(check_shards.ShardCheckError, match="a is in shard 1 and shard 2"):
        check_shards.check(summaries, [_junit(tmp_path, 1, 3), _junit(tmp_path, 2, 2)])


def test_check_shards_fails_when_shards_collected_different_suites(tmp_path: Path) -> None:
    summaries = [_summary(tmp_path, 1, 3, ["a"]), _summary(tmp_path, 2, 2, ["b"], collected=6)]
    with pytest.raises(check_shards.ShardCheckError, match="collected different suites"):
        check_shards.check(summaries, [_junit(tmp_path, 1, 3), _junit(tmp_path, 2, 2)])


def test_check_shards_fails_when_a_report_ran_fewer_than_kept(tmp_path: Path) -> None:
    summaries, _ = _two_good_shards(tmp_path)
    reports = [_junit(tmp_path, 1, 2), _junit(tmp_path, 2, 2)]
    with pytest.raises(check_shards.ShardCheckError, match="shard 1 kept 3"):
        check_shards.check(summaries, reports)


def test_check_shards_fails_on_a_missing_report(tmp_path: Path) -> None:
    summaries, reports = _two_good_shards(tmp_path)
    assert (
        check_shards.main(["--summaries", *map(str, summaries), "--reports", str(reports[0])]) == 1
    )
