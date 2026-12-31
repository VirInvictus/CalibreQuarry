"""Suite-hygiene pins from the 2026-09-20 test-gap audit (its item 8).

Two test files carried ``if __name__ == "__main__": unittest.main()``
guards mid-file: direct ``python tests/test_x.py`` runs silently skipped
every class defined below the guard, while discovery still saw them, so
the gap hid from run_tests.sh and CI both. The 3.41.0-era repair moved
the guards to file end; this pin keeps every guard below the last class
so the bug class cannot return by appending a suite after a guard.
"""

import ast
import re
import unittest
from pathlib import Path

_TESTS = Path(__file__).parent
_PACKAGE = _TESTS.parent / "src" / "cquarry_cli"
# The engine's opt-in write modules, plus the frontend's one writer that
# reaches files without them.
_WRITE_ROOTS = {
    "cquarry.write",
    "cquarry.writerelations",
    "cquarry.writenotes",
    "cquarry.versionrepo",
    "cquarry_cli.preserve",
}
_READ_HELPERS = (
    "bibtex",
    "coverfind",
    "dests",
    "epub_archive",
    "output",
    "picker",
    "restrict",
    "scoped",
    "streams",
    "targets",
    "textdiff",
)


def _imported(source: str, package: str) -> set[str]:
    """Every module a source file imports, at any depth, by its full name."""
    found = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if node.level:
                parents = package.split(".")[: 1 - node.level or None]
                base = ".".join([*parents, *filter(None, [base])])
            found.add(base)
            found.update(f"{base}.{alias.name}" for alias in node.names)
    return found


def _module_name(path: Path) -> str:
    parts = path.relative_to(_PACKAGE.parent).with_suffix("").parts
    return ".".join(parts[:-1] if parts[-1] == "__init__" else parts)


def _imports_of(path: Path) -> set[str]:
    package = ".".join(path.relative_to(_PACKAGE.parent).parts[:-1])
    return _imported(path.read_text(encoding="utf-8"), package)


def _write_tier() -> set[str]:
    """The write roots and every module that reaches one, however indirectly,
    so a new write module is covered the day it is added."""
    imports = {_module_name(p): _imports_of(p) for p in _PACKAGE.rglob("*.py")}
    tier = set(_WRITE_ROOTS)
    while grown := {name for name, seen in imports.items() if seen & tier} - tier:
        tier |= grown
    return tier


class TestUnittestMainGuardPosition(unittest.TestCase):
    def test_every_guard_sits_below_the_last_class(self):
        offenders = []
        for path in sorted(_TESTS.glob("test_*.py")):
            lines = path.read_text(encoding="utf-8").splitlines()
            last_class = max(
                (i for i, line in enumerate(lines) if re.match(r"^class ", line)),
                default=None,
            )
            guard = next(
                (
                    i
                    for i, line in enumerate(lines)
                    if re.match(r'^if __name__ == "__main__":', line)
                ),
                None,
            )
            if last_class is not None and guard is not None and guard < last_class:
                offenders.append(
                    f"{path.name}:{guard + 1} (last class at {last_class + 1})"
                )
        self.assertEqual(offenders, [])

    def test_every_suite_reachable_by_direct_invocation(self):
        # The sibling pin: a file that ends in something other than the
        # guard (or has classes after any trailing code) is exactly how
        # the mid-file guards happened. Every test file ends at the guard
        # block, so a class appended "after" it cannot be invisible.
        for path in sorted(_TESTS.glob("test_*.py")):
            with self.subTest(path.name):
                lines = [
                    line
                    for line in path.read_text(encoding="utf-8").splitlines()
                    if line.strip()
                ]
                self.assertTrue(
                    lines[-1].strip() == "unittest.main()",
                    f"{path.name} does not end with unittest.main()",
                )


class TestReadWriteSeparation(unittest.TestCase):
    """Read code never imports the write tier, lazily or not (#507)."""

    def test_read_modules_import_no_write_module(self):
        readers = [
            *sorted((_PACKAGE / "modes").glob("*.py")),
            *(_PACKAGE / f"{name}.py" for name in _READ_HELPERS),
        ]
        self.assertGreater(len(readers), 20)
        tier = _write_tier()
        for path in readers:
            with self.subTest(path.name):
                self.assertEqual(_imports_of(path) & tier, set())

    def test_the_write_tier_holds_every_known_write_module(self):
        # #537: a hand-kept list of six missed the rest of these.
        known = """backups coversource db_annotations_notes db_files db_fts
            db_lifecycle db_maintain guards headless integrate opf_apply preserve
            preview run run_add run_edit run_editplan run_versions schemawrite
            setreview setwrite stagedwrite vlwrite writeops""".split()
        self.assertLessEqual({f"cquarry_cli.{name}" for name in known}, _write_tier())

    def test_every_import_form_is_seen(self):
        for line in (
            "import cquarry_cli.writeops",
            "import cquarry_cli.writeops as w",
            "from cquarry_cli import writeops",
            "from cquarry_cli.writeops import run_write",
            "from ..writeops import run_write",
            "from .. import writeops",
            "def f():\n    from cquarry_cli import writeops",
        ):
            with self.subTest(line):
                self.assertIn(
                    "cquarry_cli.writeops", _imported(line, "cquarry_cli.modes")
                )
        self.assertIn(
            "cquarry_cli.writeops", _imported("from . import writeops", "cquarry_cli")
        )


if __name__ == "__main__":
    unittest.main()
