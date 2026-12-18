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
                "exportlt",
                "catalog",
                "all_wings",
                "all_saved_searches",
                "stats",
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
                "tags",
                "book",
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
                "--counts",
                "--pick-field",
                "--as-opf",
                "--column-is-multiple",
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


if __name__ == "__main__":
    unittest.main()
