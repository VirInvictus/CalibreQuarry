"""Regression pins for the #153 parser/dispatch refactor:

1. Parser construction lives in ``cli_parser.py``; ``cli`` re-exports
   ``build_parser`` (one object, both import paths).
2. The declarative ``_READ_MODE_SPECS`` table covers every read-mode
   dest the parser's modes group registers (plus ``--wing``, which the
   scoping group owns), in the detection/dispatch order the pre-#153
   chain used.
3. Active-mode detection parity: value modes answer on falsy-but-set
   operands (the #139 bug class), flag modes on truthiness, book on its
   composite, with the table order as precedence.
4. Modifier-owner rules keep their pre-#153 evaluation order and
   validity shapes (``--untagged`` reads ``--book``'s operand, not the
   active mode).
5. Every table handler is defined in cli's module namespace, so the
   ``mock.patch("cquarry_cli.cli.<name>")`` seams keep intercepting.
"""

from __future__ import annotations

import argparse
import unittest

from cquarry_cli import cli, cli_parser
from cquarry_cli.helpcli import MODES_TITLE


def _parser_modes_dests() -> set[str]:
    parser = cli_parser.build_parser()
    group = next(g for g in parser._action_groups if g.title == MODES_TITLE)
    return {a.dest for a in group._group_actions}


def _ns(**kw) -> argparse.Namespace:
    """A minimal namespace mirroring the parser's own defaults: False
    for the store_true dests, None for the value dests, overridden by
    the caller."""
    base = dict.fromkeys(
        (
            "format_stats",
            "export_annotations",
            "exportlt",
            "catalog",
            "all_wings",
            "all_saved_searches",
            "stats",
            "health",
            "pick",
            "audit",
            "series",
            "export",
            "categories",
            "fts_status",
            "identifierless",
            "trash",
            "wings",
            "tags",
            "untagged",
        ),
        False,
    )
    base.update(
        dict.fromkeys(
            (
                "recent",
                "search",
                "facets",
                "fts",
                "analytics",
                "entities",
                "wing",
                "book",
            ),
            None,
        )
    )
    base.update(kw)
    return argparse.Namespace(**base)


class TestParserModuleSplit(unittest.TestCase):
    def test_build_parser_is_one_object_on_both_import_paths(self):
        self.assertIs(cli.build_parser, cli_parser.build_parser)

    def test_the_parser_builders_live_in_cli_parser(self):
        for name in (
            "build_parser",
            "_build_run_subparser",
            "_build_plugin_subparser",
            "_attach_subcommands",
            "_OverviewHelp",
            "_book_ids",
        ):
            self.assertTrue(callable(getattr(cli_parser, name)), name)

    def test_cli_still_exports_the_dispatch_surface(self):
        for name in ("main", "_main", "_active_read_mode", "_validate_mode_io"):
            self.assertTrue(callable(getattr(cli, name)), name)


class TestReadModeTableCoversTheParser(unittest.TestCase):
    def test_every_mode_group_dest_has_a_table_row(self):
        table_dests = {spec.dest for spec in cli._READ_MODE_SPECS}
        group_dests = _parser_modes_dests()
        self.assertEqual(group_dests - table_dests, set())

    def test_the_table_adds_only_wing_outside_the_group(self):
        # --wing is a scoping-group flag (it composes with --catalog),
        # but standalone it IS a read mode, so the table owns a row the
        # modes group does not.
        table_dests = {spec.dest for spec in cli._READ_MODE_SPECS}
        self.assertEqual(table_dests - _parser_modes_dests(), {"wing"})

    def test_detection_and_dispatch_precedence_is_the_table_order(self):
        keys = [spec.key for spec in cli._READ_MODE_SPECS]
        self.assertEqual(
            keys,
            [
                "format_stats",
                "export_annotations",
                "search_annotations",
                "exportlt",
                "catalog",
                "all_wings",
                "all_saved_searches",
                "stats",
                "epub-quality",
                "relations",
                "analytics",
                "health",
                "pick",
                "audit",
                "recent",
                "series",
                "export",
                "search",
                "facets",
                "categories",
                "fts",
                "fts_status",
                "identifierless",
                "trash",
                "wings",
                "vl_info",
                "vl_report",
                "vl_compare",
                "vl_export",
                "tags",
                "notes",
                "notes_show",
                "notes_search",
                "book",
                "show_card",
                "entities",
                "reading_progress",
                "columns",
                "info",
                "wing",
            ],
        )

    def test_pick_is_the_only_pre_db_row(self):
        for spec in cli._READ_MODE_SPECS:
            if spec.key == "pick":
                self.assertIsNone(spec.handler)
            else:
                self.assertTrue(callable(spec.handler), spec.key)


class TestActiveModePredicateParity(unittest.TestCase):
    """The #139 class: a value mode's empty string is still a selection."""

    def test_value_modes_answer_on_falsy_but_set_operands(self):
        for key, dest in (
            ("recent", "recent"),
            ("search", "search"),
            ("facets", "facets"),
            ("fts", "fts"),
            ("analytics", "analytics"),
            ("entities", "entities"),
            ("wing", "wing"),
        ):
            with self.subTest(key=key):
                self.assertEqual(cli._active_read_mode(_ns(**{dest: ""})), key)
                self.assertIsNone(cli._active_read_mode(_ns(**{dest: None})))

    def test_flag_modes_are_pure_truthiness(self):
        # False (the store_true default) never activates; any truthy
        # value does.
        self.assertIsNone(cli._active_read_mode(_ns(stats=False)))
        self.assertEqual(cli._active_read_mode(_ns(stats=True)), "stats")

    def test_book_is_the_composite_predicate(self):
        # Bare --book parses to an empty list: not None, so book mode --
        # the dispatch then refuses it at the id check.
        self.assertEqual(cli._active_read_mode(_ns(book=[])), "book")
        self.assertEqual(cli._active_read_mode(_ns(book=None, untagged=True)), "book")
        self.assertIsNone(cli._active_read_mode(_ns(book=None, untagged=False)))

    def test_table_order_is_the_precedence(self):
        self.assertEqual(
            cli._active_read_mode(_ns(format_stats=True, stats=True)),
            "format_stats",
        )


class TestModifierRulesParity(unittest.TestCase):
    def test_evaluation_order_matches_the_pre_153_chain(self):
        # First-error parity: the rules run in this order, so a
        # multi-violation invocation reports the same refusal as before
        # the refactor.
        flags = [rule[0] for rule in cli._MODIFIER_RULES]
        self.assertEqual(
            flags,
            [
                "--untagged",
                "--duplicate-key",
                "--fail-on-findings",
                "--suggest",
                "--ignore-names",
                "--check",
                "--counts",
                "--epub-quality-refresh",
                "--epub-quality-details",
                "--epub-quality-plan",
                "--epub-quality-plan-doc",
                "--epub-quality-reviewer",
                "--epub-quality-status",
                "--relations-book",
                "--epub-quality-csv",
                "--epub-quality-limit",
                "--epub-quality-offset",
                "--pick-field",
                "--template",
                "--all-fields",
                "--select",
                "--as-opf",
                "--card-fields",
                "--card-full",
                "--column-is-multiple",
                "--user-type",
                "--collection",
                "--list-users",
                "--list-types",
                "--list-styles",
                "--no-stemming",
                "--as-html",
                "--field",
                # the #329 extension, in table order
                "--sort-by",
                "--desc",
                "--limit",
                "--offset",
                "--ids-only",
                "--summarize",
                "--count",
                "--fields",
                "--facet-fields",
                "--category-sort",
                "--pace-granularity",
                "--genre-depth",
                "--id",
                "--user",
                "--kind",
                "--style",
                "--sort-by-cfi",
                "--meta-name",
                "--meta-editable",
                "--meta-display",
                "--user-category-member",
                "--snippets",
                "--fmt",
                "--fts-evidence",
                "--fts-max-books",
                "--vl-sort",
                "--vl-visible",
                "--vl-expressions",
                "--vl-exclude",
                "--vl-group",
                "--vl-max-pairs",
                "--vl-summary",
                "--outdir",
                "--vl-mode",
                "--vl-conflict",
                "--vl-expect",
            ],
        )

    def test_every_rule_dest_exists_in_the_parser(self):
        parser_dests = {a.dest for a in cli_parser.build_parser()._actions}
        for flag, dest, _, _ in cli._MODIFIER_RULES:
            self.assertIn(dest, parser_dests, flag)

    def test_untagged_reads_the_book_operand_not_the_mode(self):
        # --untagged alone activates book mode and stays legal: its
        # validity is --book's operand, not the active mode.
        _, dest, owner, valid = cli._MODIFIER_RULES[0]
        self.assertEqual((dest, owner), ("untagged", "--book"))
        self.assertFalse(valid(_ns(book=None, untagged=True), "book"))
        self.assertTrue(valid(_ns(book=[1], untagged=True), "book"))

    def test_audit_and_opf_rules_read_the_active_mode(self):
        rules = {rule[0]: rule for rule in cli._MODIFIER_RULES}
        self.assertFalse(rules["--duplicate-key"][3](_ns(), None))
        self.assertTrue(rules["--duplicate-key"][3](_ns(), "audit"))
        self.assertFalse(rules["--as-opf"][3](_ns(), "stats"))
        self.assertTrue(rules["--as-opf"][3](_ns(book=[1]), "book"))


class TestHandlerNamespaceSeams(unittest.TestCase):
    def test_every_handler_is_defined_in_clis_namespace(self):
        # mock.patch("cquarry_cli.cli.<name>") intercepts only if the
        # caller resolves the name through cli's module dict at call
        # time; module-level defs in cli.py guarantee that. This pin is
        # the mechanical statement of that seam rule.
        cli_globals = vars(cli)
        for spec in cli._READ_MODE_SPECS:
            if spec.handler is None:
                continue
            self.assertIs(spec.handler.__globals__, cli_globals, spec.key)

    def test_exportlt_handler_calls_the_patched_export_function(self):
        # test_read_modes.py patches cquarry_cli.cli.run_librarything_export;
        # the handler must reference that same binding.
        self.assertIn("run_librarything_export", cli._mode_exportlt.__code__.co_names)


class TestRunFacadeResolvesHistory(unittest.TestCase):
    """The run.py half of #153: the bodies moved to ``run_phases``, the
    ``cquarry_cli.run`` surface did not."""

    def test_every_historical_run_name_resolves(self):
        from cquarry_cli import run

        names = [
            "_apply_opf",
            "_BANNED_ANSWER_FIELDS",
            "_bindery_phase1",
            "_BINDERY_MIN_VERSION",
            "_date_only",
            "_drive_stamp",
            "_duplicate_detail",
            "_drm_verdicts",
            "_EBOOK_EXTS",
            "_FILENAME_STAMP",
            "_fetch_metadata",
            "_inventory",
            "_LOSSY_REPAIR_MARKERS",
            "_now_stamp",
            "_pdf_battery",
            "_precedent_tags",
            "_PROVENANCE_BARE_DEFAULT",
            "_provenance_from_filename",
            "_repair_is_lossy",
            "_RESERVED_DIRS",
            "_run",
            "_screen_duplicates",
            "_SCREEN_EXTS",
            "_stamps_from_embedded",
            "_stamps_from_filename",
            "_walk",
            "approve_manifest",
            "capture",
            "declared_epub_cover",
            "dispatch_run",
            "guards",
            "INTEGRATE_PHASES",
            "manifest",
            "opf_apply",
            "run_phase1",
            "run_phase2",
            "run_phase3",
            "shutil",
            "sign_manifest",
            "subprocess",
            "writeops",
        ]
        for name in names:
            self.assertTrue(hasattr(run, name), name)

    def test_facade_constants_keep_their_identities(self):
        import cquarry_cli.intake.extract_stamp_evidence as ese
        from cquarry_cli import run, writeops

        self.assertEqual(ese.EVIDENCE_EXTENSIONS, run._EBOOK_EXTS)
        self.assertIs(run._BANNED_ANSWER_FIELDS, writeops.FORBIDDEN_COLUMNS)

    def test_patched_names_are_never_called_directly_in_phase_modules(self):
        # The seam rule (run.py's docstring): every name the tests patch
        # on cquarry_cli.run must be referenced as run.<name> from the
        # moved bodies, so call-time lookup hits the patched binding. A
        # bare call would resolve module-locally and the patch would
        # silently stop intercepting -- real subprocesses inside tests.
        import ast
        from pathlib import Path

        from cquarry_cli.run import _ORIGIN_SEAMS

        patched = set(_ORIGIN_SEAMS) | {
            "_run",
            "_walk",
            "_screen_duplicates",
            "_drm_verdicts",
            "_pdf_battery",
            "_bindery_phase1",
            "_stamps_from_embedded",
            "_now_stamp",
            "_drive_stamp",
            "_fetch_metadata",
            "_apply_opf",
        }
        pkg = Path(__file__).resolve().parent.parent / "src" / "cquarry_cli"
        for mod in ("phase1", "phase2", "phase3", "sealing"):
            tree = ast.parse(
                (pkg / "run_phases" / f"{mod}.py").read_text(encoding="utf-8")
            )
            for node in ast.walk(tree):
                if (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Name)
                    and node.func.id in patched
                ):
                    self.fail(
                        f"{mod}: bare call to {node.func.id}() bypasses the "
                        "run seam; reference it as run."
                        + node.func.id
                        + " so mock.patch('cquarry_cli.run."
                        + node.func.id
                        + "') keeps intercepting"
                    )

    def test_patch_on_the_run_module_intercepts_the_moved_caller(self):
        # The load-bearing behavioral pin: patch on the facade, drive a
        # phase body, and the mock -- not the real helper -- runs.
        import tempfile
        from pathlib import Path
        from unittest import mock

        from cquarry_cli import run

        with tempfile.TemporaryDirectory() as tmp:
            downloads = Path(tmp) / "dl"
            downloads.mkdir()
            (downloads / "a.epub").write_bytes(b"%PDF-1.4 not really")
            with (
                mock.patch(
                    "cquarry_cli.run._screen_duplicates", return_value=set()
                ) as screen,
                mock.patch("cquarry_cli.run._drm_verdicts", return_value={}),
                mock.patch("cquarry_cli.run._pdf_battery", return_value={}),
                mock.patch("cquarry_cli.run._bindery_phase1", return_value={}),
                mock.patch("cquarry_cli.run._stamps_from_filename", return_value={}),
                mock.patch("cquarry_cli.run._stamps_from_embedded", return_value=None),
                mock.patch("cquarry_cli.run._drive_stamp", return_value=[]),
                mock.patch("cquarry_cli.run._now_stamp", return_value="2026-12-18"),
                mock.patch("cquarry_cli.run.capture"),
                mock.patch("cquarry_cli.run.shutil.which", return_value=None),
            ):
                rc = run.run_phase1(
                    str(downloads), str(Path(tmp) / "lib.db"), quiet=True
                )
            self.assertEqual(rc, 0)
            screen.assert_called_once()


if __name__ == "__main__":
    unittest.main()
