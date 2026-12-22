"""Structural checks on .github/workflows/ci.yml.

`tests/test_ci_gate.py` tests what `scripts/ci_gate.sh` does with the results it
is given. This file tests what the workflow actually gives it, and the path
filters that decide which jobs run. Neither can be seen in a unit test of the
script, and a mistake in either is silent: a job listed in `needs:` but not in
the gate's arguments is waited for and then ignored, and a filter that puts a
path in the wrong bucket skips (or runs) e2e with a green gate either way.

Path matching uses `PurePosixPath.full_match` (Python 3.13). dorny/paths-filter
uses picomatch; for the pattern shapes in this file (literal names and a
trailing `/**`) the two agree.
"""

import re
import tomllib
from pathlib import Path, PurePosixPath
from typing import Any

import pytest
import yaml

_ROOT = Path(__file__).resolve().parent.parent
_WORKFLOW = _ROOT / ".github" / "workflows" / "ci.yml"

# `"name=${{ needs.<job>.result }}"` arguments in ci-gate's run block.
_RESULT_ARG = re.compile(r'"([\w-]+)=\$\{\{\s*needs\.([\w-]+)\.result\s*\}\}"')


def _workflow() -> dict[str, Any]:
    loaded: dict[str, Any] = yaml.safe_load(_WORKFLOW.read_text())
    return loaded


def _jobs() -> dict[str, Any]:
    jobs: dict[str, Any] = _workflow()["jobs"]
    return jobs


def _gate_run() -> str:
    steps = _jobs()["ci-gate"]["steps"]
    runs = [step["run"] for step in steps if "ci_gate.sh" in step.get("run", "")]
    assert len(runs) == 1, f"expected one ci_gate.sh step in ci-gate, found {len(runs)}"
    run: str = runs[0]
    return run


def _filters() -> dict[str, list[str]]:
    """The paths-filter `filters:` block — a YAML document inside a string."""
    steps = _jobs()["changes"]["steps"]
    blocks = [
        step["with"]["filters"]
        for step in steps
        if str(step.get("uses", "")).startswith("dorny/paths-filter@")
    ]
    assert len(blocks) == 1, f"expected one paths-filter step in changes, found {len(blocks)}"
    filters: dict[str, list[str]] = yaml.safe_load(blocks[0])
    return filters


def _squash(expression: str) -> str:
    return " ".join(expression.split())


def test_gate_judges_every_job_it_waits_for() -> None:
    """ci-gate's `needs:` and its `name=${{ needs.name.result }}` arguments agree.

    A job only in `needs:` is waited for and then ignored; a job only in the
    arguments renders as `name=` (an empty context), which the script rejects —
    so the first direction is the silent one, but both are checked.
    """
    needs = set(_jobs()["ci-gate"]["needs"])
    pairs = _RESULT_ARG.findall(_gate_run())

    mismatched = [(name, job) for name, job in pairs if name != job]
    assert not mismatched, f"argument name differs from the job it reads: {mismatched}"
    assert {job for _, job in pairs} == needs, (
        f"needs-only: {sorted(needs - {job for _, job in pairs})}; "
        f"arguments-only: {sorted({job for _, job in pairs} - needs)}"
    )


def test_e2e_runs_exactly_when_the_gate_requires_it() -> None:
    """One output decides "needs e2e"; the job's `if:` and the gate both read it.

    If the job read anything else, the two could disagree: e2e skipped while
    the gate was told it was optional, which is the accidental-skip hole.
    """
    jobs = _jobs()

    assert _squash(str(jobs["e2e"]["if"])) == "needs.changes.outputs.e2e == 'true'"
    assert '"expect.e2e=${{ needs.changes.outputs.e2e }}"' in _gate_run()


def test_main_always_needs_e2e() -> None:
    """`promote` needs e2e, and the image bakes docs/*.md, so main cannot skip it."""
    jobs = _jobs()
    output = _squash(str(jobs["changes"]["outputs"]["e2e"]))

    assert "github.ref == 'refs/heads/main'" in output, output
    for area in ("backend", "frontend", "ci"):
        assert f"steps.filter.outputs.{area} == 'true'" in output, (area, output)
    assert "docs" not in output, f"a docs-only change must not need e2e: {output}"
    assert "e2e" in jobs["promote"]["needs"]


def test_backend_suite_runs_on_docs_changes() -> None:
    """Tests read docs/ (check_docs.py's plan, module map and index)."""
    condition = _squash(str(_jobs()["backend"]["if"]))

    assert "needs.changes.outputs.docs == 'true'" in condition, condition


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("docs/mcp.md", {"docs"}),
        ("docs/archive/x.md", {"docs"}),
        ("journal/261105-x.md", set()),
        ("README.md", set()),
        ("frontend/README.md", {"frontend"}),
        ("frontend/e2e/fixtures/note-fixture.md", {"frontend"}),
        (".github/workflows/ci.yml", {"ci"}),
        (".github/dependabot.yml", {"ci"}),
        ("src/library/app.py", {"backend"}),
        ("scripts/ci_gate.sh", {"backend"}),
        # Read at runtime from inside the image (Dockerfile COPY); compose-smoke
        # checks both are there, so a change to either must run it.
        ("models/ocr/latin_PP-OCRv5_rec_mobile.onnx", {"backend"}),
        ("recall-baseline.json", {"backend"}),
        # Run by compose's db-roles one-shot; compose-smoke is what proves it.
        ("docker/db-roles.sql", {"backend"}),
    ],
)
def test_path_classification(path: str, expected: set[str]) -> None:
    matched = {
        name
        for name, patterns in _filters().items()
        if any(PurePosixPath(path).full_match(pattern) for pattern in patterns)
    }

    assert matched == expected, f"{path}: filters {sorted(matched)}, expected {sorted(expected)}"


def test_every_job_has_a_time_limit() -> None:
    """GitHub's default is 360 minutes; an apt stall once held a shard for 27."""
    unlimited = [name for name, job in _jobs().items() if "timeout-minutes" not in job]

    assert not unlimited, f"jobs without timeout-minutes: {unlimited}"


@pytest.mark.parametrize(
    "step_name", ["Install OCR system packages", "Install Playwright system dependencies"]
)
def test_apt_steps_use_the_retry_script(step_name: str) -> None:
    """Both apt steps share scripts/ci_apt_retry.sh (retry + mirror switch), not a private loop."""
    runs = [
        step["run"]
        for job in _jobs().values()
        for step in job.get("steps", [])
        if step.get("name") == step_name
    ]

    assert len(runs) == 1, f"expected one '{step_name}' step, found {len(runs)}"
    assert "scripts/ci_apt_retry.sh" in runs[0], runs[0]
    assert "for attempt in" not in runs[0], "the retry loop belongs in the script"


#: Each package whose advisories the dependency audit ignores, and the version
#: it is held on. An allowlist entry is only true of that version: once the
#: package moves, its entries must go (docs/testing.md §1.6).
HOLDS: dict[str, str] = {"mcp": "1.28.1", "pillow": "13.0.0"}

#: The advisories each hold covers, as the job's allowlist names them.
HELD_ADVISORIES: dict[str, set[str]] = {
    "mcp": {
        "GHSA-qx49-fqc8-xw99",
        "GHSA-5h93-6whr-6q8j",
        "GHSA-w4fh-qvv9-3v23",
        "GHSA-84m7-p3x7-pcfv",
        "GHSA-rwrf-2pqf-9j8j",
    },
    "pillow": {"GHSA-rr9w-vmjp-9cg9"},
}


def _audit_job() -> dict[str, Any]:
    job: dict[str, Any] = _jobs()["dependency-audit"]
    return job


def _locked_version(package: str) -> str:
    lock = tomllib.loads((_ROOT / "uv.lock").read_text())
    versions = [entry["version"] for entry in lock["package"] if entry["name"] == package]
    assert len(versions) == 1, f"{package}: {versions} in uv.lock"
    return str(versions[0])


def test_the_dependency_audit_runs_on_every_push_and_the_gate_requires_it() -> None:
    """No `if:` and no `needs:`: an advisory lands on a lockfile nobody changed.

    The gate needs it and is told it must succeed, so a skip is not a pass.
    """
    job = _audit_job()
    assert "if" not in job and "needs" not in job, job
    assert "dependency-audit" in _jobs()["ci-gate"]["needs"]
    assert '"expect.dependency-audit=true"' in _gate_run()


def test_the_dependency_audit_reads_both_lockfiles() -> None:
    runs = " ".join(step.get("run", "") for step in _audit_job()["steps"])

    assert "uv export --frozen" in runs and "--all-groups" in runs, runs
    assert "pip-audit==" in runs, "pip-audit must be pinned: Dependabot does not bump uvx pins"
    assert "--ignore-vuln" in runs and "$PIP_AUDIT_IGNORE" in runs, runs
    npm = [s for s in _audit_job()["steps"] if "npm audit" in s.get("run", "")]
    assert len(npm) == 1 and npm[0]["working-directory"] == "frontend", npm
    assert "--audit-level=low" in npm[0]["run"], "any severity must fail the job"
    assert "--omit" not in npm[0]["run"], "dev dependencies are audited too"


def test_the_allowlist_is_exactly_the_documented_holds() -> None:
    """Every ignored advisory belongs to a hold, and every hold is still in force.

    When this fails because a held package moved (an upgrade): delete its
    entries from the job's PIP_AUDIT_IGNORE and from HOLDS and HELD_ADVISORIES.
    """
    allowlist = set(str(_audit_job()["env"]["PIP_AUDIT_IGNORE"]).split())

    assert allowlist == set().union(*HELD_ADVISORIES.values()), allowlist
    assert set(HELD_ADVISORIES) == set(HOLDS)
    for package, version in HOLDS.items():
        assert _locked_version(package) == version, (
            f"{package} is no longer on {version}, the version its allowlisted advisories "
            "were judged for: remove them from the dependency-audit job"
        )


def test_nothing_uses_the_part_of_pillow_its_hold_covers() -> None:
    """The pillow hold is only sound while Library never touches ``ImageMath``."""
    users = [path for path in (_ROOT / "src").rglob("*.py") if "ImageMath" in path.read_text()]

    assert not users, f"{users} use ImageMath: GHSA-rr9w-vmjp-9cg9 now reaches Library"


# ------------------------------------------------------- the backend suite's shards


def _step(job: str, name: str) -> dict[str, Any]:
    steps = [step for step in _jobs()[job]["steps"] if step.get("name") == name]
    assert len(steps) == 1, f"expected one '{name}' step in {job}, found {len(steps)}"
    step: dict[str, Any] = steps[0]
    return step


def test_every_shard_says_the_same_shard_count() -> None:
    """The matrix is the count; the env and the job name agree with it (docs/testing.md §1.7)."""
    job = _jobs()["backend-shard"]
    shards = job["strategy"]["matrix"]["shard"]
    count = len(shards)
    env = _step("backend-shard", "Test this shard with coverage")["env"]

    assert shards == list(range(1, count + 1))
    assert env["LIBRARY_TEST_SHARD"] == f"${{{{ matrix.shard }}}}/{count}"
    assert job["name"] == f"backend tests (${{{{ matrix.shard }}}}/{count})"
    assert job["strategy"]["fail-fast"] is False


def test_the_shards_run_when_the_backend_suite_would() -> None:
    """Same trigger as `backend`, so a path skip skips both and a backend change runs both."""
    shard_if = _squash(str(_jobs()["backend-shard"]["if"]))
    backend_if = _squash(str(_jobs()["backend"]["if"]))

    assert shard_if in backend_if


def test_backend_gathers_the_shards_even_when_one_failed() -> None:
    """A red shard turns `backend` red, not skipped: a skipped `backend` reads as a path skip."""
    job = _jobs()["backend"]
    condition = _squash(str(job["if"]))
    first = job["steps"][0]

    assert "backend-shard" in job["needs"]
    assert condition.startswith("!cancelled()")
    assert first["if"] == "needs.backend-shard.result != 'success'"
    assert "exit 1" in first["run"]


def test_each_shard_uploads_its_coverage_data_file() -> None:
    """`.coverage.shard-N` starts with a dot, which upload-artifact drops by default."""
    upload = _step("backend-shard", "Upload this shard's results")["with"]
    env = _step("backend-shard", "Test this shard with coverage")["env"]

    assert upload["include-hidden-files"] is True
    assert env["COVERAGE_FILE"] in upload["path"]
    assert env["LIBRARY_TEST_SHARD_SUMMARY"] in upload["path"]


def test_backend_checks_the_split_before_trusting_the_coverage() -> None:
    names = [step.get("name") for step in _jobs()["backend"]["steps"]]

    assert names.index("Check the shards ran every test exactly once") < names.index(
        "Merge coverage and apply the gate"
    )
