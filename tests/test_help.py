"""Tests for the two-level help surface: the pre-parse intercept, the
topics, and the per-verb run pages. The flag tables are generated from
build_parser()'s argument groups, so these pins guard the curated layer:
the verb claim map (every run flag claimed by some verb), the topic
registry, the mode table, and the group assignment the topics render."""

import io
import os
import re
import sys
import unittest
from pathlib import Path
from unittest import mock

from cquarry_cli import helpcli
from cquarry_cli.cli import build_parser, main
from cquarry_cli.helpcli import (
    RUN_VERBS,
    SHARED_RUN_FLAGS,
    TOPICS,
    derive_verb_flags,
    handle_help,
)


def setUpModule():
    env = mock.patch.dict(os.environ)
    env.start()
    unittest.addModuleCleanup(env.stop)
    for name in ("FORCE_COLOR", "NO_COLOR", "PYTHON_COLORS"):
        os.environ.pop(name, None)
    tty = mock.patch("sys.stdout.isatty", return_value=False)
    tty.start()
    unittest.addModuleCleanup(tty.stop)


class TestIntercept(unittest.TestCase):
    """handle_help answers topic requests pre-parse; bare help falls
    through to the parser's custom overview action."""

    def test_invalid_root_theme_refuses_topic_help(self):
        for flags in (["--theme", "bogus"], ["--theme=bogus"]):
            with (
                self.subTest(flags=flags),
                mock.patch("sys.stderr", new_callable=io.StringIO) as err,
            ):
                self.assertEqual(main([*flags, "--help", "read"]), 2)
                self.assertIn("available themes: default, hacker", err.getvalue())

    def test_plugin_argument_is_not_treated_as_a_root_theme(self):
        with mock.patch(
            "cquarry_cli.plugins.dispatch_plugin", return_value=0
        ) as dispatch:
            self.assertEqual(
                main(
                    ["plugin", "run", "example", "verb", "--theme", "bogus", "--help"]
                ),
                0,
            )
        self.assertEqual(
            dispatch.call_args.args[0].plugin_args,
            ["verb", "--theme", "bogus", "--help"],
        )

    def test_bare_help_falls_through_to_the_parser(self):
        self.assertIsNone(handle_help(["--help"]))
        self.assertIsNone(handle_help(["-h"]))
        self.assertIsNone(handle_help(["--stats"]))
        self.assertIsNone(handle_help(["--db", "/tmp/x"]))
        self.assertIsNone(handle_help([]))

    def test_every_topic_renders(self):
        for topic in TOPICS:
            code, text = handle_help(["--help", topic])
            self.assertEqual(code, 0, topic)
            self.assertTrue(text.strip(), topic)

    def test_read_help_explains_recent_order_and_empty_category_expressions(self):
        code, help_text = handle_help(["--help", "read"])
        self.assertEqual(code, 0)
        prose = " ".join(help_text.split())
        self.assertIn("by added timestamp", prose)
        self.assertIn("--sort-by=-id --limit 1 --format json --fields id", prose)
        self.assertIn("skip empty search_expression values", prose)

    def test_unknown_topic_is_a_usage_error_naming_the_topics(self):
        code, text = handle_help(["--help", "nope"])
        self.assertEqual(code, 2)
        self.assertIn(", ".join(TOPICS), text)

    def test_topic_beats_following_flags(self):
        # help exits first, exactly like argparse's own action
        code, text = handle_help(["--help", "write", "--db", "/tmp/x"])
        self.assertEqual(code, 0)
        self.assertIn("write verbs", text)

    def test_plugin_run_uses_its_own_help_and_passes_verb_help_through(self):
        with mock.patch("sys.stdout", new_callable=io.StringIO) as out:
            with self.assertRaises(SystemExit) as exit_context:
                main(["plugin", "run", "--help"])
        self.assertEqual(exit_context.exception.code, 0)
        self.assertIn("plugin run", out.getvalue())
        self.assertIn("plugin_name", out.getvalue())
        with mock.patch(
            "cquarry_cli.plugins.dispatch_plugin", return_value=0
        ) as dispatch:
            self.assertEqual(
                main(["plugin", "run", "sample_plugin", "--help", "read"]), 0
            )
        self.assertEqual(dispatch.call_args.args[0].plugin_args, ["--help", "read"])

    def test_global_option_value_named_run_does_not_capture_help(self):
        code, text = handle_help(["--db", "run", "--help", "write"])
        self.assertEqual(code, 0)
        self.assertIn("write verbs", text)
        code, text = handle_help(
            ["--theme", "hacker", "--db", "run", "run", "--help", "phase2"]
        )
        self.assertEqual(code, 0)
        self.assertIn("phase2", text)

    def test_run_overview_when_no_verb_is_named(self):
        code, text = handle_help(["run", "--help"])
        self.assertEqual(code, 0)
        self.assertIn("run VERB", text)
        code, text = handle_help(["run", "--db", "/x", "--help"])
        self.assertEqual(code, 0)
        self.assertIn("run VERB", text)

    def test_both_verb_page_forms_for_every_verb(self):
        for verb in RUN_VERBS:
            for argv in (
                ["run", "--help", verb],
                ["run", verb, "--help"],
                ["run", verb, "--manifest", "x", "--help"],
            ):
                code, text = handle_help(argv)
                self.assertEqual(code, 0, argv)
                self.assertIn(verb, text, argv)

    def test_unknown_verb_is_a_usage_error_naming_the_verbs(self):
        code, text = handle_help(["run", "--help", "wat"])
        self.assertEqual(code, 2)
        self.assertIn("phase1", text)


class TestFamilyValidation(unittest.TestCase):
    def test_conflicting_families_are_refused_before_dispatch(self):
        for argv in (
            ["--set-title", "1", "New", "--stats"],
            ["--stats", "plugin", "list"],
            ["--restrict", "tags:Fic", "plugin", "list"],
            ["--set-title", "1", "New", "run", "phase1", "fixtures"],
            ["--stats", "audit", "drm", "fixtures"],
        ):
            with (
                self.subTest(argv=argv),
                mock.patch(
                    "cquarry_cli.cli.find_db",
                    side_effect=AssertionError("opened library"),
                ),
                mock.patch("cquarry_cli.plugins.dispatch_plugin", return_value=0),
                mock.patch("cquarry_cli.run.dispatch_run", return_value=0),
                mock.patch("cquarry_cli.intake.common.invoke", return_value=0),
                mock.patch("sys.stderr", new_callable=io.StringIO) as err,
            ):
                self.assertEqual(main(argv), 2)
                self.assertIn("ERROR:", err.getvalue())

    def test_wrong_prefix_and_dangling_flags_fail_before_dispatch(self):
        for argv, flag in (
            (["--format", "csv", "run", "trash"], "--format"),
            (["--apply", "run", "phase1"], "--apply"),
            (["--stats", "--untagged"], "--untagged"),
            (["--stats", "--fail-on-findings"], "--fail-on-findings"),
            (["--stats", "--column-is-multiple"], "--column-is-multiple"),
        ):
            with (
                self.subTest(argv=argv),
                mock.patch(
                    "cquarry_cli.cli.find_db",
                    side_effect=AssertionError("opened library"),
                ),
                mock.patch(
                    "cquarry_cli.run.dispatch_run",
                    side_effect=AssertionError("dispatched run"),
                ),
                mock.patch("sys.stderr", new_callable=io.StringIO) as err,
            ):
                self.assertEqual(main(argv), 2)
                self.assertIn(flag, err.getvalue())

    def test_run_help_skips_option_operands(self):
        code, text = handle_help(["run", "--db", "trash", "--help"])
        self.assertEqual(code, 0)
        self.assertIn("run VERB", text)
        code, text = handle_help(["run", "--db", "clone", "trash", "--help"])
        self.assertEqual(code, 0)
        self.assertIn("run trash", text)

    def test_root_help_keeps_missing_option_operand_error(self):
        with mock.patch("sys.stderr", new_callable=io.StringIO) as err:
            with self.assertRaises(SystemExit) as raised:
                main(["--db", "--theme", "--help"])
        self.assertEqual(raised.exception.code, 2)
        self.assertIn("--db", err.getvalue())

    def test_run_search_operand_is_kept_with_its_verb(self):
        with mock.patch("cquarry_cli.run.dispatch_run", return_value=0) as dispatch:
            self.assertEqual(
                main(["run", "export", "--search", "title:Fixture", "--dest", "/tmp"]),
                0,
            )
        self.assertEqual(dispatch.call_args.args[0].search, "title:Fixture")

    def test_unsupported_wing_and_empty_queries_fail_before_reading(self):
        for argv, hint in (
            (["--stats", "--wing", "SciFi"], "--restrict vl:SciFi"),
            (["--wing", " "], "wing name"),
            (["--fts", "", "--format", "csv"], "search query"),
        ):
            with (
                self.subTest(argv=argv),
                mock.patch(
                    "cquarry_cli.cli.find_db",
                    side_effect=AssertionError("opened library"),
                ),
                mock.patch("sys.stderr", new_callable=io.StringIO) as err,
            ):
                self.assertEqual(main(argv), 2)
                self.assertIn(hint, err.getvalue())


class TestHelpPins(unittest.TestCase):
    """The anti-rot set: generated tables cover the parser, and the
    curated claim map covers every run flag."""

    def setUp(self):
        self.parser = build_parser()

    def _run_parser(self):
        for action in self.parser._actions:
            if action.dest == "subcommand":
                return action.choices["run"]
        raise AssertionError("no run subparser")

    def test_every_mode_appears_in_the_overview(self):
        text = helpcli.overview(self.parser)
        modes = next(
            g for g in self.parser._action_groups if g.title == helpcli.MODES_TITLE
        )
        for action in modes._group_actions:
            self.assertIn(action.option_strings[0], text)

    def test_every_top_level_flag_appears_in_help_all(self):
        text = handle_help(["--help", "all"])[1]
        for action in self.parser._actions:
            for opt in action.option_strings:
                if opt in ("-h", "--help"):
                    continue
                self.assertIn(opt, text, opt)

    def test_every_run_flag_is_claimed_by_a_verb_or_shared(self):
        claimed = set(SHARED_RUN_FLAGS)
        for flags in derive_verb_flags().values():
            claimed.update(flags)
        run_p = self._run_parser()
        sub = next(a for a in run_p._actions if a.dest == "phase")
        for verb, verb_p in sub.choices.items():
            for action in verb_p._actions:
                if action.dest == "help":
                    continue
                self.assertIn(action.dest, claimed, f"{verb}:{action.dest}")

    def test_every_run_choice_has_a_page_and_prose(self):
        run_p = self._run_parser()
        choices = next(a for a in run_p._actions if a.dest == "phase").choices
        self.assertEqual(set(choices), set(RUN_VERBS))
        for verb in choices:
            page = handle_help(["run", "--help", verb])[1]
            self.assertIn(verb, page)
            self.assertTrue(helpcli.VERB_PROSE[verb].strip(), verb)

    def test_topic_pages_render_their_groups(self):
        read_text = handle_help(["--help", "read"])[1]
        self.assertIn("--genre-depth", read_text)
        self.assertIn("--restrict", read_text)
        self.assertIn("--format", read_text)
        write_text = handle_help(["--help", "write"])[1]
        self.assertIn("--set-title", write_text)
        self.assertIn("--remove-tag", write_text)
        set_text = handle_help(["--help", "set"])[1]
        self.assertIn("--batch-add-tag", set_text)
        self.assertIn("--from-manifest", set_text)

    def test_parse_behavior_unchanged_by_the_help_layer(self):
        # the modes check in main() replaces argparse's exclusive group;
        # single modes still parse, and the grammar is untouched
        args = self.parser.parse_args(["--stats"])
        self.assertTrue(args.stats)
        args = self.parser.parse_args(["run", "phase1", "somedir"])
        self.assertEqual(args.phase, "phase1")


class TestColor(unittest.TestCase):
    """The CPython 3.14 argparse theme, lattice-music's contract: layout
    runs on plain text, paint happens on finished lines, piped output
    stays plain, and the painted render stripped of codes is byte-for-byte
    the plain one."""

    _CSI = re.compile(r"\x1b\[[0-9;]*m")

    def _plain(self, argv):
        with mock.patch.dict(os.environ, {"NO_COLOR": "1"}):
            os.environ.pop("FORCE_COLOR", None)
            return handle_help(argv)[1]

    def test_piped_output_stays_plain(self):
        with (
            mock.patch.dict(os.environ, {}, clear=False),
            mock.patch("sys.stdout.isatty", return_value=False),
        ):
            os.environ.pop("FORCE_COLOR", None)
            os.environ.pop("NO_COLOR", None)
            code, text = handle_help(["--help", "write"])
            self.assertEqual(code, 0)
            self.assertNotIn("\x1b", text)

    def test_force_color_paints_the_cpython_theme(self):
        from vir_tui import core as ui

        plain = self._plain(["--help", "read"])
        with mock.patch.dict(os.environ, {"FORCE_COLOR": "1"}):
            painted = helpcli.paint(plain)
        self.assertIn(f"{ui.BOLD}{ui.CYAN}--genre-depth{ui.RESET}", painted)
        self.assertIn(f"{ui.BOLD}{ui.YELLOW}RECENT{ui.RESET}", painted)
        # underscored metavars do not match the ALL-CAPS label shape
        self.assertNotIn(f"{ui.BOLD}{ui.YELLOW}BOOK_ID{ui.RESET}", painted)
        # force wins even though the test stream is not a tty
        self.assertNotEqual(painted, plain)

    def test_env_contract(self):
        text = "run VERB  --flag FILE"
        cases = [
            ({"FORCE_COLOR": "1"}, False, True),
            ({"NO_COLOR": "1"}, True, False),
            ({"NO_COLOR": "1", "FORCE_COLOR": "1"}, True, True),
            ({"PYTHON_COLORS": "0"}, True, False),
            ({"PYTHON_COLORS": "0", "FORCE_COLOR": "1"}, False, True),
            ({}, False, False),
            ({}, True, True),
        ]
        for env, tty, want in cases:
            with self.subTest(env=env, tty=tty):
                with (
                    mock.patch.dict(os.environ, {"FORCE_COLOR": "1"}),
                    mock.patch("sys.stdout.isatty", return_value=tty),
                ):
                    for name in ("FORCE_COLOR", "NO_COLOR", "PYTHON_COLORS"):
                        os.environ.pop(name, None)
                    os.environ.update(env)
                    painted = helpcli.paint(text)
                self.assertEqual("\x1b" in painted, want)

    def test_strip_invariant(self):
        pages = [
            ["--help", "read"],
            ["--help", "write"],
            ["--help", "set"],
            ["--help", "run"],
            ["--help", "examples"],
            ["--help", "all"],
            ["run", "--help", "phase2"],
            ["run", "--help", "device"],
        ]
        for argv in pages:
            with self.subTest(argv=argv):
                plain = self._plain(argv)
                with mock.patch.dict(os.environ, {"FORCE_COLOR": "1"}):
                    painted = helpcli.paint(plain)
                self.assertEqual(self._CSI.sub("", painted), plain)

    def test_overview_paints_modes_and_prog(self):
        from vir_tui import core as ui
        from cquarry_cli.cli import build_parser

        plain = helpcli.overview(build_parser())
        with mock.patch.dict(os.environ, {"FORCE_COLOR": "1"}):
            painted = helpcli.paint(plain)
        self.assertIn(f"{ui.BOLD}{ui.GREEN}cquarry{ui.RESET}", painted)
        self.assertIn(f"{ui.BOLD}{ui.CYAN}--catalog{ui.RESET}", painted)
        self.assertEqual(self._CSI.sub("", painted), plain)

    def test_main_print_path_colors_when_forced(self):
        import contextlib
        import io
        import os

        from vir_tui import core as ui
        from cquarry_cli.cli import main

        out = io.StringIO()
        with (
            mock.patch.dict(os.environ, {"FORCE_COLOR": "1"}),
            mock.patch.object(sys, "argv", ["cquarry", "--help", "write"]),
            contextlib.redirect_stdout(out),
        ):
            code = main(["--help", "write"])
        self.assertEqual(code, 0)
        self.assertIn(f"{ui.BOLD}{ui.CYAN}--set-title{ui.RESET}", out.getvalue())

    def test_main_print_path_plain_without_env(self):
        import contextlib
        import io
        import os

        from cquarry_cli.cli import main

        out = io.StringIO()
        env = {k: v for k, v in os.environ.items() if k != "FORCE_COLOR"}
        with (
            mock.patch.dict(os.environ, env, clear=True),
            contextlib.redirect_stdout(out),
        ):
            code = main(["--help", "write"])
        self.assertEqual(code, 0)
        self.assertNotIn("\x1b", out.getvalue())


class TestTruthedUpPages(unittest.TestCase):
    """The AI-grokability probe's findings, fixed: verb pages tell the
    truth about --apply and --backup-dir, and the json topic dumps the
    whole surface as one machine-readable artifact."""

    def test_pathway_pages_do_not_advertise_apply(self):
        for verb in ("phase1", "sign", "approve", "verify-seal", "phase2", "phase3"):
            page = handle_help(["run", "--help", verb])[1]
            self.assertNotIn("--apply (execute", page, verb)

    def test_apply_pages_do_and_claim_backup_dir_where_required(self):
        from cquarry_cli.helpcli import derive_verb_flags

        backup_verbs = {
            verb for verb, flags in derive_verb_flags().items() if "backup_dir" in flags
        }
        self.assertEqual(
            backup_verbs,
            {
                "phase2",
                "phase3",
                "add",
                "maintain",
                "convert",
                "polish",
                "cover",
                "cover-source",
                "merge",
                "flush",
                "backfill",
                "trash",
                "backup-metadata",
                "fts-index",
                "refresh-sizes",
                "recover",
                "annotations",
                "notes",
                "edit",
            },
        )
        for verb in ("flush", "convert", "backup-metadata"):
            page = handle_help(["run", "--help", verb])[1]
            self.assertIn("--apply (execute", page, verb)
            self.assertIn("--backup-dir", page, verb)

    def test_read_topic_names_the_two_mode_outcome(self):
        text = handle_help(["--help", "read"])[1]
        self.assertIn("two modes in one invocation", text)
        self.assertIn("exit 2", text)


class TestJsonTopic(unittest.TestCase):
    def test_valid_deterministic_and_versioned(self):
        import json as jsonlib

        first = handle_help(["--help", "json"])[1]
        second = handle_help(["--help", "json"])[1]
        self.assertEqual(first, second)
        data = jsonlib.loads(first)
        from cquarry_cli import VERSION

        self.assertEqual(data["version"], VERSION)
        self.assertEqual(data["tool"], "cquarry")
        self.assertEqual(len(data["run"]["verbs"]), 37)

    def test_json_covers_every_top_level_flag(self):
        import json as jsonlib

        data = jsonlib.loads(handle_help(["--help", "json"])[1])
        text = handle_help(["--help", "json"])[1]
        parser = build_parser()
        for action in parser._actions:
            for opt in action.option_strings:
                if opt in ("-h", "--help"):
                    continue
                self.assertIn(opt, text, opt)
        dests = {f["dest"] for group in data["groups"] for f in group["flags"]}
        for action in parser._actions:
            if action.dest in ("help", "subcommand"):
                continue
            self.assertIn(action.dest, dests, action.dest)

    def test_json_takes_apply_matches_the_apply_table(self):
        import json as jsonlib

        data = jsonlib.loads(handle_help(["--help", "json"])[1])
        verbs = data["run"]["verbs"]
        self.assertFalse(verbs["sign"]["takes_apply"])
        self.assertTrue(verbs["flush"]["takes_apply"])
        self.assertEqual(
            {v for v, info in verbs.items() if info["takes_apply"]},
            set(data["run"]["apply_verbs"]),
        )
        # the flush claim map carries the required backup flag now
        flush_dests = {f["dest"] for f in verbs["flush"]["flags"]}
        self.assertIn("backup_dir", flush_dests)

    def test_json_never_colored_even_forced(self):
        import os

        from cquarry_cli.helpcli import paint

        handle_help(["--help", "json"])
        with mock.patch.dict(os.environ, {"FORCE_COLOR": "1"}):
            self.assertNotIn("\x1b", handle_help(["--help", "json"])[1])
            self.assertIn("\x1b", paint("run VERB --flag FILE"))

    def test_topic_details_carry_every_topic(self):
        # Issue #58: the semantics the prose pages print ride the machine
        # surface now, additive-only (topics/groups keep their shapes).
        import json as jsonlib

        data = jsonlib.loads(handle_help(["--help", "json"])[1])
        self.assertEqual(sorted(data["topic_details"]), sorted(TOPICS))
        self.assertEqual(data["topics"], list(TOPICS))
        for group in data["groups"]:
            self.assertEqual(
                set(group), {"title", "description", "flags"}, group["title"]
            )

    def test_topic_details_exits_match_the_prose_pages(self):
        # The read and run exit strings are the SAME literals their pages
        # print (TOPIC_DETAILS is the single source both sides read), so
        # the two surfaces cannot drift apart.
        read_page = handle_help(["--help", "read"])[1]
        run_page = handle_help(["run", "--help"])[1]
        self.assertIn(
            helpcli.TOPIC_DETAILS["read"]["exits"],
            read_page,
        )
        self.assertIn(
            helpcli.TOPIC_DETAILS["run"]["exits"],
            run_page,
        )

    def test_plugin_joins_the_help_surfaces(self):
        # Issue #102 part 4: `plugin` was in TOPICS with a detail page but
        # omitted from the overview's deep-dive line, the parser epilog,
        # the complete flag reference, and the machine surface.
        overview = helpcli.overview(build_parser())
        self.assertIn("|".join(TOPICS), overview)
        all_page = helpcli.topic_all(build_parser())
        self.assertIn("plugin add:", all_page)
        self.assertIn("--no-install", all_page)
        self.assertIn("plugin run:", all_page)
        self.assertIn("--backup-dir", all_page)
        self.assertIn("plugin - the CQ plugin system", all_page)
        import json as jsonlib

        data = jsonlib.loads(handle_help(["--help", "json"])[1])
        self.assertEqual(
            data["plugin"]["verbs"],
            ["add", "install", "list", "remove", "run", "update", "verify"],
        )
        self.assertTrue(data["plugin"]["groups"])
        details = data["plugin"]["verb_details"]
        self.assertEqual(set(details), set(data["plugin"]["verbs"]))
        for verb, expected in (
            ("add", {"--plugin", "--no-install", "--force"}),
            ("verify", {"--spec", "--yes"}),
            ("run", {"--library", "--apply", "--backup-dir"}),
        ):
            flags = {
                flag for entry in details[verb]["flags"] for flag in entry["flags"]
            }
            self.assertTrue(expected <= flags, flags)

    def test_intake_machine_help_lists_commands_flags_and_exits(self):
        import json

        data = json.loads(handle_help(["--help", "json"])[1])
        self.assertEqual(
            set(data["intake"]),
            {
                "audit drm",
                "check pdf",
                "check pdf-pair",
                "screen",
                "stage plan",
                "stage apply",
                "stage check",
                "stage archive",
                "reconcile",
                "validate",
                "stamp evidence",
                "stamp epub",
                "stamp pdf",
                "stamp drive",
                "stamp intake",
            },
        )
        reconcile = data["intake"]["reconcile"]
        self.assertIn("1 drift or apply failure", reconcile["exits"])
        self.assertIn("--backup-dir", [flag["flags"][0] for flag in reconcile["flags"]])


class TestOverviewSurface(unittest.TestCase):
    """Issue #57's pins: the compact top level wraps instead of
    truncating, carries ONE also: block, and states the exit contract
    like every deep dive does."""

    def setUp(self):
        self.parser = build_parser()
        self.text = helpcli.overview(self.parser)

    def test_no_mode_help_is_truncated(self):
        # For every mode flag whose collapsed help would have crossed the
        # old detail column, its LAST word must still appear on the
        # surface (the ellipsis always cut before it).
        modes = next(
            g for g in self.parser._action_groups if g.title == helpcli.MODES_TITLE
        )
        for action in modes._group_actions:
            collapsed = " ".join((action.help or "").split())
            if len(collapsed) > 60:
                self.assertIn(collapsed.split()[-1], self.text, action.dest)

    def test_db_without_a_mode_renders_overview_before_opening_database(self):
        with (
            mock.patch("sys.stdout", io.StringIO()) as out,
            mock.patch("cquarry_cli.cli.find_db") as find_db,
        ):
            self.assertEqual(main(["--db", "missing.db"]), 2)
        find_db.assert_not_called()
        self.assertEqual(out.getvalue().strip(), self.text.strip())

    def test_single_also_block(self):
        self.assertEqual(self.text.count("also:"), 1)

    def test_exit_legend_on_the_surface(self):
        self.assertIn("exit codes:", self.text)
        self.assertIn("2 usage", self.text)


class TestDocsPins(unittest.TestCase):
    """Keep the complete mode inventory in the CLI reference and spec."""

    def _mode_flags(self):
        parser = build_parser()
        modes = next(g for g in parser._action_groups if g.title == helpcli.MODES_TITLE)
        return [a.option_strings[0] for a in modes._group_actions]

    def test_cli_reference_overview_matches_live_help(self):
        root = Path(__file__).resolve().parent.parent
        reference = (root / "docs/cli-reference.md").read_text(encoding="utf-8")
        overview = reference.split("\n```\n")[1].rstrip("\n")
        self.assertEqual(overview, helpcli.overview(build_parser()).rstrip("\n"))
        for flag in self._mode_flags():
            self.assertIn(flag, overview, flag)

    def test_readme_links_to_cli_reference(self):
        root = Path(__file__).resolve().parent.parent
        readme = (root / "README.md").read_text(encoding="utf-8")
        self.assertIn("docs/cli-reference.md", readme)

    def test_spec_modes_table_lists_every_mode(self):
        spec = (Path(__file__).resolve().parent.parent / "spec.md").read_text()
        for flag in self._mode_flags():
            self.assertIn(flag, spec, flag)


if __name__ == "__main__":
    unittest.main()
