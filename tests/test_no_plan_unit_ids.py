"""Plan-unit ids (``W5``, ``W35``, ``W12a``) stay out of the product's code.

An id names a unit of an improvement plan that lives outside the repository,
so a comment that says "(W6)" tells a reader nothing they can look up, and
after the next run reuses the number it points at the wrong work. Write what
the unit did instead (#271).

The scan covers ``src/library`` and ``frontend/src``, test files included.
The allowlist is empty on purpose: add to it only with a reason a reviewer
accepts.
"""

from __future__ import annotations

import re
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
ROOTS = (REPO / "src" / "library", REPO / "frontend" / "src")
PLAN_UNIT_ID = re.compile(r"\bW\d{1,2}[ab]?\b")
#: ``path:line`` entries allowed to keep an id. Empty: none is.
ALLOWED: frozenset[str] = frozenset()


def find_plan_unit_ids(roots: tuple[Path, ...], base: Path) -> list[str]:
    """Every ``path:line: text`` under ``roots`` that carries a plan-unit id."""
    found: list[str] = []
    for root in roots:
        for path in sorted(root.rglob("*")):
            if not path.is_file() or "node_modules" in path.parts:
                continue
            try:
                text = path.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue  # binary: an image or a font
            for number, line in enumerate(text.splitlines(), start=1):
                if PLAN_UNIT_ID.search(line):
                    where = f"{path.relative_to(base)}:{number}"
                    if where not in ALLOWED:
                        found.append(f"{where}: {line.strip()}")
    return found


def test_the_product_code_names_no_plan_unit() -> None:
    found = find_plan_unit_ids(ROOTS, REPO)
    assert not found, "say what the unit did instead of its plan id:\n" + "\n".join(found)


def test_the_scan_finds_an_id_in_code_comments_and_tests(tmp_path: Path) -> None:
    """The scan is not vacuous: it sees each shape an id has taken."""
    (tmp_path / "a.py").write_text("# The extraction task (W6).\n")
    (tmp_path / "b.vue").write_text("<!-- Admin link (W35) -->\n")
    (tmp_path / "c.spec.ts").write_text("it('renders it (added in W12a)', () => {})\n")
    (tmp_path / "d.ts").write_text("// W3C, NW1 and SW19 are not plan units\n")
    (tmp_path / "e.png").write_bytes(b"\x89PNG\r\n\x1a\n\xff\xfe W6")

    found = find_plan_unit_ids((tmp_path,), tmp_path)

    assert [line.split(":", 1)[0] for line in found] == ["a.py", "b.vue", "c.spec.ts"]
