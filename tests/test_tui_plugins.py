"""The menu's plugins and the verbs a manifest declares (#382)."""

import copy
import json
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest import mock

from _menu import Script, pick
from cquarry.db import CalibreDB
from test_plugins import PluginHomeCase, _write_plugin

from cquarry_cli import tui_plugins
from cquarry_cli.cli import main
from cquarry_cli.contract import check, schema_problems
from cquarry_cli.plugins.harness import payload_hash, verify
from cquarry_cli.plugins.manifest import ManifestError, load_manifest
from cquarry_cli.plugins.schema import parse_verbs
from cquarry_cli.plugins.scratch import build_scratch
from cquarry_cli.plugins.store import Approvals

VERBS = """
[verbs.retitle]
summary = "Add a word to titles"
effects = ["library_read", "library_write"]
scope = "required"

[verbs.retitle.input]
required = ["word"]

[verbs.retitle.input.properties.ids]
type = "array"
items = { type = "integer" }
separator = ","
selects = "ids"

[verbs.retitle.input.properties.search]
type = "string"
selects = "search"

[verbs.retitle.input.properties.word]
type = "string"
description = "The word to add"

[verbs.retitle.input.properties.times]
type = "integer"
minimum = 1
maximum = 3
default = 1

[verbs.retitle.input.properties.place]
type = "string"
enum = ["before", "after"]

[verbs.retitle.input.properties.loud]
type = "boolean"
"""

CODE = """
import argparse
from pathlib import Path

LOADED = Path(__file__).parent.parent / "loaded.txt"


def register(context):
    with LOADED.open("a") as stream:
        stream.write("loaded\\n")
    return {"retitle": retitle}


def retitle(ctx, argv):
    parser = argparse.ArgumentParser(prog="retitle")
    parser.add_argument("--ids")
    parser.add_argument("--search")
    parser.add_argument("--word", required=True)
    parser.add_argument("--times", type=int, default=1)
    parser.add_argument("--place", default="after")
    parser.add_argument("--loud", action="store_true")
    args = parser.parse_args(argv)
    if args.ids:
        ids = [int(part) for part in args.ids.split(",")]
    else:
        ids = sorted(ctx.db.search(args.search or ""))
    print(f"retitle {ids} {args.word!r} x{args.times} {args.place} {args.loud}")
    if ctx.dry_run:
        return 0
    actions = [
        ctx.plan.plan_set_title(n, f"{ctx.db.get_book(n)['title']} {args.word}")
        for n in ids
    ]
    return ctx.write.apply(
        ctx.db_path, actions, backup_dir=ctx.backup_dir, quiet=True
    )
"""


class MenuCase(PluginHomeCase):
    def setUp(self):
        super().setUp()
        self.db_path = str(build_scratch(self.home / "library"))
        self.backups = self.home / "backups"
        closed = mock.patch("cquarry_cli.guards.calibre_running", return_value=False)
        closed.start()
        self.addCleanup(closed.stop)

    def install(self, *, verbs=VERBS, approve=True, **kwargs):
        kwargs.setdefault("capabilities", ("read", "write"))
        self.plugin = _write_plugin(self.home / "sources", "fixture", **kwargs)
        manifest = self.plugin / "cquarry-plugin.toml"
        manifest.write_text(manifest.read_text() + verbs)
        (self.plugin / "example_plugin.py").write_text(CODE)
        Script().run(main, ["plugin", "add", str(self.plugin), "--yes"])
        if not approve:
            self.touch()
        self.loads = 0
        self.loaded()

    def touch(self):
        """Change the installed files, so that the approval no longer fits."""
        code = next(self.installed().glob("example_plugin.py"))
        code.write_text(code.read_text() + "\n# changed\n")

    def installed(self):
        from cquarry_cli.plugins.verbs import installed_plugins

        return installed_plugins()[0].manifest.dir

    def loaded(self):
        """How often plugin code was loaded since the last look."""
        path = self.installed().parent / "loaded.txt"
        count = len(path.read_text().splitlines()) if path.exists() else 0
        since, self.loads = count - self.loads, count
        return since

    def menu(self, *answers):
        with CalibreDB(self.db_path) as db:
            return Script(*answers).run(tui_plugins.browse, db, self.db_path)

    def titles(self):
        with CalibreDB(self.db_path) as db:
            return [db.get_book(n)["title"] for n in sorted(db.search(""))]


class TestPluginMenu(MenuCase):
    def test_nothing_installed(self):
        self.assertIn("No plugins are installed", self.menu())

    def test_a_read_only_plugin_without_declarations(self):
        plugin = _write_plugin(self.home / "sources", "fixture")
        Script().run(main, ["plugin", "add", str(plugin)])
        text = self.menu(
            pick("fixture"), pick("hello"), "'open", "", pick("Save this output"),
            str(self.home / "out.txt"), "q", "q", "q",
        )  # fmt: skip
        self.assertIn("No closing quotation", text)
        self.assertNotIn("Apply this change", text)
        self.assertIn("hello from example_echo", (self.home / "out.txt").read_text())

    def test_preview_then_apply_on_chosen_books(self):
        self.install()
        before = self.titles()
        text = self.menu(
            pick("fixture"), pick("retitle"),
            pick("Run a preview"),
            pick("Books"), pick("Choose books"), "1, 99",
            pick("Books"), pick("Choose books"), "1",
            pick("word"), "New --apply",
            pick("times"), "7", "two", "2",
            pick("place"), pick("before"),
            pick("loud"),
            pick("Run a preview"),
            pick("Apply this change"), str(self.backups), "no",
            pick("Apply this change"), str(self.backups), "yes",
            "q", "q", "q",
        )  # fmt: skip
        self.assertIn("word is required", text)
        self.assertIn("choose the books first", text)
        self.assertIn("No book with ID 99", text)
        self.assertIn("times must be at most 3", text)
        self.assertIn("times must be of type integer", text)
        self.assertEqual(text.count("retitle [1] 'New --apply' x2 before True"), 2)
        self.assertIn("Nothing was changed", text)
        self.assertEqual(self.titles(), [f"{before[0]} New --apply", *before[1:]])
        self.assertEqual(len(list(self.backups.glob("metadata-*.db"))), 1)

    def test_a_preview_alone_writes_nothing(self):
        self.install()
        before = self.titles()
        self.menu(
            pick("fixture"), pick("retitle"), pick("Books"), pick("A search"),
            "id:1", pick("word"), "New", pick("Run a preview"), "q", "q", "q", "q",
        )  # fmt: skip
        self.assertEqual(self.titles(), before)
        self.assertFalse(self.backups.exists())

    def test_a_virtual_library_as_the_scope(self):
        self.install()
        from cquarry.write import WritableCalibreDB

        with WritableCalibreDB(self.db_path) as db:
            db.virtual_library_add('My "best"', "id:1")
        text = self.menu(
            pick("fixture"), pick("retitle"), pick("Books"),
            pick("A virtual library"), pick("My"), pick("word"), "New",
            pick("Run a preview"), "q", "q", "q", "q",
        )  # fmt: skip
        self.assertIn("retitle [1] 'New'", text)

    def test_code_that_is_not_approved_is_not_loaded(self):
        self.install(approve=False)
        text = self.menu(pick("fixture"), pick("Details"), "q", "q")
        self.assertIn("needs approval", text)
        self.assertNotIn("retitle", text)
        self.assertEqual(self.loaded(), 0)
        for answers in (("",), ("yes", ""), ("yes", "no")):
            self.menu(pick("fixture"), pick("Check and approve"), *answers, "q", "q")
            self.assertFalse(self.approved(), answers)
        text = self.menu(
            pick("fixture"), pick("Check and approve"), "yes", "yes", "q", "q"
        )
        self.assertTrue(self.approved())
        self.assertIn(") retitle", text)

    def approved(self):
        from cquarry_cli.plugins.verbs import installed_plugins

        return not installed_plugins()[0].re_gated

    def test_files_that_change_during_the_check(self):
        self.install(approve=False)
        real, case = tui_plugins.verify, self

        def verify(path):
            result = real(path)
            case.touch()
            return result

        with mock.patch.object(tui_plugins, "verify", verify):
            text = self.menu(
                pick("fixture"), pick("Check and approve"), "yes", "yes", "q", "q"
            )
        self.assertIn("changed during the check", text)
        self.assertFalse(self.approved())

    def test_files_that_change_after_the_preview(self):
        self.install()
        before = self.titles()
        real = tui_plugins.ask_backup_dir

        def ask():
            self.touch()
            return real()

        with mock.patch.object(tui_plugins, "ask_backup_dir", ask):
            text = self.menu(
                pick("fixture"), pick("retitle"), pick("Books"), pick("A search"),
                "id:1", pick("word"), "New", pick("Run a preview"),
                pick("Apply this change"), str(self.backups), "yes",
                "q", "q", "q", "q",
            )  # fmt: skip
        self.assertIn("changed since the preview", text)
        self.assertEqual(self.titles(), before)

    def test_a_plugin_that_needs_a_newer_host(self):
        self.install(verbs="")
        manifest = self.installed() / "cquarry-plugin.toml"
        manifest.write_text(manifest.read_text().replace(">=3.90.0", ">=99.0.0"))
        self.loaded()
        text = self.menu(pick("fixture"), pick("Details"), "q", "q")
        self.assertIn("blocked", text)
        self.assertIn("99.0.0", text)
        self.assertEqual(self.loaded(), 0)

    def test_the_network_is_asked_for_first(self):
        plugin = _write_plugin(
            self.home / "sources", "fixture", capabilities=("read", "network")
        )
        Script().run(main, ["plugin", "add", str(plugin), "--yes"])
        text = self.menu(pick("fixture"), pick("hello"), "no", "q", "q")
        self.assertIn("may use the network", text)
        self.assertNotIn("hello from", text)

    def test_the_command_line_still_agrees(self):
        self.install()
        out = Script().run(main, ["plugin", "list", "--format", "json"])
        row = json.loads(out)["plugins"]["fixture"]
        self.assertFalse(row["re_gated"])
        self.assertIsNone(row["floor_error"])
        self.touch()
        self.assertIn("RE-GATED", Script().run(main, ["plugin", "list"]))
        self.assertEqual(len(Approvals.load().entries["fixture"]), 1)


OUTPUT = """
[verbs.retitle.output]
type = "object"
required = ["books"]

[verbs.retitle.output.properties.books]
type = "integer"
"""


class TestDescriptors(MenuCase):
    """Typed plugin operations for scripts and agents (#404)."""

    def listed(self):
        text = Script().run(main, ["plugin", "list", "--format", "json"])
        return json.loads(text)["plugins"]["fixture"]

    def edit(self, old, new):
        manifest = self.installed() / "cquarry-plugin.toml"
        text = manifest.read_text()
        self.assertIn(old, text)
        manifest.write_text(text.replace(old, new))

    def test_a_described_plugin_is_listed_without_loading_it(self):
        verbs = (
            VERBS.replace("[verbs.retitle]", "[verbs.retitle]\nversion = 3") + OUTPUT
        )
        self.install(verbs=verbs)
        row = self.listed()
        self.assertEqual(self.loaded(), 0)
        self.assertIsNone(row["operations_unavailable"])
        [operation] = row["operations"]
        self.assertEqual(
            (operation["id"], operation["version"], operation["surface"]),
            ("plugin.fixture.retitle", 3, "plugin"),
        )
        self.assertEqual(operation["effects"], ["library_read", "library_write"])
        self.assertEqual(operation["output"]["required"], ["books"])
        self.assertEqual(operation["payload_sha256"], row["live_payload_sha256"])
        self.assertEqual(schema_problems(operation["input"]), [])

    def test_what_makes_it_unavailable(self):
        self.install(verbs="")
        self.assertIn("doesn't describe", self.listed()["operations_unavailable"])
        manifest = self.installed() / "cquarry-plugin.toml"
        for more, why in ((VERBS, "no output"), (OUTPUT, None)):
            manifest.write_text(manifest.read_text() + more)
            Script().run(main, ["plugin", "verify", "fixture", "--yes"])
            reason = self.listed()["operations_unavailable"]
            self.assertIn(why, reason) if why else self.assertIsNone(reason)
        self.loaded()
        self.touch()
        row = self.listed()
        self.assertIn("isn't approved", row["operations_unavailable"])
        self.assertEqual(row["operations"], [])
        self.edit(">=3.90.0", ">=99.0.0")
        self.assertIn("another version", self.listed()["operations_unavailable"])
        self.assertEqual(self.loaded(), 0)

    def test_a_changed_reader_is_unavailable_until_it_is_installed_again(self):
        verbs = VERBS.replace(', "library_write"', "") + OUTPUT
        self.install(verbs=verbs, capabilities=("read",))
        self.assertIsNone(self.listed()["operations_unavailable"])
        self.touch()
        self.assertIn("changed", self.listed()["operations_unavailable"])

    def test_an_approval_after_a_change_counts(self):
        self.install(verbs=VERBS + OUTPUT)
        self.touch()
        Script().run(main, ["plugin", "verify", "fixture", "--yes"])
        self.assertIsNone(self.listed()["operations_unavailable"])

    def test_a_verb_that_the_code_lacks_fails_the_check(self):
        for verbs in (
            VERBS.replace("retitle", "rename"),
            VERBS + VERBS.replace("retitle", "rename"),
        ):
            plugin = _write_plugin(
                self.home / "drift", "fixture", capabilities=("read", "write")
            )
            manifest = plugin / "cquarry-plugin.toml"
            manifest.write_text(manifest.read_text() + verbs)
            (plugin / "example_plugin.py").write_text(CODE)
            report, _manifest, _digest = verify(plugin)
            self.assertFalse(report.ok)
            self.assertIn("rename", " ".join(report.lines))

    def run_verb(self, code):
        """Run ``retitle`` with other code, approved, and with --apply."""
        path = self.installed() / "example_plugin.py"
        path.write_text(
            "def register(context):\n"
            "    return {'retitle': verb, 'other': verb}\n\n\n"
            f"def verb(ctx, argv):\n    {code}\n    print('went through')\n"
        )
        approvals = Approvals.load()
        approvals.entries["fixture"][-1]["payload_sha256"] = payload_hash(path.parent)
        approvals.save()
        command = ["plugin", "run", "--library", self.db_path, "--apply"]
        command += ["--backup-dir", str(self.backups), "fixture"]
        return [Script().run(main, [*command, verb]) for verb in ("retitle", "other")]

    def test_a_verb_can_do_only_what_it_says(self):
        self.install(
            verbs=VERBS.replace(', "library_write"', ""),
            capabilities=("read", "write", "network"),
        )
        before = self.titles()
        write = (
            "ctx.write.apply(ctx.db_path, [ctx.plan.plan_set_title(1, 'No')], "
            "backup_dir=ctx.backup_dir)"
        )
        with mock.patch("cquarry_cli.httpfetch.open_http", side_effect=AssertionError):
            for code, why in (
                (write, "'write' capability"),
                (
                    "ctx.network.fetch('https://example.invalid/')",
                    "'network' capability",
                ),
            ):
                for text in self.run_verb(code):
                    self.assertIn(why, text)
                    self.assertNotIn("went through", text)
        self.assertEqual(self.titles(), before)
        for text in self.run_verb("ctx.db.get_book(1)"):
            self.assertIn("went through", text)

    def test_without_declarations_nothing_changes(self):
        self.install(verbs="")
        for text in self.run_verb(
            "ctx.write.apply(ctx.db_path, [ctx.plan.plan_set_title(1, 'Yes')], "
            "backup_dir=ctx.backup_dir, quiet=True)"
        ):
            self.assertIn("went through", text)
        self.assertEqual(self.titles()[0], "Yes")


class TestVerbDeclarations(unittest.TestCase):
    def setUp(self):
        self.data = tomllib.loads(VERBS)["verbs"]

    def parse(self, data=None):
        return parse_verbs(data or self.data, ("read", "write"))

    def test_the_command_line_it_builds(self):
        verb = self.parse()["retitle"]
        self.assertEqual(
            verb.argv({"ids": [1, 2], "word": "-x", "loud": True, "times": 2}),
            ["retitle", "--ids=1,2", "--word=-x", "--times=2", "--loud"],
        )
        self.assertNotIn("--loud", verb.argv({"ids": [1], "word": "x", "loud": False}))
        for values, why in (
            ({"word": "x"}, "books first"),
            ({"ids": [1]}, "word is required"),
            ({"ids": [], "word": "x"}, "ids is empty"),
            ({"ids": [True], "word": "x"}, "integer"),
            ({"ids": [1], "search": "a", "word": "x"}, "only one of"),
            ({"search": "  ", "word": "x"}, "blank"),
            ({"ids": [1], "word": "x", "place": "under"}, "one of"),
            ({"ids": [1], "word": "x", "times": 0}, "at least"),
            ({"ids": [1], "word": "x", "extra": 1}, "unknown option"),
        ):
            with self.subTest(values), self.assertRaisesRegex(ValueError, why):
                verb.argv(values)

    def test_the_schema_says_what_the_host_checks(self):
        verb = self.parse()["retitle"]
        schema = verb.input_schema()
        self.assertEqual(schema_problems(schema), [])
        for values in (
            {"ids": [1], "word": "x"},
            {"search": "a", "word": "x", "loud": True, "times": 3, "place": "after"},
            {"word": "x"},
            {"ids": [1]},
            {"ids": [], "word": "x"},
            {"ids": ["1"], "word": "x"},
            {"ids": [1], "search": "a", "word": "x"},
            {"ids": [1], "word": ""},
            {"ids": [1], "word": "x", "place": "under"},
            {"ids": [1], "word": "x", "times": 4},
            {"ids": [1], "word": "x", "extra": 1},
        ):
            with self.subTest(values):
                self.assertEqual(not check(schema, values), not verb.problems(values))

    def test_declarations_that_are_refused(self):
        def change(*path, value):
            data = copy.deepcopy(self.data)
            table = data["retitle"]
            for key in path[:-1]:
                table = table[key]
            table[path[-1]] = value
            return data

        options = ("input", "properties")
        for data, why in (
            ([], "table"),
            ({"Bad Name": {}}, "lower-case"),
            (change("extra", value=1), "unknown key"),
            (change("summary", value=" "), "summary"),
            (change("effects", value=["magic"]), "effects"),
            (change("effects", value=["network"]), "capability"),
            (change("scope", value="none"), "scope"),
            (change("scope", value="all"), "scope"),
            (change("version", value=0), "version"),
            (change("version", value=True), "version"),
            (change("output", value="object"), "output must be"),
            (change("output", value={"$ref": "#/a"}), "output has the unsupported"),
            (change("input", "required", value=["nothing"]), "required"),
            (change(*options, "word", "type", value="date"), "type"),
            (change(*options, "word", "flag", value="-w; rm"), "flag"),
            (change(*options, "word", "minimum", value=1), "numeric"),
            (change(*options, "word", "selects", value="ids"), "selects"),
            (change(*options, "word", "selects", value="search"), "two options"),
            (change(*options, "times", "default", value=9), "default"),
            (change(*options, "place", "enum", value=[1]), "enum"),
            (change(*options, "ids", "items", value={"type": "date"}), "items"),
        ):
            with self.subTest(why), self.assertRaisesRegex(ValueError, why):
                parse_verbs(data, ("read", "write"))

    def test_the_guide_s_example(self):
        text = (Path(__file__).parent.parent / "docs/plugins.md").read_text()
        example = text.split("```toml\n")[1].split("```")[0]
        verb = self.parse(tomllib.loads(example)["verbs"])["retag"]
        self.assertEqual(
            verb.argv({"ids": [1, 2], "new": "Food", "limit": 5}),
            ["retag", "--ids=1,2", "--new=Food", "--max-books=5"],
        )

    def test_a_bad_declaration_names_the_manifest(self):
        with tempfile.TemporaryDirectory() as root:
            plugin = _write_plugin(Path(root), "fixture")
            path = plugin / "cquarry-plugin.toml"
            self.assertEqual(load_manifest(path).verbs, {})
            path.write_text(path.read_text() + VERBS)
            with self.assertRaisesRegex(ManifestError, "library_write"):
                load_manifest(path)


if __name__ == "__main__":
    unittest.main()
