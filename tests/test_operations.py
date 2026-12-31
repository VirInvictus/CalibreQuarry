"""Typed operation descriptions (#402) and the schema checker behind them."""

import contextlib
import io
import json
import unittest
from unittest import mock

from cquarry_cli import helpcli, operations
from cquarry_cli.cli import _READ_MODE_SPECS, build_parser, main
from cquarry_cli.contract import check, not_together, schema_problems
from cquarry_cli.dests import WRITE_FLAG_DESTS
from cquarry_cli.intake.commands import COMMANDS
from cquarry_cli.plugins.schema import EFFECTS


class TestChecker(unittest.TestCase):
    def test_values(self):
        for schema, good, bad in (
            ({"type": "integer"}, [0, -3], [True, 1.0, "1", None]),
            ({"type": "number"}, [0, 1.5], [True, float("nan"), float("inf")]),
            ({"type": ["string", "null"]}, ["", None], [0, []]),
            ({"enum": [1, "a", True]}, [1, "a", True], [1.5, "b", False]),
            ({"enum": [1]}, [1], [True]),
            ({"minimum": 1, "maximum": 3}, [1, 3], [0, 3.1]),
            ({"type": "string", "minLength": 1, "maxLength": 2}, ["ab"], ["", "abc"]),
            (
                {"type": "array", "items": {"type": "integer"}, "uniqueItems": True},
                [[], [1, 2]],
                [[1, 1], ["1"], {}],
            ),
            (
                {
                    "type": "object",
                    "properties": {"a": {"type": "string"}, "b": {}},
                    "required": ["a"],
                    "additionalProperties": False,
                    "allOf": [not_together("a", "b")],
                },
                [{"a": "x"}],
                [{}, {"a": 1}, {"a": "x", "c": 1}, {"a": "x", "b": 1}, []],
            ),
            (
                {"oneOf": [{"required": ["a"]}, {"required": ["b"]}]},
                [{"a": 1}, {"b": 1}],
                [{}, {"a": 1, "b": 1}],
            ),
        ):
            self.assertEqual(schema_problems(schema), [])
            for value in good:
                with self.subTest(schema=schema, good=value):
                    self.assertEqual(check(schema, value), [])
            for value in bad:
                with self.subTest(schema=schema, bad=value):
                    self.assertNotEqual(check(schema, value), [])

    def test_messages_never_repeat_the_value(self):
        schema = {
            "type": "object",
            "properties": {"a": {"enum": ["x"]}, "b": {"type": "integer"}},
            "additionalProperties": False,
        }
        text = " ".join(check(schema, {"a": "secret", "b": "secret", "secret": 1}))
        self.assertNotIn("secret", text)

    def test_schemas_that_promise_too_much_are_refused(self):
        for schema in (
            {"$ref": "https://example.invalid/x.json"},
            {"pattern": "^a"},
            {"properties": {"a": {"format": "date"}}},
            {"type": "date"},
            {"type": [["string"]]},
            {"enum": []},
            {"minimum": "1"},
            {"maxItems": -1},
            {"required": "a"},
            {"items": [1]},
            {"allOf": {"type": "string"}},
            {"additionalProperties": {}},
            "string",
        ):
            with self.subTest(schema):
                self.assertNotEqual(schema_problems(schema), [])


class TestDescriptions(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.document = json.loads(operations.describe())
        cls.by_id = {o["id"]: o for o in cls.document["operations"]}

    def test_facts_carry_the_lossy_marker_vocabulary(self):
        # Issue #543: the marker -> lossy mapping is a published surface.
        # A lane pre-authorization binds to it by name; the manifest's
        # per-repair markers ride the same vocabulary.
        (fact,) = [
            f for f in self.document["facts"] if f["id"] == "lossy-repair-markers"
        ]
        self.assertEqual(
            fact["markers"],
            [
                "stripped_pagination",
                "stripped_broken_tags",
                "stripped_watermarks",
                "dropped_marker",
                "stub_docs_dropped",
                "dead_font_faces_stripped",
            ],
        )
        self.assertIn("LOSSY_FIX_MARKERS", fact["mirrors"])
        self.assertIn("1.47", fact["floor"])

    def test_every_command_is_described_once(self):
        self.assertEqual(len(self.by_id), len(self.document["operations"]))
        kinds = {}
        for name in self.by_id:
            kind, _, rest = name.partition(".")
            kinds.setdefault(kind, set()).add(rest)
        self.assertEqual(kinds["read"], {spec.key for spec in _READ_MODE_SPECS})
        self.assertEqual(kinds["run"], set(helpcli.RUN_VERBS))
        self.assertEqual(kinds["run"], operations.RUN_EFFECTS.keys())
        routes = {route for route, _module, _exits in COMMANDS}
        self.assertEqual(kinds["intake"], {r.replace(" ", ".") for r in routes})
        self.assertEqual(routes, operations.INTAKE_EFFECTS.keys())
        single = kinds["write"] - {"set"} | kinds["schema"]
        batch = self.by_id["write.set"]["input"]["properties"].keys()
        self.assertEqual(set(WRITE_FLAG_DESTS) - single - batch, set())

    def test_schemas_and_effects_are_valid(self):
        self.assertLess(set(EFFECTS), operations.EFFECTS.keys())
        for name, operation in self.by_id.items():
            with self.subTest(name):
                self.assertEqual(schema_problems(operation["input"]), [])
                self.assertEqual(schema_problems(operation.get("output", {})), [])
                self.assertLessEqual(
                    set(operation["effects"]), operations.EFFECTS.keys()
                )
                self.assertTrue(operation["effects"] and operation["summary"])
                statuses = operation["result"].get("statuses", [])
                self.assertLessEqual(set(statuses), operations.STATUSES.keys())
                self.assertEqual("exits" in operation["result"], not statuses)
                self.assertNotIn("SUPPRESS", json.dumps(operation))

    def test_reading_never_claims_to_write_the_library(self):
        for name, operation in self.by_id.items():
            if name.startswith(("read.", "scope.", "books.")):
                self.assertNotIn("library_write", operation["effects"], name)

    def test_an_option_that_names_an_output_means_a_file_write(self):
        outputs = {"output", "out", "json", "csv", "dest", "export", "results"}
        outputs |= {"copy_to", "export_plan", "bindery_report", "vl_export"}
        for name, operation in self.by_id.items():
            if outputs & operation["input"]["properties"].keys():
                self.assertIn("file_write", operation["effects"], name)

    def test_only_scoped_operations_have_typed_results(self):
        for name, operation in self.by_id.items():
            scoped = operation["surface"] == "scoped"
            self.assertEqual("output" in operation, scoped, name)
            self.assertEqual("command" in operation, not scoped, name)

    def test_the_schemas_agree_with_the_command_line(self):
        def line(name, values):
            operation = self.by_id[name]
            words = operation["command"].split()[1:]
            for dest, value in values.items():
                flag = operation["input"]["properties"][dest]["x-flag"]
                if flag not in words and flag is not None:
                    words.append(flag)
                values = value if isinstance(value, list) else [value]
                words += [str(v) for v in values if v is not True and v is not None]
            return words

        for name, values, fits in (
            ("read.search", {"search": "a", "limit": 3, "count_only": True}, True),
            ("read.search", {"search": "a", "limit": "x"}, False),
            ("read.stats", {"stats": True, "format": "json"}, True),
            ("read.stats", {"stats": True, "format": "pdf"}, False),
            ("read.vl_compare", {"vl_compare": ["a", "b"]}, True),
            ("read.vl_compare", {"vl_compare": ["a"]}, False),
            ("read.facets", {"facets": None}, True),
            ("write.set_title", {"set_title": ["1", "T"]}, True),
            ("write.set_title", {"set_title": ["1"]}, False),
            ("run.fts-index", {"enable": True}, True),
            ("run.fts-index", {"enable": True, "disable": True}, False),
            ("run.notes", {"apply": True}, True),
        ):
            with self.subTest(name, values=values):
                schema = self.by_id[name]["input"]
                self.assertEqual(not check(schema, values), fits, check(schema, values))
                with mock.patch("sys.stderr"):
                    try:
                        build_parser().parse_args(line(name, values))
                        parsed = True
                    except SystemExit:
                        parsed = False
                self.assertEqual(parsed, fits)

    def test_unknown_and_missing_fields(self):
        schema = self.by_id["write.set"]["input"]
        for values, fits in (
            ({"set_ids": "1", "batch_add_tag": ["a"]}, True),
            ({"batch_add_tag": ["a"]}, False),
            ({"set_ids": "1", "from_search": "a"}, False),
            ({"set_ids": "1", "sql": "a"}, False),
        ):
            with self.subTest(values):
                self.assertEqual(not check(schema, values), fits)

    def test_discovery_touches_nothing(self):
        with (
            mock.patch("cquarry.db.CalibreDB.__init__", side_effect=AssertionError),
            mock.patch("sqlite3.connect", side_effect=AssertionError),
            mock.patch("subprocess.Popen", side_effect=AssertionError),
            mock.patch("socket.socket", side_effect=AssertionError),
            mock.patch(
                "cquarry_cli.plugins.harness.load_plugin", side_effect=AssertionError
            ),
            mock.patch.dict("os.environ", {"FORCE_COLOR": "1"}),
        ):
            # Only stdout is the document. A warning on stderr is not.
            with contextlib.redirect_stdout(io.StringIO()) as out:
                main(["--help", "operations"])
        text = out.getvalue()
        self.assertNotIn("\x1b", text)
        self.assertEqual(json.loads(text), self.document)


if __name__ == "__main__":
    unittest.main()
