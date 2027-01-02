"""The plugin host suite (Phase 21): the gates, the harness, and the verbs.

The git-path tests drive REAL repositories (git init + commit in a tmpdir,
`plugin add file://...`, `plugin update --all`), because the update flow's
hash-compare and re-gate classes are exactly the layer mocks cannot cover
(the live-seam lesson). The registry, approvals, and cache all live under an
isolated CQUARRY_PLUGIN_HOME per test.
"""

import contextlib
import io
import json
import os
import py_compile
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from typing import ClassVar
from unittest import mock

from cquarry_cli.cli import build_parser, main
from cquarry_cli.plugins import gitops
from cquarry_cli.plugins.discovery import discover
from cquarry_cli.plugins.harness import payload_hash, verify
from cquarry_cli.plugins.manifest import (
    FloorError,
    ManifestError,
    _floor_tuple,
    _version_tuple,
    check_floors,
    load_manifest,
)
from cquarry_cli.plugins.scratch import build_scratch
from cquarry_cli.plugins.store import Approvals, Registry, StoreError, save_json

EXAMPLE = Path(__file__).resolve().parent / "example_echo"


def _manifest_text(
    name: str,
    capabilities=("read",),
    host_floor=">=3.90.0",
    probes=None,
) -> str:
    caps = ", ".join(f'"{c}"' for c in capabilities)
    lines = [
        "schema = 1",
        f'name = "{name}"',
        'version = "0.1.0"',
        "api_version = 1",
        'license = "MIT"',
        f"capabilities = [{caps}]",
        'entry = "example_plugin:register"',
        'description = "test plugin"',
        "",
        "[requires]",
        'cquarry = ">=1.0.0"',
        f'calibrequarry = "{host_floor}"',
        "",
        "[upstream]",
        'source = "https://example.invalid/repo"',
        f'plugin = "{name}"',
        'version = "0.1.0"',
        'license = "MIT"',
        'derivation = "original"',
    ]
    if probes:
        quoted = ", ".join(f'"{p}"' for p in probes)
        lines += ["", "[verify]", f"probes = [{quoted}]"]
    return "\n".join(lines) + "\n"


def _write_plugin(root: Path, name: str, **kwargs) -> Path:
    plugin_dir = root / name
    plugin_dir.mkdir(parents=True, exist_ok=True)
    (plugin_dir / "cquarry-plugin.toml").write_text(_manifest_text(name, **kwargs))
    shutil.copy(EXAMPLE / "example_plugin.py", plugin_dir / "example_plugin.py")
    return plugin_dir


def _git_source(root: Path, name: str = "src_repo", **kwargs) -> str:
    """A real single-plugin git repository; returns its file:// URL."""
    repo = root / name
    repo.mkdir(parents=True, exist_ok=True)
    (repo / "cquarry-plugin.toml").write_text(
        _manifest_text(name.replace("-", "_"), **kwargs)
    )
    shutil.copy(EXAMPLE / "example_plugin.py", repo / "example_plugin.py")
    (repo / "README.md").write_text("test source\n")
    for cmd in (
        ["git", "init", "-q", "-b", "main"],
        ["git", "add", "-A"],
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "one"],
    ):
        subprocess.run(cmd, cwd=repo, check=True, capture_output=True)
    return repo.as_uri()


class PluginHomeCase(unittest.TestCase):
    """An isolated CQUARRY_PLUGIN_HOME per test."""

    def setUp(self) -> None:
        self._old_home = os.environ.get("CQUARRY_PLUGIN_HOME")
        self.home = Path(tempfile.mkdtemp(prefix="cquarry-plugins-test-"))
        os.environ["CQUARRY_PLUGIN_HOME"] = str(self.home)

    def tearDown(self) -> None:
        if self._old_home is None:
            os.environ.pop("CQUARRY_PLUGIN_HOME", None)
        else:
            os.environ["CQUARRY_PLUGIN_HOME"] = self._old_home
        shutil.rmtree(self.home, ignore_errors=True)

    def _args(self, *argv):
        parser = build_parser()
        return parser.parse_args(["plugin", *argv])


class TestPlanGateSignatures(unittest.TestCase):
    # plan_notes (issue #113 seam 3) is the one exemption: its return is
    # the NotesWriteOp data, not a printing action, so quiet belongs to
    # WriteGate.apply_notes (and dry_run_notes prints nothing at all).
    _QUIET_EXEMPT: ClassVar[set[str]] = {"plan_notes"}

    def test_every_planning_factory_accepts_quiet(self):
        import inspect

        from cquarry_cli.plugins.gates import PlanGate

        for name, method in inspect.getmembers(PlanGate, inspect.isfunction):
            if not name.startswith("plan_"):
                continue
            if name in self._QUIET_EXEMPT:
                continue
            with self.subTest(method=name):
                quiet = inspect.signature(method).parameters["quiet"]
                self.assertIs(quiet.default, False)
                self.assertIs(quiet.kind, inspect.Parameter.KEYWORD_ONLY)


class TestVerificationBoundaries(PluginHomeCase):
    def test_verification_refuses_symlinks_before_loading(self):
        payload = _write_plugin(self.home, "probe_plugin")
        data = self.home / "sample_data"
        data.mkdir()
        (data / "notes.txt").write_text("ordinary fixture data")
        for target in (data, data / "notes.txt", data / "absent.txt"):
            with self.subTest(target=target):
                link = payload / "linked_data"
                link.symlink_to(target, target_is_directory=target.is_dir())
                try:
                    err = io.StringIO()
                    with (
                        mock.patch(
                            "cquarry_cli.plugins.harness.load_plugin",
                            return_value=(None, None, {}),
                        ) as loader,
                        contextlib.redirect_stderr(err),
                        redirect_stdout(io.StringIO()),
                    ):
                        code = main(["plugin", "verify", str(payload)])
                    self.assertEqual(code, 1)
                    self.assertIn("symbolic link", err.getvalue())
                    loader.assert_not_called()
                finally:
                    link.unlink()

    def test_verify_reports_exit_codes_and_isolates_plugin_home(self):
        payload = _write_plugin(
            self.home, "probe_plugin", probes=["probe 0", "probe 7"]
        )
        (payload / "example_plugin.py").write_text(
            "def register(context):\n"
            "    context.save_config({'state': 'scratch'})\n"
            "    def probe(ctx, argv):\n"
            "        (ctx.cache_dir() / 'fixture.txt').write_text('scratch')\n"
            "        raise SystemExit(int(argv[0]))\n"
            "    return {'probe': probe}\n"
        )
        out = io.StringIO()
        err = io.StringIO()
        with redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(["plugin", "verify", str(payload)])
        self.assertEqual(code, 1)
        self.assertIn("probe 'probe 0' exited 0", out.getvalue())
        self.assertIn("probe 'probe 7' exited 7", err.getvalue())
        self.assertEqual(os.environ.get("CQUARRY_PLUGIN_HOME"), str(self.home))
        self.assertFalse((self.home / "config").exists())
        self.assertFalse((self.home / "plugin-cache").exists())


class TestManifestValidation(unittest.TestCase):
    def test_example_manifest_loads(self) -> None:
        manifest = load_manifest(EXAMPLE / "cquarry-plugin.toml")
        self.assertEqual(manifest.name, "example_echo")
        self.assertEqual(manifest.capabilities, ("read",))
        self.assertFalse(manifest.writes)

    def test_name_must_equal_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            wrong = Path(tmp) / "other_name"
            wrong.mkdir()
            shutil.copy(EXAMPLE / "cquarry-plugin.toml", wrong / "cquarry-plugin.toml")
            with self.assertRaises(ManifestError):
                load_manifest(wrong / "cquarry-plugin.toml")

    def test_unknown_schema_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            plugin = _write_plugin(Path(tmp), "schema_two")
            path = plugin / "cquarry-plugin.toml"
            path.write_text(
                _manifest_text("schema_two").replace("schema = 1", "schema = 2")
            )
            with self.assertRaises(ManifestError):
                load_manifest(path)

    def test_unknown_capability_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            plugin = _write_plugin(
                Path(tmp), "cap_weird", capabilities=("read", "root")
            )
            with self.assertRaises(ManifestError):
                load_manifest(plugin / "cquarry-plugin.toml")

    def test_malformed_floor_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            plugin = _write_plugin(Path(tmp), "floor_weird", host_floor="1.2.3")
            with self.assertRaises(ManifestError):
                load_manifest(plugin / "cquarry-plugin.toml")

    def test_missing_requires_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            plugin = _write_plugin(Path(tmp), "no_requires")
            text = (plugin / "cquarry-plugin.toml").read_text()
            text = (
                text.split("[requires]")[0]
                + "[upstream]\n"
                + text.split("[upstream]")[1]
            )
            (plugin / "cquarry-plugin.toml").write_text(text)
            with self.assertRaises(ManifestError):
                load_manifest(plugin / "cquarry-plugin.toml")


class TestVersionFloors(unittest.TestCase):
    def test_tuple_parsing(self) -> None:
        self.assertEqual(_version_tuple("1.29.2"), (1, 29, 2))
        self.assertEqual(_floor_tuple(">=3.94.0"), (3, 94, 0))

    def test_numeric_floors_use_release_order_for_installed_versions(self):
        from dataclasses import replace

        manifest = replace(
            load_manifest(EXAMPLE / "cquarry-plugin.toml"), requires_cquarry=">=1.0.0"
        )
        for version in ("1", "1.0", "1.0.0.post1", "1.0.0.post1.dev1", "1.0.1.dev1"):
            with self.subTest(version=version):
                with mock.patch(
                    "cquarry_cli.plugins.manifest.engine_version", return_value=version
                ):
                    check_floors(manifest)
        for version in ("1.0.dev0", "1.0rc1", "unavailable"):
            with self.subTest(version=version):
                with mock.patch(
                    "cquarry_cli.plugins.manifest.engine_version", return_value=version
                ):
                    with self.assertRaisesRegex(FloorError, "fix:"):
                        check_floors(manifest)

    def test_unreachable_host_floor_refuses_with_the_fix(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            plugin = _write_plugin(Path(tmp), "future_plugin", host_floor=">=99.0.0")
            manifest = load_manifest(plugin / "cquarry-plugin.toml")
            with self.assertRaises(FloorError) as ctx:
                check_floors(manifest)
            self.assertIn(">=99.0.0", str(ctx.exception))
            self.assertIn("upgrade calibrequarry", str(ctx.exception))

    def test_satisfied_floors_pass(self) -> None:
        manifest = load_manifest(EXAMPLE / "cquarry-plugin.toml")
        check_floors(manifest)


class TestDiscovery(unittest.TestCase):
    def test_single_plugin_source(self) -> None:
        source = discover(EXAMPLE)
        self.assertEqual(source.shape, "single")
        self.assertEqual(source.names, ["example_echo"])

    def test_multi_plugin_source(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_plugin(root, "plugin_a")
            _write_plugin(root, "plugin_b")
            source = discover(root)
            self.assertEqual(source.shape, "multi")
            self.assertEqual(source.names, ["plugin_a", "plugin_b"])

    def test_empty_source_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ManifestError):
                discover(Path(tmp))

    def test_duplicate_names_refused(self) -> None:
        # Two package dirs claiming one name: the manifests disagree with
        # their own dirs first (name must equal dir), so discovery refuses
        # with ManifestError either way -- the dup check guards the same
        # broken state at the source level.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_plugin(root, "twin_a")
            _write_plugin(root, "twin_b")
            pattern = 'name = "twin_'
            replacement = 'name = "twin'
            for dirname in ("twin_a", "twin_b"):
                path = root / dirname / "cquarry-plugin.toml"
                path.write_text(path.read_text().replace(pattern, replacement))
            with self.assertRaises(ManifestError):
                discover(root)


class TestPayloadHash(unittest.TestCase):
    def test_stable_and_change_sensitive(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            plugin = _write_plugin(Path(tmp), "hashed")
            first = payload_hash(plugin)
            self.assertEqual(first, payload_hash(plugin))
            (plugin / "example_plugin.py").write_text("# changed\n")
            self.assertNotEqual(first, payload_hash(plugin))

    def test_only_bytecode_in_pycache_is_ignored(self):
        # #499: a source file or link in __pycache__ kept the old approval.
        with tempfile.TemporaryDirectory() as tmp:
            plugin = _write_plugin(Path(tmp), "cached")
            first = payload_hash(plugin)
            cache = plugin / "__pycache__"
            cache.mkdir()
            (cache / "example_plugin.cpython-314.pyc").write_bytes(b"bytecode")
            (cache / "example_plugin.cpython-314.pyo").write_bytes(b"bytecode")
            git = plugin / ".git"
            git.mkdir()
            (git / "HEAD").write_text("ref: refs/heads/main")
            self.assertEqual(payload_hash(plugin), first)
            for name in ("injected.py", "data.json"):
                with self.subTest(name=name):
                    (cache / name).write_text("x = 1\n")
                    self.assertNotEqual(payload_hash(plugin), first)
                    (cache / name).unlink()
            self.assertEqual(payload_hash(plugin), first)
            # Python imports a .pyc that stands where the source would.
            (plugin / "helper.pyc").write_bytes(b"bytecode")
            self.assertNotEqual(payload_hash(plugin), first)
            (plugin / "helper.pyc").unlink()
            (cache / "link.pyc").symlink_to("/etc/hosts")
            with self.assertRaises(ManifestError):
                payload_hash(plugin)

    def test_git_named_ancestor_does_not_hide_payload(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ordinary = _write_plugin(root / "ordinary", "plant")
            nested = _write_plugin(root / ".git", "plant")
            self.assertEqual(payload_hash(nested), payload_hash(ordinary))
            old_hash = payload_hash(nested)
            (nested / "example_plugin.py").write_text("# new payload\n")
            self.assertNotEqual(payload_hash(nested), old_hash)


class TestStore(PluginHomeCase):
    def test_bad_store_schema_and_rows_are_refused(self):
        for cls, filename, document in (
            (Registry, "plugins.json", {"schema": True}),
            (Registry, "plugins.json", {"schema": 1, "sources": [{}]}),
            (
                Registry,
                "plugins.json",
                {"schema": 1, "plugins": {"name": {"source": "src"}}},
            ),
            (Approvals, "plugin-approvals.json", {"schema": 9}),
            (
                Approvals,
                "plugin-approvals.json",
                {"schema": 1, "approvals": {"name": [{}]}},
            ),
        ):
            with self.subTest(filename=filename, document=document):
                (self.home / filename).write_text(json.dumps(document))
                with self.assertRaises(StoreError):
                    cls.load()

    def test_failed_store_save_leaves_existing_data_and_no_temp_file(self):
        path = self.home / "store.json"
        save_json(path, {"old": True})
        with self.assertRaises(TypeError):
            save_json(path, {"unserializable": object()})
        self.assertEqual(json.loads(path.read_text()), {"old": True})
        self.assertEqual(list(self.home.iterdir()), [path])

    def test_non_object_plugin_config_is_ignored(self):
        from cquarry_cli.plugins.gates import PluginContext

        context = PluginContext("fixture", ("read",))
        context.config_path().write_text("[]")
        self.assertEqual(context.load_config(), {})

    def test_registry_round_trip_and_drop(self) -> None:
        registry = Registry.load()
        registry.add_source("src", "https://example.invalid/repo", "git", "/tmp/nope")
        registry.plugins["p"] = {"source": "src", "dir": "/tmp/nope"}
        registry.save()
        loaded = Registry.load()
        self.assertEqual(loaded.source("src")["url"], "https://example.invalid/repo")
        self.assertIn("p", loaded.plugins)
        self.assertEqual(loaded.drop_source("src"), 1)
        self.assertEqual(loaded.plugins, {})

    def test_approvals_re_gate_on_hash_change(self) -> None:
        approvals = Approvals.load()
        approvals.record("p", "0.1.0", ["read", "write"], "hash-one")
        approvals.save()
        loaded = Approvals.load()
        self.assertTrue(loaded.approves("p", "hash-one"))
        self.assertFalse(loaded.approves("p", "hash-two"))
        loaded.record("p", "0.2.0", ["read", "write"], "hash-two")
        self.assertTrue(loaded.approves("p", "hash-two"))
        self.assertEqual(len(loaded.entries["p"]), 2)


class TestGitops(unittest.TestCase):
    def test_slug_for(self) -> None:
        self.assertEqual(
            gitops.slug_for("https://github.com/x/cquarry-plugins"), "cquarry-plugins"
        )
        self.assertEqual(gitops.slug_for("https://github.com/x/repo.git"), "repo")
        self.assertEqual(gitops.slug_for("https://github.com/x/repo/"), "repo")

    def test_scp_remote_uses_the_repository_name(self):
        self.assertEqual(gitops.slug_for("git@example.invalid:repo.git"), "repo")


class TestVerify(PluginHomeCase):
    def test_scratch_library_supports_page_and_comment_plans(self):
        import sqlite3

        from cquarry.write import WritableCalibreDB

        from cquarry_cli.plugins.gates import _PLAN_GATE

        db = build_scratch(self.home / "scratch")
        plans = (
            _PLAN_GATE.plan_set_pages(1, 42, quiet=True),
            _PLAN_GATE.plan_set_comments(1, "fixture", quiet=True),
            _PLAN_GATE.plan_set_comments(1, "updated", quiet=True),
        )
        with WritableCalibreDB(str(db)) as writer, writer.batch():
            for _label, action in plans:
                self.assertEqual(action(writer)[0], 0)
        with contextlib.closing(sqlite3.connect(db)) as con:
            self.assertEqual(
                con.execute(
                    "SELECT pages FROM books_pages_link WHERE book=1"
                ).fetchall(),
                [(42,)],
            )
            self.assertEqual(
                con.execute("SELECT text FROM comments WHERE book=1").fetchall(),
                [("updated",)],
            )

    def test_bad_specs_exit_cleanly_before_approval(self):
        spec = self.home / "spec.json"
        for content in ("{", "[]", '{"probes": 3}', '{"probes": [42]}'):
            with self.subTest(content=content):
                spec.write_text(content, encoding="utf-8")
                err = io.StringIO()
                with contextlib.redirect_stderr(err):
                    rc = main(["plugin", "verify", str(EXAMPLE), "--spec", str(spec)])
                self.assertIn(rc, (1, 2))
                self.assertIn("ERROR:", err.getvalue())
                self.assertIn("spec", err.getvalue().lower())

    def test_wrong_manifest_shapes_fail_before_import(self):
        for replace, new in (
            ("schema = 1", "schema = true"),
            ('capabilities = ["read"]', 'capabilities = [{name = "read"}]'),
            ("schema = 1", 'schema = 1\nverify = "bad"'),
            ('probes = ["hello"]', 'probes = "hello"'),
        ):
            with self.subTest(new=new):
                plugin = _write_plugin(self.home, "fixture")
                path = plugin / "cquarry-plugin.toml"
                spec = _manifest_text(
                    "fixture", probes=["hello"] if "probes =" in new else None
                )
                self.assertIn(replace, spec)
                path.write_text(spec.replace(replace, new))
                with self.assertRaises(ManifestError):
                    load_manifest(path)
                report, _, _ = verify(plugin)
                self.assertFalse(report.ok)

    def test_dotted_entry_loads_parent_package_and_relative_modules(self):
        plugin = _write_plugin(self.home, "fixture", probes=["hello"])
        manifest = plugin / "cquarry-plugin.toml"
        manifest.write_text(
            manifest.read_text().replace(
                "example_plugin:register", "nested.entry:register"
            )
        )
        folder = plugin / "nested"
        folder.mkdir()
        (folder / "__init__.py").write_text("expected = 17\n")
        (folder / "sibling.py").write_text("answer = 17\n")
        (folder / "entry.py").write_text(
            "from . import expected\n"
            "from .sibling import answer\n"
            "def register(ctx):\n"
            "    return {'hello': lambda context, args: int(answer != expected)}\n"
        )
        report, _, _ = verify(plugin)
        self.assertTrue(report.ok, report.lines)

    def test_plugin_imports_do_not_read_python_cache_files(self):
        plugin = _write_plugin(self.home, "fixture", capabilities=("read", "write"))
        manifest_path = plugin / "cquarry-plugin.toml"
        manifest_path.write_text(
            manifest_path.read_text().replace(
                "example_plugin:register", "nested.entry:register"
            )
        )
        package = plugin / "nested"
        package.mkdir()
        (package / "__init__.py").write_text("VALUE = 1\n")
        (package / "entry.py").write_text(
            "def register(ctx):\n"
            "    def read(ctx, argv):\n"
            "        from . import VALUE, helper\n"
            "        return VALUE + helper.VALUE\n"
            "    return {'read': read}\n"
        )
        (package / "helper.py").write_text("VALUE = 2\n")
        digest = payload_hash(plugin)
        cache_files = {
            py_compile.compile(str(source), doraise=True)
            for source in package.glob("*.py")
        }

        from importlib.machinery import SourceFileLoader

        from cquarry_cli.plugins.gates import PluginContext
        from cquarry_cli.plugins.harness import load_plugin

        original = SourceFileLoader.get_data

        def track_reads(loader, path):
            self.assertNotIn(path, cache_files)
            return original(loader, path)

        manifest = load_manifest(manifest_path)
        with (
            PluginContext(plugin_name=manifest.name, capabilities=("read",)) as ctx,
            mock.patch.object(SourceFileLoader, "get_data", track_reads),
        ):
            _, _, verbs = load_plugin(manifest, ctx)
            self.assertEqual(verbs["read"](ctx, []), 3)
        self.assertEqual(payload_hash(plugin), digest)

    def test_quoted_probes_and_scratch_cleanup(self):
        plugin = _write_plugin(self.home, "quoted")
        (plugin / "example_plugin.py").write_text(
            "def register(context):\n"
            "    return {'check': lambda ctx, argv: 0 if argv == ['two words'] else 1}\n",
            encoding="utf-8",
        )
        spec = self.home / "spec.json"
        spec.write_text(json.dumps({"probes": ['check "two words"']}), encoding="utf-8")
        with mock.patch.object(tempfile, "tempdir", str(self.home)):
            report, _, _ = verify(plugin, spec_path=spec)
        self.assertTrue(report.ok, report.lines)
        self.assertEqual(list(self.home.glob("cquarry-verify-*")), [])

    def test_failed_entry_import_is_removed_from_module_cache(self):
        from cquarry_cli.plugins.gates import PluginContext
        from cquarry_cli.plugins.harness import load_plugin

        plugin = _write_plugin(self.home, "failed_import")
        (plugin / "example_plugin.py").write_text(
            'from . import sibling\nraise RuntimeError("fixture import")\n'
        )
        (plugin / "sibling.py").write_text("x = 1\n")
        manifest = load_manifest(plugin / "cquarry-plugin.toml")
        prefix = "cquarry_plugin_failed_import_example_plugin"
        try:
            with PluginContext(
                plugin_name=manifest.name, capabilities=("read",)
            ) as ctx:
                with self.assertRaisesRegex(RuntimeError, "fixture import"):
                    load_plugin(manifest, ctx)
            self.assertFalse(any(name.startswith(prefix) for name in sys.modules))
        finally:
            for name in list(sys.modules):
                if name.startswith(prefix):
                    sys.modules.pop(name)

    def test_engine_floor_is_checked_before_plugin_install(self):
        plugin = _write_plugin(self.home, "engine_floor")
        path = plugin / "cquarry-plugin.toml"
        path.write_text(
            path.read_text().replace('cquarry = ">=1.0.0"', 'cquarry = ">=99.0.0"')
        )
        report, _, _ = verify(plugin)
        self.assertFalse(report.ok)
        self.assertTrue(
            any("cquarry" in line and "99.0.0" in line for line in report.lines)
        )

    def test_example_verifies_with_its_probe(self) -> None:
        report, manifest, digest = verify(EXAMPLE)
        self.assertTrue(report.ok, report.lines)
        self.assertEqual(manifest.name, "example_echo")
        self.assertTrue(any("probe 'hello' exited 0" in line for line in report.lines))

    def test_floor_block_fails_the_report(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            plugin = _write_plugin(Path(tmp), "future", host_floor=">=99.0.0")
            report, manifest, _digest = verify(plugin)
            self.assertFalse(report.ok)
            self.assertTrue(any(">=99.0.0" in line for line in report.lines))
            self.assertIsNotNone(manifest)

    def test_spec_probes_run(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            spec = Path(tmp) / "spec.json"
            spec.write_text(json.dumps({"probes": ["hello"]}))
            report, _m, _d = verify(EXAMPLE, spec_path=spec)
            self.assertTrue(
                any("probe 'hello' exited 0" in line for line in report.lines)
            )


class TestVerbs(PluginHomeCase):
    def test_unreachable_sources_and_invalid_selectors_leave_no_clone(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(
                main(["plugin", "add", (self.home / "missing").as_uri()]), 1
            )
        self.assertIn("ERROR:", err.getvalue())
        source = _git_source(self.home, "reject")
        self.assertEqual(main(["plugin", "add", source, "--plugin", "unknown"]), 2)
        self.assertIsNone(Registry.load().source("reject"))
        self.assertFalse((self.home / "cache" / "reject").exists())
        with mock.patch(
            "cquarry_cli.plugins.verbs.discover", side_effect=ValueError("fixture")
        ):
            self.assertEqual(main(["plugin", "add", source]), 2)
        self.assertFalse((self.home / "cache" / "reject").exists())

    def test_installed_missing_manifest_and_corrupt_registry_exit_cleanly(self):
        plugin = _write_plugin(self.home, "local_plugin")
        self.assertEqual(main(["plugin", "add", str(plugin)]), 0)
        (plugin / "cquarry-plugin.toml").unlink()
        for args in (["list"], ["list", "--format", "json"], ["run", "local_plugin"]):
            with self.subTest(args=args):
                err = io.StringIO()
                with contextlib.redirect_stderr(err):
                    self.assertEqual(main(["plugin", *args]), 1)
                self.assertIn("ERROR:", err.getvalue())
                self.assertIn("manifest", err.getvalue())
        for content in ("{", "[]", '{"sources": 3}'):
            with self.subTest(content=content):
                (self.home / "plugins.json").write_text(content)
                err = io.StringIO()
                with contextlib.redirect_stderr(err):
                    self.assertEqual(main(["plugin", "list"]), 1)
                self.assertIn("plugins.json", err.getvalue())

    def test_list_regates_on_live_write_capability(self):
        plugin = _write_plugin(self.home, "changed_caps")
        self.assertEqual(main(["plugin", "add", str(plugin)]), 0)
        (plugin / "cquarry-plugin.toml").write_text(
            _manifest_text("changed_caps", ("read", "write"))
        )
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(main(["plugin", "list"]), 0)
        self.assertIn("[read/write]", out.getvalue())
        self.assertIn("RE-GATED", out.getvalue())

    def test_json_list_reports_live_hash_gating_and_floor(self):
        plugin = _write_plugin(self.home, "changed_caps")
        self.assertEqual(main(["plugin", "add", str(plugin)]), 0)

        def listing():
            with redirect_stdout(io.StringIO()) as out:
                self.assertEqual(main(["plugin", "list", "--format", "json"]), 0)
            return json.loads(out.getvalue())["plugins"]["changed_caps"]

        before = listing()
        self.assertEqual(before["live_payload_sha256"], payload_hash(plugin))
        self.assertIs(before["re_gated"], False)
        self.assertIsNone(before["floor_error"])
        (plugin / "cquarry-plugin.toml").write_text(
            _manifest_text("changed_caps", ("read", "write"), host_floor=">=99.0.0"),
            encoding="utf-8",
        )
        after = listing()
        self.assertEqual(after["live_payload_sha256"], payload_hash(plugin))
        self.assertNotEqual(before["live_payload_sha256"], after["live_payload_sha256"])
        self.assertIs(after["re_gated"], True)
        self.assertIn("99.0.0", after["floor_error"])
        self.assertEqual(after["approval"], before["approval"])

    def test_remove_git_source_cleans_its_clone(self):
        url = _git_source(self.home, "removable")
        self.assertEqual(main(["plugin", "add", url]), 0)
        clone = Path(Registry.load().source("removable")["path"])
        self.assertTrue(clone.is_dir())
        self.assertEqual(main(["plugin", "remove", "--source", "removable"]), 0)
        self.assertFalse(clone.exists())
        self.assertTrue((self.home / "removable").is_dir())

    def test_add_local_single_installs_readonly_without_a_prompt(self) -> None:
        code = main(["plugin", "add", str(EXAMPLE)])
        self.assertEqual(code, 0)
        registry = Registry.load()
        self.assertIn("example_echo", registry.plugins)
        self.assertEqual(registry.plugins["example_echo"]["source"], "example_echo")

    def test_add_re_register_is_a_noop_without_force(self) -> None:
        main(["plugin", "add", str(EXAMPLE)])
        code = main(["plugin", "add", str(EXAMPLE)])
        self.assertEqual(code, 0)
        self.assertEqual(len(Registry.load().sources), 1)

    def test_different_source_with_same_basename_is_refused(self):
        first = _git_source(self.home / "first", "shared")
        second = _git_source(self.home / "second", "shared")
        self.assertEqual(main(["plugin", "add", first, "--no-install"]), 0)
        registered = Registry.load().sources
        self.assertEqual(main(["plugin", "add", first, "--force", "--no-install"]), 0)
        message = io.StringIO()
        with contextlib.redirect_stderr(message):
            self.assertEqual(
                main(["plugin", "add", second, "--force", "--no-install"]), 2
            )
        self.assertIn("different source", message.getvalue())
        self.assertEqual(Registry.load().sources, registered)

    def test_list_renders_text_and_json(self) -> None:
        main(["plugin", "add", str(EXAMPLE)])
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            main(["plugin", "list"])
        self.assertIn("plugin example_echo", buffer.getvalue())
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            main(["plugin", "list", "--format", "json"])
        payload = json.loads(buffer.getvalue())
        self.assertIn("example_echo", payload["plugins"])

    def test_list_refuses_non_json_format(self) -> None:
        main(["plugin", "add", str(EXAMPLE)])
        self.assertEqual(main(["plugin", "list", "--format", "csv"]), 2)

    def test_run_hello_counts_the_scratch_library(self) -> None:
        main(["plugin", "add", str(EXAMPLE)])
        scratch = build_scratch(self.home / "run-scratch")
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = main(
                [
                    "plugin",
                    "run",
                    "--library",
                    str(scratch),
                    "example_echo",
                    "hello",
                ]
            )
        self.assertEqual(code, 0)
        self.assertIn("hello from example_echo: 2 book(s)", buffer.getvalue())

    def test_run_bare_lists_the_verbs(self) -> None:
        main(["plugin", "add", str(EXAMPLE)])
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            code = main(["plugin", "run", "--library", "unused", "example_echo"])
        self.assertEqual(code, 0)
        self.assertIn("verbs for example_echo: hello", buffer.getvalue())

    def test_run_unknown_plugin_is_usage(self) -> None:
        self.assertEqual(main(["plugin", "run", "ghost"]), 2)

    def test_write_plugin_gates_through_verify_and_approve(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            url = _git_source(Path(tmp), "writer_repo", capabilities=("read", "write"))
            code = main(["plugin", "add", url, "--yes"])
            self.assertEqual(code, 0)
            approvals = Approvals.load()
            self.assertIn("writer_repo", approvals.entries)
            live = payload_hash(Path(Registry.load().plugins["writer_repo"]["dir"]))
            self.assertTrue(approvals.approves("writer_repo", live))

    def test_apply_refuses_after_payload_changes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            url = _git_source(Path(tmp), "writer_repo", capabilities=("read", "write"))
            main(["plugin", "add", url, "--yes"])
            plugin_dir = Path(Registry.load().plugins["writer_repo"]["dir"])
            module_file = plugin_dir / "example_plugin.py"
            module_file.write_text(module_file.read_text() + "\n# drifted\n")
            scratch = build_scratch(self.home / "apply-scratch")
            code = main(
                [
                    "plugin",
                    "run",
                    "--apply",
                    "--library",
                    str(scratch),
                    "writer_repo",
                    "hello",
                ]
            )
            self.assertEqual(code, 1)
            # The dry run is unaffected by the re-gate: no --apply, no refusal.
            buffer = io.StringIO()
            with contextlib.redirect_stdout(buffer):
                code = main(
                    ["plugin", "run", "--library", str(scratch), "writer_repo", "hello"]
                )
            self.assertEqual(code, 0)

    def test_update_all_reports_an_empty_source_registry(self) -> None:
        out = io.StringIO()
        with redirect_stdout(out):
            code = main(["plugin", "update", "--all"])
        self.assertEqual(code, 0)
        self.assertEqual(
            out.getvalue(),
            "no plugin sources registered (cquarry plugin add <git-url-or-path>)\n",
        )

    def test_update_re_gates_a_changed_write_plugin(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            url = _git_source(Path(tmp), "writer_repo", capabilities=("read", "write"))
            repo = Path(tmp) / "writer_repo"
            main(["plugin", "add", url, "--yes"])
            before = Registry.load().plugins["writer_repo"]["payload_sha256"]
            module_file = repo / "example_plugin.py"
            module_file.write_text(module_file.read_text() + "\n# v2\n")
            subprocess.run(
                ["git", "add", "-A"],
                cwd=repo,
                check=True,
                capture_output=True,
            )
            subprocess.run(
                [
                    "git",
                    "-c",
                    "user.name=t",
                    "-c",
                    "user.email=t@t",
                    "commit",
                    "-qm",
                    "two",
                ],
                cwd=repo,
                check=True,
                capture_output=True,
            )
            code = main(["plugin", "update", "--all", "--yes"])
            self.assertEqual(code, 0)
            after = Registry.load().plugins["writer_repo"]["payload_sha256"]
            self.assertNotEqual(before, after)
            self.assertEqual(len(Approvals.load().entries["writer_repo"]), 2)

    def test_update_updates_a_changed_readonly_plugin(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            url = _git_source(Path(tmp), "src_repo")
            repo = Path(tmp) / "src_repo"
            main(["plugin", "add", url])
            before = Registry.load().plugins["src_repo"]["payload_sha256"]
            module_file = repo / "example_plugin.py"
            module_file.write_text(module_file.read_text() + "\n# v2\n")
            subprocess.run(
                ["git", "add", "-A"], cwd=repo, check=True, capture_output=True
            )
            subprocess.run(
                [
                    "git",
                    "-c",
                    "user.name=t",
                    "-c",
                    "user.email=t@t",
                    "commit",
                    "-qm",
                    "two",
                ],
                cwd=repo,
                check=True,
                capture_output=True,
            )
            self.assertEqual(main(["plugin", "update", "--all"]), 0)
            self.assertNotEqual(
                before, Registry.load().plugins["src_repo"]["payload_sha256"]
            )

    def test_update_isolates_a_dead_source(self) -> None:
        main(["plugin", "add", str(EXAMPLE)])
        registry = Registry.load()
        registry.add_source(
            "dead", "file:///nonexistent/repo.git", "git", "/nonexistent/repo"
        )
        registry.save()
        code = main(["plugin", "update", "--all"])
        self.assertEqual(code, 1)
        self.assertIn("example_echo", Registry.load().plugins)

    def test_update_reports_new_plugins_without_installing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "multi_repo"
            root.mkdir(parents=True)
            _write_plugin(root, "plugin_a")
            subprocess.run(
                ["git", "init", "-q", "-b", "main"],
                cwd=root,
                check=True,
                capture_output=True,
            )
            subprocess.run(
                ["git", "add", "-A"], cwd=root, check=True, capture_output=True
            )
            subprocess.run(
                [
                    "git",
                    "-c",
                    "user.name=t",
                    "-c",
                    "user.email=t@t",
                    "commit",
                    "-qm",
                    "one",
                ],
                cwd=root,
                check=True,
                capture_output=True,
            )
            main(["plugin", "add", root.as_uri(), "--plugin", "plugin_a"])
            self.assertNotIn("plugin_b", Registry.load().plugins)
            _write_plugin(root, "plugin_b")
            subprocess.run(
                ["git", "add", "-A"], cwd=root, check=True, capture_output=True
            )
            subprocess.run(
                [
                    "git",
                    "-c",
                    "user.name=t",
                    "-c",
                    "user.email=t@t",
                    "commit",
                    "-qm",
                    "two",
                ],
                cwd=root,
                check=True,
                capture_output=True,
            )
            code = main(["plugin", "update", "--all"])
            self.assertEqual(code, 0)
            registry = Registry.load()
            self.assertNotIn("plugin_b", registry.plugins)
            self.assertIn("plugin_a", registry.plugins)

    def test_conflicting_plugin_selectors_are_usage_errors(self) -> None:
        self.assertEqual(main(["plugin", "add", str(EXAMPLE)]), 0)
        before = Registry.load()
        for argv, flags in (
            (["plugin", "update", "--all", "example_echo"], ("--all",)),
            (
                ["--db", "a", "plugin", "run", "--library", "b", "example_echo"],
                ("--db", "--library"),
            ),
            (
                ["plugin", "remove", "example_echo", "--source", "example_echo"],
                ("--source",),
            ),
        ):
            with self.subTest(argv=argv):
                out, err = io.StringIO(), io.StringIO()
                with redirect_stdout(out), contextlib.redirect_stderr(err):
                    code = main(argv)
                self.assertEqual(code, 2)
                self.assertEqual(out.getvalue(), "")
                for flag in flags:
                    self.assertIn(flag, err.getvalue())
                self.assertEqual(Registry.load(), before)

    def test_remove_plugin_and_source(self) -> None:
        main(["plugin", "add", str(EXAMPLE)])
        self.assertEqual(main(["plugin", "remove", "example_echo"]), 0)
        self.assertNotIn("example_echo", Registry.load().plugins)
        self.assertEqual(main(["plugin", "remove", "--source", "example_echo"]), 0)
        self.assertEqual(Registry.load().sources, [])

    def test_uninstalled_sources_are_reserved_for_verification(self) -> None:
        self.assertEqual(main(["plugin", "add", str(EXAMPLE)]), 0)
        self.assertEqual(main(["plugin", "remove", "example_echo"]), 0)
        self.assertTrue(Registry.load().sources)
        scratch = build_scratch(self.home / "run-scratch")
        err = io.StringIO()
        with (
            contextlib.redirect_stderr(err),
            mock.patch("cquarry_cli.plugins.verbs.run_plugin_verb") as invoke,
        ):
            code = main(
                ["plugin", "run", "--library", str(scratch), "example_echo", "hello"]
            )
        self.assertEqual(code, 2)
        self.assertIn("cquarry plugin install example_echo", err.getvalue())
        invoke.assert_not_called()

    def test_verify_records_approval_for_write_plugins(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            url = _git_source(Path(tmp), "writer_repo", capabilities=("read", "write"))
            main(["plugin", "add", url, "--no-install"])
            code = main(["plugin", "verify", "writer_repo", "--yes"])
            self.assertEqual(code, 0)
            self.assertIn("writer_repo", Approvals.load().entries)
            self.assertNotIn("writer_repo", Registry.load().plugins)
            code = main(["plugin", "install", "writer_repo"])
            self.assertEqual(code, 0)
            self.assertIn("writer_repo", Registry.load().plugins)

    def test_verify_refuses_a_failing_plugin(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            plugin = _write_plugin(Path(tmp), "future", host_floor=">=99.0.0")
            code = main(["plugin", "verify", str(plugin)])
            self.assertEqual(code, 1)


class TestSurfaceWiring(unittest.TestCase):
    def test_help_json_carries_the_plugin_topic(self) -> None:
        from cquarry_cli.helpcli import topic_json

        payload = json.loads(topic_json())
        self.assertIn("plugin", payload["topics"])
        details = payload["topic_details"]["plugin"]
        self.assertIn("exits", details)
        self.assertTrue(details["gates"])

    def test_plugin_topic_page_renders(self) -> None:
        from cquarry_cli.helpcli import topic_plugin

        text = topic_plugin()
        self.assertIn("cquarry plugin add", text)
        self.assertIn("exit codes", text)

    def test_bare_plugin_command_is_a_usage_error(self) -> None:
        parser = build_parser()
        with self.assertRaises(SystemExit):
            parser.parse_args(["plugin"])

    def test_run_tail_passes_unknown_flags_verbatim(self) -> None:
        # REMAINDER: the verb tail is the plugin's flag space (--ids is not
        # the host's), and the host flags precede the plugin name.
        parser = build_parser()
        args = parser.parse_args(
            [
                "plugin",
                "run",
                "--apply",
                "--library",
                "/tmp/x",
                "p",
                "scan",
                "--ids",
                "2",
            ]
        )
        self.assertTrue(args.apply)
        self.assertEqual(args.library, "/tmp/x")
        self.assertEqual(args.plugin_name, "p")
        self.assertEqual(args.plugin_args, ["scan", "--ids", "2"])

    def test_run_tail_bare(self) -> None:
        parser = build_parser()
        args = parser.parse_args(["plugin", "run", "p"])
        self.assertEqual(args.plugin_args, [])

    def test_unknown_plugin_install_is_usage(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            old = os.environ.get("CQUARRY_PLUGIN_HOME")
            os.environ["CQUARRY_PLUGIN_HOME"] = tmp
            try:
                self.assertEqual(main(["plugin", "install", "ghost"]), 2)
            finally:
                if old is None:
                    os.environ.pop("CQUARRY_PLUGIN_HOME", None)
                else:
                    os.environ["CQUARRY_PLUGIN_HOME"] = old


class TestWriteGateApply(unittest.TestCase):
    """The WriteGate's plan output must be consumable by run_write_batch:
    the (label, action) pair shape (the extract_isbn port's live find)."""

    def test_quiet_plan_actions_keep_apply_stdout_empty(self) -> None:
        import sqlite3
        from unittest.mock import patch

        from cquarry_cli.plugins.gates import _PLAN_GATE, _WRITE_GATE

        with tempfile.TemporaryDirectory() as tmp:
            scratch = build_scratch(Path(tmp) / "lib")
            backup = Path(tmp) / "backup"
            actions = [
                _PLAN_GATE.plan_set_title(1, "Updated", quiet=True),
                _PLAN_GATE.plan_set_author_sort(1, "Updated Sort", quiet=True),
            ]
            stdout = io.StringIO()
            with (
                patch("cquarry_cli.guards.calibre_running", return_value=False),
                redirect_stdout(stdout),
            ):
                rc = _WRITE_GATE.apply(
                    str(scratch), actions, backup_dir=backup, quiet=True
                )
            self.assertEqual(rc, 0)
            self.assertEqual(stdout.getvalue(), "")
            self.assertTrue(list(backup.glob("metadata-*.db")))
            with contextlib.closing(sqlite3.connect(scratch)) as conn:
                stored = conn.execute(
                    "SELECT title, author_sort FROM books WHERE id = 1"
                ).fetchone()
            self.assertEqual(stored, ("Updated", "Updated Sort"))

    def test_plan_update_path_repairs_a_scratch_library(self) -> None:
        import sqlite3
        from unittest.mock import patch

        from cquarry_cli.plugins.gates import _PLAN_GATE, _WRITE_GATE

        with tempfile.TemporaryDirectory() as tmp:
            scratch = build_scratch(Path(tmp) / "lib")
            old = scratch.parent / "Previous Author/Scratch One (1)"
            old.mkdir(parents=True)
            (old / "metadata.opf").write_bytes(b"sidecar")
            with contextlib.closing(sqlite3.connect(scratch)) as conn, conn:
                conn.execute(
                    "UPDATE books SET path = ? WHERE id = 1",
                    ("Previous Author/Scratch One (1)",),
                )

            action = _PLAN_GATE.plan_update_path(1)
            self.assertTrue(old.exists())
            with patch("cquarry_cli.guards.calibre_running", return_value=False):
                rc = _WRITE_GATE.apply(
                    str(scratch), [action], backup_dir=Path(tmp) / "backup"
                )
            self.assertEqual(rc, 0)
            self.assertFalse(old.exists())
            expected = scratch.parent / "Scratch, Author/Scratch One (1)/metadata.opf"
            self.assertEqual(expected.read_bytes(), b"sidecar")

    def test_plan_identifier_yields_label_action_pairs(self) -> None:
        self.enterContext(
            mock.patch("cquarry_cli.guards.calibre_running", return_value=False)
        )
        from cquarry_cli.plugins.gates import PluginContext, _WRITE_GATE
        from cquarry_cli.plugins.scratch import build_scratch

        tmp = tempfile.mkdtemp(prefix="cq-gate-")
        try:
            scratch = build_scratch(Path(tmp) / "lib")
            context = PluginContext(
                plugin_name="p",
                capabilities=("read", "write"),
                db_path=str(scratch),
                dry_run=False,
            )
            pair = context.write.plan_identifier(2, "isbn", "9780140445688")
            self.assertIsInstance(pair, tuple)
            label, action = pair
            self.assertIn("isbn", label)
            # The apply rails (issue #81): the backup dir is part of the
            # call now, and the backup file lands in it.
            bak = Path(tmp) / "bak"
            code = _WRITE_GATE.apply(str(scratch), [pair], backup_dir=str(bak))
            self.assertEqual(code, 0)
            self.assertTrue(any(bak.glob("metadata-*.db")))
            import sqlite3

            conn = sqlite3.connect(scratch)
            stored = conn.execute(
                "SELECT val FROM identifiers WHERE book = 2 AND type = 'isbn'"
            ).fetchone()
            conn.close()
            self.assertEqual(stored[0], "9780140445688")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_plan_rename_entity_refuses_unsupported_scoped_engine(self) -> None:
        from cquarry_cli.plugins.gates import PlanGate

        for version in ("1.34.3", "2.0.0rc1", None):
            with (
                self.subTest(version=version),
                mock.patch(
                    "cquarry_cli.plugins.manifest.engine_version",
                    return_value=version,
                ),
                self.assertRaisesRegex(ValueError, r"requires >=2\.0\.0"),
            ):
                PlanGate().plan_rename_entity(
                    "tags", "Before", "After", restrict_to_book_ids=[1]
                )

    def test_plan_rename_entity_forwards_scope_and_preserves_global_call(self) -> None:
        from cquarry_cli.plugins.gates import PlanGate

        gate = PlanGate()
        for scope in ([2, 4], [], None):
            with (
                self.subTest(scope=scope),
                mock.patch(
                    "cquarry_cli.plugins.manifest.engine_version",
                    return_value="2.0.0" if scope is not None else "1.34.3",
                ),
            ):
                writer = mock.Mock()
                writer.rename_entity.return_value = 1
                kwargs = {} if scope is None else {"restrict_to_book_ids": list(scope)}
                label, apply = gate.plan_rename_entity(
                    "tags", "Before", "After", restrict_to_book_ids=scope, quiet=True
                )
                if scope is not None:
                    scope.append(8)
                    self.assertIn("selected books", label)
                self.assertEqual(apply(writer), (0, "applied"))
                writer.rename_entity.assert_called_once_with(
                    "tags", "Before", "After", split_multi=False, **kwargs
                )

    def test_plan_rename_entity_is_literal_unless_asked_to_split(self) -> None:
        """#579: plugins written before cquarry 3.19.0 expect one name."""
        import sqlite3

        from cquarry.write import WritableCalibreDB

        from cquarry_cli.plugins.gates import PlanGate
        from cquarry_cli.plugins.scratch import build_scratch

        for options, names in (
            ({}, {"Simon & Schuster"}),
            ({"split_multi": True}, {"Simon", "Schuster"}),
        ):
            with (
                self.subTest(options=options),
                tempfile.TemporaryDirectory() as tmp,
            ):
                scratch = build_scratch(Path(tmp) / "lib")
                _label, rename = PlanGate().plan_rename_entity(
                    "authors",
                    "Scratch, Author",
                    "Simon & Schuster",
                    quiet=True,
                    **options,
                )
                with WritableCalibreDB(str(scratch)) as writer:
                    self.assertEqual(rename(writer), (0, "applied"))
                con = sqlite3.connect(scratch)
                self.addCleanup(con.close)
                found = {r[0] for r in con.execute("SELECT name FROM authors")}
                self.assertLessEqual(names, found)
                self.assertEqual("Simon & Schuster" in found, not options)

    def test_plan_merge_books_keeps_formats_and_reading_state_apart(self) -> None:
        """#580: the factory and its preview never merge metadata."""
        from cquarry_cli.plugins.gates import PlanGate

        gate = PlanGate()
        writer = mock.Mock()
        writer.merge_books.return_value = {"removed": [2, 3]}
        label, merge = gate.plan_merge_books(1, iter([2, 3]), quiet=True)
        self.assertEqual(label, "merge #2, #3 into book 1 (files -> trash)")
        self.assertEqual(merge(writer), (0, "applied"))
        writer.merge_books.assert_called_once_with(
            1, [2, 3], metadata=False, uncarried="refuse"
        )

    def test_preview_merge_books_writes_nothing(self) -> None:
        from cquarry.db import CalibreDB

        from cquarry_cli.plugins.gates import PlanGate
        from cquarry_cli.plugins.scratch import build_scratch

        with tempfile.TemporaryDirectory() as tmp:
            scratch = Path(build_scratch(Path(tmp) / "lib"))
            with CalibreDB(str(scratch)) as db:
                one, two = sorted(db.all_ids())[:2]
            before = scratch.read_bytes()
            report = PlanGate().preview_merge_books(
                str(scratch), one, [two], uncarried="drop"
            )
            self.assertEqual(report["removed"], [two])
            self.assertEqual(report["fields"], {})
            self.assertEqual(scratch.read_bytes(), before)

    def test_action_gate_pairs(self) -> None:
        self.enterContext(
            mock.patch("cquarry_cli.guards.calibre_running", return_value=False)
        )
        """The action-class gates: every plan_* returns the (label, action)
        pair and every action runs through run_write_batch."""
        from cquarry_cli.plugins.gates import PluginContext, _WRITE_GATE
        from cquarry_cli.plugins.scratch import build_scratch

        tmp = tempfile.mkdtemp(prefix="cq-gate2-")
        try:
            scratch = build_scratch(Path(tmp) / "lib")
            context = PluginContext(
                plugin_name="p",
                capabilities=("read", "write"),
                db_path=str(scratch),
                dry_run=False,
            )
            gate = context.write
            add = gate.plan_add_format(2, "EPUB", "merged2", 4096)
            remove_fmt = gate.plan_remove_format(1, "EPUB")
            rename = gate.plan_rename_entity("authors", "Scratch, Author", "New Name")
            remove_book = gate.plan_remove_book(2)
            self.assertTrue(
                all(
                    isinstance(p, tuple) for p in (add, remove_fmt, rename, remove_book)
                )
            )
            code = _WRITE_GATE.apply(
                str(scratch),
                [add, remove_fmt, rename, remove_book],
                backup_dir=str(Path(tmp) / "bak"),
            )
            self.assertEqual(code, 0)
            import sqlite3

            conn = sqlite3.connect(scratch)
            rows = conn.execute(
                "SELECT book FROM data WHERE format = 'EPUB'"
            ).fetchall()
            books = conn.execute("SELECT id FROM books ORDER BY id").fetchall()
            author = conn.execute(
                "SELECT name FROM authors WHERE name = 'New Name'"
            ).fetchall()
            old_author = conn.execute(
                "SELECT name FROM authors WHERE name = 'Scratch, Author'"
            ).fetchall()
            conn.close()
            self.assertEqual(rows, [])  # book 2's added row cascaded away
            self.assertEqual([b[0] for b in books], [1])  # book 2 removed
            self.assertEqual(len(author), 1)
            self.assertEqual(old_author, [])  # the old spelling is gone
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class TestConfigSeam(unittest.TestCase):
    """Contract 2: the per-plugin config seam (load/save, isolated dir)."""

    def test_round_trip_and_isolation(self) -> None:
        import json as _json
        from cquarry_cli.plugins.gates import PluginContext
        from cquarry_cli.plugins.store import plugin_config_dir

        home = Path(tempfile.mkdtemp(prefix="cq-cfg-"))
        old = os.environ.get("CQUARRY_PLUGIN_HOME")
        os.environ["CQUARRY_PLUGIN_HOME"] = str(home)
        try:
            a = PluginContext(plugin_name="alpha", capabilities=("read",))
            a.save_config({"libraries": {"u1": {"bookExemptions": [[1, 2]]}}})
            b = PluginContext(plugin_name="beta", capabilities=("read",))
            self.assertEqual(b.load_config(), {})
            self.assertEqual(
                a.load_config(), {"libraries": {"u1": {"bookExemptions": [[1, 2]]}}}
            )
            self.assertNotEqual(plugin_config_dir("alpha"), plugin_config_dir("beta"))
            self.assertTrue(a.config_path().exists())
            self.assertEqual(_json.loads(a.config_path().read_text()), a.load_config())
        finally:
            if old is None:
                os.environ.pop("CQUARRY_PLUGIN_HOME", None)
            else:
                os.environ["CQUARRY_PLUGIN_HOME"] = old
            shutil.rmtree(home, ignore_errors=True)

    def test_multi_file_package_plugin_loads(self) -> None:
        """The loader's package half: `from . import sibling` resolves
        against the plugin dir under the unique per-plugin package name."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_plugin(root, "packaged")
            (root / "packaged" / "cquarry-plugin.toml").write_text(
                _manifest_text("packaged").replace(
                    "example_plugin:register", "plugin:register"
                )
            )
            (root / "packaged" / "packaged_helper.py").write_text(
                "HELLO = 'from the helper'\n"
            )
            plugin_py = root / "packaged" / "plugin.py"
            plugin_py.write_text(
                "from . import packaged_helper as _helper\n\n\n"
                "def register(context):\n"
                "    def hello(ctx, argv):\n"
                "        print(_helper.HELLO)\n"
                "        return 0\n"
                "    return {'hello': hello}\n"
            )
            from cquarry_cli.plugins.gates import PluginContext
            from cquarry_cli.plugins.harness import load_plugin
            from cquarry_cli.plugins.manifest import load_manifest

            manifest = load_manifest(root / "packaged" / "cquarry-plugin.toml")
            context = PluginContext(
                plugin_name="packaged", capabilities=("read",), dry_run=True
            )
            _module, _register, verbs = load_plugin(manifest, context)
            with redirect_stdout(io.StringIO()) as out:
                self.assertEqual(verbs["hello"](context, []), 0)
            self.assertEqual(out.getvalue(), "from the helper\n")

    def test_plan_seam_allows_dry_planning(self) -> None:
        """Contract 3: planning (label building) is allowed in dry runs;
        execution still demands the write capability."""
        from cquarry_cli.plugins.gates import PluginContext

        home = Path(tempfile.mkdtemp(prefix="cq-plan-"))
        old = os.environ.get("CQUARRY_PLUGIN_HOME")
        os.environ["CQUARRY_PLUGIN_HOME"] = str(home)
        try:
            dry = PluginContext(
                plugin_name="p",
                capabilities=("read", "write"),
                db_path="/tmp/nowhere.db",
                dry_run=True,
            )
            pair = dry.plan.plan_identifier(1, "isbn", "9780140445688")
            self.assertIsInstance(pair, tuple)
            with self.assertRaises(PermissionError):
                _ = dry.write  # execution stays gated under dry runs
            apply_ctx = PluginContext(
                plugin_name="p",
                capabilities=("read", "write"),
                db_path="/tmp/nowhere.db",
                dry_run=False,
            )
            # Contract 3 as amended (issue #81): planning and executing
            # are DIFFERENT gates now. The plan face carries no apply at
            # all, so a read-only or dry-run context cannot reach
            # run_write_batch through it; only the write face executes,
            # and only with the backup rail.
            from cquarry_cli.plugins.gates import PlanGate, WriteGate

            self.assertIsInstance(apply_ctx.plan, PlanGate)
            self.assertIsInstance(apply_ctx.write, WriteGate)
            self.assertIsNot(apply_ctx.write, apply_ctx.plan)
            self.assertFalse(hasattr(apply_ctx.plan, "apply"))
            self.assertTrue(hasattr(apply_ctx.write, "apply"))
            self.assertIsInstance(apply_ctx.plan.plan_add_tags(1, ["x"]), tuple)
        finally:
            if old is None:
                os.environ.pop("CQUARRY_PLUGIN_HOME", None)
            else:
                os.environ["CQUARRY_PLUGIN_HOME"] = old
            shutil.rmtree(home, ignore_errors=True)

    def test_contracts_up_to_4_accepted_contract_5_refused(self) -> None:
        from cquarry_cli.plugins.manifest import FloorError, check_floors, load_manifest

        manifest = load_manifest(EXAMPLE / "cquarry-plugin.toml")
        self.assertEqual(manifest.api_version, 1)
        check_floors(manifest)  # contract 1 plugins stay welcome
        with tempfile.TemporaryDirectory() as tmp:
            plugin = _write_plugin(Path(tmp), "future_api")
            path = plugin / "cquarry-plugin.toml"
            for api in (2, 3, 4):
                path.write_text(
                    _manifest_text("future_api").replace(
                        "api_version = 1", f"api_version = {api}"
                    )
                )
                check_floors(load_manifest(path))
            path.write_text(
                _manifest_text("future_api").replace(
                    "api_version = 1", "api_version = 5"
                )
            )
            with self.assertRaises(FloorError):
                check_floors(load_manifest(path))


class TestUpdateGateBeforeOverwrite(PluginHomeCase):
    """Issue #82: the update flow used to hard-reset the cached tree and
    advance last_commit BEFORE the floor/verify/approval gates, so a
    declined write-plugin update left the NEW code on disk under the OLD
    approval (plugin run --apply refused on the hash) and a later
    `plugin update --yes` printed "up to date" forever. The gates now run
    before anything lands, and a source with any failed gate rolls its
    tree back whole."""

    def _commit(self, repo: Path) -> None:
        subprocess.run(["git", "add", "-A"], cwd=repo, check=True, capture_output=True)
        subprocess.run(
            ["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "v2"],
            cwd=repo,
            check=True,
            capture_output=True,
        )

    def test_force_add_rolls_back_after_discovery_failure(self):
        upstream = self.home / "source"
        url = _git_source(upstream, "fixture_plugin")
        self.assertEqual(main(["plugin", "add", url]), 0)
        old_registry = Registry.load()
        checkout = Path(old_registry.source("fixture_plugin")["path"])
        old_head = gitops.head_commit(checkout)
        (upstream / "fixture_plugin" / "cquarry-plugin.toml").write_text("invalid =")
        self._commit(upstream / "fixture_plugin")
        self.assertEqual(main(["plugin", "add", url, "--force"]), 2)
        self.assertEqual(gitops.head_commit(checkout), old_head)
        self.assertEqual(Registry.load(), old_registry)
        self.assertEqual(
            load_manifest(checkout / "cquarry-plugin.toml").name, "fixture_plugin"
        )

    def test_force_add_decline_leaves_a_retryable_source(self):
        upstream = self.home / "source"
        url = _git_source(upstream, "fixture_plugin", capabilities=("read", "write"))
        self.assertEqual(main(["plugin", "add", url, "--yes"]), 0)
        old_registry = Registry.load()
        old_approvals = Approvals.load()
        checkout = Path(old_registry.source("fixture_plugin")["path"])
        old_head = gitops.head_commit(checkout)
        source = upstream / "fixture_plugin"
        (source / "README.md").write_text("A new revision.")
        self._commit(source)
        with mock.patch("sys.stdin.isatty", return_value=False):
            self.assertEqual(main(["plugin", "add", url, "--force"]), 1)
        self.assertEqual(gitops.head_commit(checkout), old_head)
        self.assertEqual(Registry.load(), old_registry)
        self.assertEqual(Approvals.load(), old_approvals)
        self.assertEqual(main(["plugin", "update", "--all", "--yes"]), 0)
        self.assertEqual(
            Registry.load().source("fixture_plugin")["last_commit"],
            gitops.head_commit(source),
        )

    def test_update_rolls_back_when_an_installed_plugin_vanishes(self):
        for replacement in (False, True):
            with self.subTest(replacement=replacement):
                name = "fixture_replacement" if replacement else "fixture_removal"
                upstream = self.home / "source"
                url = _git_source(upstream, name)
                self.assertEqual(main(["plugin", "add", url]), 0)
                old_registry = Registry.load()
                checkout = Path(old_registry.source(name)["path"])
                old_head = gitops.head_commit(checkout)
                source = upstream / name
                (source / "cquarry-plugin.toml").unlink()
                if replacement:
                    _write_plugin(source, "new_name")
                self._commit(source)

                err = io.StringIO()
                with contextlib.redirect_stderr(err):
                    self.assertEqual(main(["plugin", "update", name]), 1)
                self.assertIn(
                    f"installed plugins missing upstream: {name}", err.getvalue()
                )
                self.assertEqual(gitops.head_commit(checkout), old_head)
                self.assertEqual(Registry.load(), old_registry)
                self.assertEqual(
                    load_manifest(checkout / "cquarry-plugin.toml").name, name
                )

    def test_legacy_source_without_commit_rolls_back_to_its_checkout(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "legacy_writer"
            url = _git_source(
                source.parent, source.name, capabilities=("read", "write")
            )
            self.assertEqual(main(["plugin", "add", url, "--yes"]), 0)
            registry = Registry.load()
            entry = registry.source("legacy_writer")
            checkout = Path(entry["path"])
            previous_head = gitops.head_commit(checkout)
            entry["last_commit"] = ""
            registry.save()
            plugin = source / "example_plugin.py"
            plugin.write_text(plugin.read_text() + "\n# next revision\n")
            self._commit(source)
            with (
                mock.patch("sys.stdin.isatty", return_value=True),
                mock.patch("builtins.input", side_effect=EOFError),
            ):
                self.assertEqual(main(["plugin", "update", "--all"]), 1)
            self.assertEqual(gitops.head_commit(checkout), previous_head)

    def test_declined_update_rolls_the_tree_back(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            url = _git_source(Path(tmp), "writer_repo", capabilities=("read", "write"))
            repo = Path(tmp) / "writer_repo"
            main(["plugin", "add", url, "--yes"])
            registry = Registry.load()
            old_payload = registry.plugins["writer_repo"]["payload_sha256"]
            old_commit = registry.source(registry.plugins["writer_repo"]["source"])[
                "last_commit"
            ]
            module_file = repo / "example_plugin.py"
            module_file.write_text(module_file.read_text() + "\n# v2\n")
            self._commit(repo)
            # No --yes: the approval declines, and nothing may land.
            with mock.patch("sys.stdin.isatty", return_value=False):
                self.assertEqual(main(["plugin", "update", "--all"]), 1)
            registry = Registry.load()
            source = registry.source(registry.plugins["writer_repo"]["source"])
            self.assertEqual(source["last_commit"], old_commit)
            clone_root = Path(source["path"])
            self.assertNotIn("# v2", (clone_root / "example_plugin.py").read_text())
            # Single-plugin sources install at the clone root itself.
            self.assertEqual(payload_hash(clone_root), old_payload)
            # The re-run re-gates from the same position instead of
            # printing "up to date": with --yes it completes.
            self.assertEqual(main(["plugin", "update", "--all", "--yes"]), 0)
            registry = Registry.load()
            source = registry.source(registry.plugins["writer_repo"]["source"])
            self.assertNotEqual(source["last_commit"], old_commit)
            self.assertEqual(len(Approvals.load().entries["writer_repo"]), 2)
            self.assertIn("# v2", (clone_root / "example_plugin.py").read_text())

    def test_floor_blocked_readonly_update_keeps_everything(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            url = _git_source(Path(tmp), "src_repo", host_floor=">=3.90.0")
            repo = Path(tmp) / "src_repo"
            main(["plugin", "add", url])
            old_commit = Registry.load().source("src_repo")["last_commit"]
            # v2 raises the calibrequarry floor past every host: the
            # read-only branch must floor-gate now too (issue #82).
            (repo / "cquarry-plugin.toml").write_text(
                _manifest_text("src_repo", host_floor=">=99.0.0")
            )
            self._commit(repo)
            self.assertEqual(main(["plugin", "update", "--all"]), 1)
            registry = Registry.load()
            self.assertEqual(registry.source("src_repo")["last_commit"], old_commit)
            # The CLONE rolled back: its on-disk manifest is v1's, and the
            # old payload still runs.
            clone_root = Path(registry.source("src_repo")["path"])
            self.assertIn(">=3.90.0", (clone_root / "cquarry-plugin.toml").read_text())
            # A scratch library bound explicitly: find_db must never be
            # consulted (CI has no Calibre library to find, and the verb
            # needs a bound database).
            scratch = build_scratch(self.home / "run-scratch")
            buffer = io.StringIO()
            with contextlib.redirect_stdout(buffer):
                self.assertEqual(
                    main(
                        [
                            "plugin",
                            "run",
                            "--library",
                            str(scratch),
                            "src_repo",
                            "hello",
                        ]
                    ),
                    0,
                )

    def test_clone_refuses_no_option_like_path(self) -> None:
        # The `--` in gitops.clone keeps a dash-leading local path from
        # parsing as a git option (issue #82's third finding).
        with tempfile.TemporaryDirectory() as tmp:
            weird = Path(tmp) / "-weird-repo"
            weird.mkdir()
            subprocess.run(
                ["git", "init", "-q", "-b", "main"],
                cwd=weird,
                check=True,
                capture_output=True,
            )
            (weird / "f").write_text("x\n")
            subprocess.run(
                ["git", "add", "-A"], cwd=weird, check=True, capture_output=True
            )
            subprocess.run(
                [
                    "git",
                    "-c",
                    "user.name=t",
                    "-c",
                    "user.email=t@t",
                    "commit",
                    "-qm",
                    "one",
                ],
                cwd=weird,
                check=True,
                capture_output=True,
            )
            dest = Path(tmp) / "dest"
            sha = gitops.clone(str(weird), dest)
            self.assertEqual(len(sha), 40)


class TestApplyRails(unittest.TestCase):
    """Issue #81: WriteGate.apply enforces the closed-Calibre guard and
    the mandatory out-of-tree backup; the backup directory is a required
    argument, not an optional nicety."""

    def test_missing_backup_dir_refuses_before_anything(self) -> None:
        from cquarry_cli.plugins.gates import _WRITE_GATE

        with self.assertRaises(PermissionError):
            _WRITE_GATE.apply("/tmp/nowhere.db", [], backup_dir=None)

    def test_a_blank_backup_dir_is_a_usage_error(self) -> None:
        # 5.13.2 (#434): "" and "   " used to fail in different ways.
        from cquarry_cli import writeops
        from cquarry_cli.plugins.gates import _WRITE_GATE

        for blank in ("", "   "):
            with self.subTest(blank=blank):
                with self.assertRaisesRegex(ValueError, "blank"):
                    _WRITE_GATE.apply("/tmp/nowhere.db", [], backup_dir=blank)
                with self.assertRaisesRegex(ValueError, "blank"):
                    _WRITE_GATE.apply_notes(
                        "/tmp/nowhere.db", writeops.NotesWriteOp(), backup_dir=blank
                    )

    def test_actions_from_a_generator_are_written(self) -> None:
        # 5.13.2 (#434): the check used the generator up, so nothing ran.
        from cquarry.db import CalibreDB

        from cquarry_cli.plugins.gates import _PLAN_GATE, _WRITE_GATE

        with tempfile.TemporaryDirectory() as tmp:
            db = str(build_scratch(Path(tmp) / "lib"))
            with CalibreDB(db) as library:
                ids = sorted(library.all_ids())
            with mock.patch("cquarry_cli.guards.calibre_running", return_value=False):
                code = _WRITE_GATE.apply(
                    db,
                    (_PLAN_GATE.plan_add_tags(bid, ["Generated"]) for bid in ids),
                    backup_dir=str(Path(tmp) / "bak"),
                    quiet=True,
                )
            self.assertEqual(code, 0)
            with CalibreDB(db) as library:
                self.assertEqual(sorted(library.search("tags:=Generated")), ids)


class TestVerifyRechecksThePayload(PluginHomeCase):
    """5.13.2 (#434): a plugin that edits itself while it is verified isn't
    approved."""

    def test_a_self_editing_plugin_is_refused(self) -> None:
        plugin = _write_plugin(
            self.home / "src", "echo", capabilities=("read", "write")
        )
        source = plugin / "example_plugin.py"
        source.write_text(
            source.read_text()
            + "\nfrom pathlib import Path as _P\n"
            + "_P(__file__).with_name('extra.txt').write_text('changed')\n"
        )
        err = io.StringIO()
        with redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            code = main(["plugin", "verify", str(plugin), "--yes"])
        self.assertEqual(code, 1)
        self.assertIn("changed during verification", err.getvalue())
        self.assertFalse(Approvals.load().approves("echo", payload_hash(plugin)))


class TestRedirects(unittest.TestCase):
    """5.13.2 (#447)."""

    def test_only_web_addresses_and_relative_ones_resolve(self) -> None:
        import urllib.error
        import urllib.request

        from cquarry_cli.httpfetch import _WebRedirectHandler

        handler = _WebRedirectHandler()
        request = urllib.request.Request("https://example.com/a/b")

        def follow(target):
            return handler.redirect_request(request, None, 302, "Found", {}, target)

        for target, expected in (
            ("/cdn/cover.jpg", "https://example.com/cdn/cover.jpg"),
            ("cover.jpg", "https://example.com/a/cover.jpg"),
            ("//cdn.example.com/x.jpg", "https://cdn.example.com/x.jpg"),
            ("http://example.org/y", "http://example.org/y"),
        ):
            self.assertEqual(follow(target).full_url, expected)
        for target in ("file:///etc/hostname", "ftp://example.com/x", "data:,x"):
            with self.assertRaises(urllib.error.URLError):
                follow(target)

    def test_calibre_running_refuses_before_the_backup(self) -> None:
        from unittest.mock import patch

        from cquarry_cli.plugins.gates import _WRITE_GATE

        with tempfile.TemporaryDirectory() as tmp:
            bak = Path(tmp) / "bak"
            with patch("cquarry_cli.guards.calibre_running", return_value=True):
                with self.assertRaises(PermissionError):
                    _WRITE_GATE.apply(
                        str(Path(tmp) / "library" / "metadata.db"),
                        [],
                        backup_dir=str(bak),
                    )
            # The refusal precedes the backup: no restore point was made.
            self.assertFalse(bak.exists())

    def test_apply_rails_run_in_order_and_write(self) -> None:
        from unittest.mock import patch

        from cquarry_cli.plugins.gates import PluginContext, _WRITE_GATE
        from cquarry_cli.plugins.scratch import build_scratch

        with tempfile.TemporaryDirectory() as tmp:
            scratch = build_scratch(Path(tmp) / "lib")
            bak = Path(tmp) / "bak"
            probe_calls: list[bool] = []

            def _probe() -> bool:
                probe_calls.append(True)
                return False

            ctx = PluginContext(
                plugin_name="p",
                capabilities=("read", "write"),
                db_path=str(scratch),
                dry_run=False,
                backup_dir=str(bak),
            )
            pair = ctx.write.plan_set_author_sort(1, "Author, Sorted")
            with patch("cquarry_cli.guards.calibre_running", _probe):
                self.assertEqual(
                    _WRITE_GATE.apply(str(scratch), [pair], backup_dir=str(bak)), 0
                )
            self.assertEqual(len(probe_calls), 1)
            self.assertTrue(any(bak.glob("metadata-*.db")))
            import sqlite3

            conn = sqlite3.connect(scratch)
            try:
                self.assertEqual(
                    conn.execute(
                        "SELECT author_sort FROM books WHERE id = 1"
                    ).fetchone()[0],
                    "Author, Sorted",
                )
            finally:
                conn.close()


class TestNetworkSeam(unittest.TestCase):
    """Issue #102 part 4 (+87's scheme half): the network property is the
    wired fetch seam, capability-gated and logged, and only http/https
    URLs pass it."""

    def _context(self, caps) -> object:
        from cquarry_cli.plugins.gates import PluginContext

        return PluginContext(plugin_name="n", capabilities=caps, dry_run=True)

    def test_shared_redirect_handler_uses_the_web_scheme_policy(self):
        import urllib.error
        import urllib.request

        from cquarry_cli.httpfetch import _WebRedirectHandler

        handler = _WebRedirectHandler()
        req = urllib.request.Request("https://example.invalid/original")
        allowed_url = "https://example.invalid/cover.jpg"
        redirected = handler.redirect_request(req, None, 302, "Found", {}, allowed_url)
        self.assertEqual(redirected.full_url, allowed_url)
        for scheme in ("ftp", "file"):
            with self.subTest(scheme=scheme):
                with self.assertRaisesRegex(urllib.error.URLError, "only http/https"):
                    handler.redirect_request(
                        req, None, 302, "Found", {}, f"{scheme}://example.invalid/book"
                    )

    def test_fetch_requires_the_capability(self) -> None:
        ctx = self._context(("read",))
        with self.assertRaises(PermissionError):
            ctx.network.fetch("https://example.invalid/x")

    def test_non_http_schemes_refuse_before_the_capability_check(self) -> None:
        from unittest.mock import patch

        ctx = self._context(("network",))
        with patch("cquarry_cli.httpfetch.open_http") as opener:
            for url in ("file:///etc/passwd", "ftp://example.invalid/x", "/no/scheme"):
                with self.assertRaises(PermissionError):
                    ctx.network.fetch(url)
        opener.assert_not_called()

    def test_http_fetch_logs_and_returns_the_body(self) -> None:
        from unittest.mock import MagicMock, patch

        ctx = self._context(("network",))
        resp = MagicMock()
        resp.__enter__.return_value.read.return_value = b"payload"
        with patch("cquarry_cli.httpfetch.open_http", return_value=resp) as opener:
            body = ctx.network.fetch("https://example.invalid/x")
        self.assertEqual(body, "payload")
        opener.assert_called_once()
        self.assertEqual(len(ctx.log_lines), 1)
        self.assertIn("[network]", ctx.log_lines[0])
        self.assertIn("https://example.invalid/x", ctx.log_lines[0])

    def test_byte_fetch_bounds_the_read_and_logs_the_request(self) -> None:
        from unittest.mock import MagicMock, patch

        ctx = self._context(("network",))
        response = MagicMock()
        body = response.__enter__.return_value
        body.read.return_value = b"\xffabcd"
        with patch("cquarry_cli.httpfetch.open_http", return_value=response) as opener:
            with self.assertRaisesRegex(ValueError, "4 bytes"):
                ctx.network.fetch_bytes(
                    "https://example.invalid/x", timeout=3, max_bytes=4
                )
        opener.assert_called_once_with(
            "https://example.invalid/x", timeout=3, internal_origin=False
        )
        body.read.assert_called_once_with(5)
        self.assertEqual(len(ctx.log_lines), 1)

    def test_byte_fetch_returns_original_bytes_without_network(self):
        ctx = self._context(("network",))
        response = mock.MagicMock()
        response.__enter__.return_value.read.return_value = b"\xff\x00"
        with (
            mock.patch(
                "socket.socket.connect",
                side_effect=AssertionError("unexpected network access"),
            ),
            mock.patch(
                "socket.create_connection",
                side_effect=AssertionError("unexpected network access"),
            ),
            mock.patch(
                "cquarry_cli.httpfetch.open_http", return_value=response
            ) as opener,
        ):
            payload = ctx.network.fetch_bytes(
                "https://example.invalid/book", timeout=4, max_bytes=2
            )
        opener.assert_called_once_with(
            "https://example.invalid/book", timeout=4, internal_origin=False
        )
        self.assertEqual(payload, b"\xff\x00")

    def test_byte_fetch_marks_an_internal_literal_origin(self):
        # #535: a chain the plugin started at an internal literal may
        # stay internal through redirects; the flag rides the call.
        ctx = self._context(("network",))
        response = mock.MagicMock()
        response.__enter__.return_value.read.return_value = b"ok"
        with mock.patch(
            "cquarry_cli.httpfetch.open_http", return_value=response
        ) as opener:
            payload = ctx.network.fetch_bytes(
                "http://127.0.0.1:8080/x", timeout=3, max_bytes=8
            )
        opener.assert_called_once_with(
            "http://127.0.0.1:8080/x", timeout=3, internal_origin=True
        )
        self.assertEqual(payload, b"ok")


class TestPortWriteActions(unittest.TestCase):
    def test_quiet_is_accepted_by_all_port_factories(self):
        from cquarry_cli.plugins.gates import PlanGate

        plan = PlanGate()
        for label, action in (
            plan.plan_replace_format(1, "EPUB", "example.epub", quiet=True),
            plan.plan_set_pages(1, 80, quiet=True),
            plan.plan_set_custom_series(1, "series_label", "Series", 1, quiet=True),
            plan.plan_create_series_book("Title", ["Author"], "Series", 2, quiet=True),
        ):
            self.assertTrue(label)
            self.assertTrue(callable(action))

    def test_planned_replacement_uses_the_scratch_library_and_backup(self) -> None:
        import errno
        from unittest.mock import patch

        from cquarry.write import WritableCalibreDB

        from cquarry_cli.plugins.gates import PluginContext

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            scratch = build_scratch(root / "library")
            source = root / "source.epub"
            source.write_bytes(b"original")
            with WritableCalibreDB(str(scratch)) as writer:
                book_id = writer.add_book(
                    "Format fixture", ["Example"], formats=[source]
                )
            updated = root / "updated.epub"
            updated.write_bytes(b"replacement")
            with PluginContext(
                plugin_name="modify_epub",
                capabilities=("read", "write"),
                db_path=str(scratch),
                dry_run=False,
            ) as context:
                target = context.format_paths(book_id)["EPUB"]
                action = context.plan.plan_replace_format(
                    book_id, "EPUB", updated, preserve_original=True
                )
                self.assertEqual(target.read_bytes(), b"original")
                with (
                    patch("cquarry_cli.guards.calibre_running", return_value=False),
                    patch(
                        "cquarry._write_books.os.link",
                        side_effect=OSError(
                            errno.EOPNOTSUPP,
                            "fixture filesystem does not support hard links",
                        ),
                    ),
                ):
                    result = context.write.apply(
                        str(scratch), [action], backup_dir=root / "backup"
                    )
                self.assertEqual(result, 0)
                self.assertEqual(target.read_bytes(), b"replacement")
                self.assertEqual(
                    target.with_suffix(".original_epub").read_bytes(), b"original"
                )
                self.assertTrue(list((root / "backup").rglob("*.db")))

    def test_pages_custom_indices_and_empty_books_use_the_write_gate(self) -> None:
        from unittest.mock import patch

        from cquarry.write import WritableCalibreDB

        from cquarry_cli.plugins.gates import PluginContext

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            scratch = build_scratch(root / "library")
            with WritableCalibreDB(str(scratch)) as writer:
                writer.create_custom_column(
                    "cycle", "Cycle", "series", is_multiple=False, editable=True
                )
            with PluginContext(
                plugin_name="ports",
                capabilities=("read", "write"),
                dry_run=False,
                db_path=str(scratch),
            ) as context:
                actions = [
                    context.plan.plan_set_pages(
                        1, 84, algorithm=3, format="EPUB", format_size=1024
                    ),
                    context.plan.plan_set_custom_series(1, "#cycle", "Cycling", 2.5),
                    context.plan.plan_create_series_book(
                        "Next in the cycle", ["Example"], "Cycling", 3
                    ),
                ]
                with patch("cquarry_cli.guards.calibre_running", return_value=False):
                    result = context.write.apply(
                        str(scratch), actions, backup_dir=root / "backup"
                    )
                self.assertEqual(result, 0)
                self.assertEqual(context.db.get_page_metadata(1)[1]["pages"], 84)
                self.assertEqual(context.db.field(1, "#cycle_index"), 2.5)
                (book,) = [
                    row
                    for row in context.db.get_all_books()
                    if row["title"] == "Next in the cycle"
                ]
                self.assertEqual(
                    (book["series"], book["series_index"]), ("Cycling", 3.0)
                )
                self.assertEqual(book["formats"], [])


class TestCreateBook(unittest.TestCase):
    """#510: one plan makes a standalone empty book with its metadata."""

    def setUp(self) -> None:
        from unittest.mock import patch

        from cquarry.write import WritableCalibreDB

        from cquarry_cli.plugins.gates import PluginContext

        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.db_path = build_scratch(self.root / "library")
        with WritableCalibreDB(str(self.db_path)) as writer:
            for label in ("shelf", "reading_status"):
                writer.create_custom_column(
                    label, label.title(), "text", is_multiple=False, editable=True
                )
        self.enterContext(
            patch("cquarry_cli.guards.calibre_running", return_value=False)
        )
        self.context = self.enterContext(
            PluginContext(
                plugin_name="import_list",
                capabilities=("read", "write"),
                dry_run=False,
                db_path=str(self.db_path),
            )
        )

    def apply(self, *actions) -> int:
        return self.context.write.apply(
            str(self.db_path), list(actions), backup_dir=self.root / "backup"
        )

    def titles(self) -> list[str]:
        from cquarry.db import CalibreDB

        with CalibreDB(str(self.db_path)) as db:
            return [book["title"] for book in db.get_all_books()]

    def test_the_book_and_its_metadata_land_together(self) -> None:
        label, action = self.context.plan.plan_create_book(
            "The Dispossessed",
            ["Ursula K. Le Guin"],
            pubdate="1974-05-01",
            tags=["Wanted"],
            identifiers={"isbn": "9780061054884"},
            columns={"#shelf": "List"},
        )
        self.assertEqual(label, "create 'The Dispossessed'")
        self.assertEqual(self.apply((label, action)), 0)
        (book,) = [
            b
            for b in self.context.db.get_all_books()
            if b["title"] == "The Dispossessed"
        ]
        self.assertEqual(book["authors"], ["Ursula K. Le Guin"])
        self.assertEqual(book["pubdate"][:10], "1974-05-01")
        self.assertEqual(book["tags"], ["Wanted"])
        self.assertEqual(book["identifiers"], {"isbn": "9780061054884"})
        self.assertEqual((book["series"], book["formats"]), (None, []))
        self.assertEqual(self.context.db.field(book["id"], "#shelf"), "List")
        self.assertTrue(list((self.root / "backup").rglob("*.db")))

    def test_a_failed_column_leaves_no_book(self) -> None:
        plan = self.context.plan
        self.assertNotEqual(
            self.apply(plan.plan_create_book("Half", ["A"], columns={"#nope": "x"})), 0
        )
        self.assertNotIn("Half", self.titles())

    def test_bad_input_is_refused_while_planning(self) -> None:
        plan = self.context.plan
        for args, extra, error in (
            (("", ["A"]), {}, ValueError),
            (("T", "One Author"), {}, TypeError),
            (("T", ["A"]), {"tags": "one, two"}, TypeError),
            *(
                (("T", ["A"]), {"columns": {label: "x"}}, ValueError)
                for label in ("#reading_status", "status", "date_read")
            ),
        ):
            with self.subTest(args=args, extra=extra), self.assertRaises(error):
                plan.plan_create_book(*args, **extra)

    def test_no_authors_makes_a_book_without_any(self) -> None:
        self.assertEqual(self.apply(self.context.plan.plan_create_book("Solo", [])), 0)
        with self.context.db as db:
            (book,) = [b for b in db.get_all_books() if b["title"] == "Solo"]
        self.assertEqual(book["authors"], [])

    def test_the_preview_says_it_cannot_show_a_new_book(self) -> None:
        from cquarry_cli.preview import preview_pass, run_action

        before = self.db_path.read_bytes()
        label, action = self.context.plan.plan_create_book("Later", ["A"])
        code, rows, payload = preview_pass(
            str(self.db_path), lambda handle: [run_action(handle, label, action)]
        )
        self.assertEqual(code, 0)
        self.assertEqual(
            [(r["verb"], r["status"]) for r in rows], [(label, "unsupported")]
        )
        self.assertEqual(payload["books"], {})
        self.assertEqual(self.db_path.read_bytes(), before)
        self.assertNotIn("Later", self.titles())


class TestContextLifecycle(unittest.TestCase):
    """Issue #81/#102 part 4: the read handle closes; library_dir exists."""

    def test_close_is_idempotent_and_reopens_lazily(self) -> None:
        from cquarry_cli.plugins.gates import PluginContext
        from cquarry_cli.plugins.scratch import build_scratch

        with tempfile.TemporaryDirectory() as tmp:
            scratch = build_scratch(Path(tmp) / "lib")
            ctx = PluginContext(
                plugin_name="c", capabilities=("read",), db_path=str(scratch)
            )
            _ = ctx.db
            self.assertIsNotNone(ctx._db)
            ctx.close()
            self.assertIsNone(ctx._db)
            ctx.close()
            _ = ctx.db
            self.assertIsNotNone(ctx._db)
            ctx.close()

    def test_library_dir_is_the_db_parent(self) -> None:
        from cquarry_cli.plugins.gates import PluginContext

        ctx = PluginContext(
            plugin_name="c", capabilities=("read",), db_path="/tmp/lib/metadata.db"
        )
        self.assertEqual(ctx.library_dir.name, "lib")

    def test_v4_context_cache_key_output_and_terminal_hooks(self):
        import sqlite3

        from cquarry_cli.output import OutputRefusedError
        from cquarry_cli.plugins.gates import PluginContext

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            scratch = build_scratch(root / "library")
            with contextlib.closing(sqlite3.connect(scratch)) as con, con:
                con.execute("UPDATE library_id SET uuid = 'fixture-library-uuid'")
            with (
                mock.patch.dict(
                    os.environ, {"CQUARRY_PLUGIN_HOME": str(root / "plugins")}
                ),
                PluginContext(
                    plugin_name="fixture", capabilities=("read",), db_path=str(scratch)
                ) as ctx,
            ):
                self.assertEqual(
                    ctx.cache_dir(), root / "plugins" / "plugin-cache" / "fixture"
                )
                self.assertTrue(ctx.cache_dir().is_dir())
                self.assertEqual(ctx.library_key(), "fixture-library-uuid")
                with self.assertRaises(OutputRefusedError), ctx.open_output(scratch):
                    self.fail("the database must never open as report output")
                with ctx.open_output(root / "report.txt") as (stream, _path):
                    stream.write("report")
                self.assertEqual((root / "report.txt").read_text(), "report")
                with mock.patch("cquarry_cli.style.progress_bar") as progress:
                    self.assertIs(
                        ctx.progress(2, "Verifying", quiet=True), progress.return_value
                    )
                    progress.assert_called_once_with(2, "Verifying", quiet=True)
                with (
                    mock.patch("vir_tui.tui_active", return_value=True),
                    mock.patch("vir_tui.tui_page") as pager,
                ):
                    ctx.page("Fixture", "Body")
                pager.assert_called_once_with("Fixture", "Body")

    def test_plan_guards_columns_and_removal_mode(self):
        from cquarry_cli.plugins.gates import _PLAN_GATE
        from cquarry_cli.writeops import FORBIDDEN_COLUMNS

        for label in FORBIDDEN_COLUMNS:
            with self.subTest(label=label):
                for factory, args in (
                    (_PLAN_GATE.plan_set_column, (1, label, "ignored")),
                    (_PLAN_GATE.plan_clear_column, (1, label)),
                    (_PLAN_GATE.plan_add_column_value, (1, label, "ignored")),
                ):
                    with self.assertRaisesRegex(ValueError, "banned"):
                        factory(*args)
        with self.assertRaisesRegex(ValueError, "trash"):
            _PLAN_GATE.plan_remove_book(1, delete_files="permanent")
        writer = mock.Mock()
        _label, trash = _PLAN_GATE.plan_remove_book(1, delete_files="trash", quiet=True)
        self.assertEqual(trash(writer)[0], 0)
        writer.remove_book.assert_called_once_with(1, delete_files="trash")
        with self.assertRaisesRegex(ValueError, "trash"):
            _PLAN_GATE.plan_remove_format(1, "EPUB", delete_files="permanent")
        _label, action = _PLAN_GATE.plan_remove_format(
            1, "EPUB", delete_files="trash", quiet=True
        )
        self.assertEqual(action(writer)[0], 0)
        writer.remove_format.assert_called_once_with(1, "EPUB", delete_files="trash")
        # The slice-E scoping forwards (issue #186): plan_remove_entity
        # carries restrict_to_book_ids like plan_rename_entity, and a
        # #label custom column is a valid entity kind at the gate.
        _label, scoped = _PLAN_GATE.plan_remove_entity(
            "tags", "Old", restrict_to_book_ids=[1, 2], quiet=True
        )
        self.assertEqual(scoped(writer)[0], 0)
        writer.remove_entity_everywhere.assert_called_once_with(
            "tags", "Old", restrict_to_book_ids=[1, 2]
        )
        _label, _renamed = _PLAN_GATE.plan_rename_entity(
            "#shelfx", "Old", "New", quiet=True
        )
        self.assertIn("#shelfx", _label)

    def test_plan_add_format_file_installs_and_trash_removes(self) -> None:
        """The slice-B gate factories (issue #186): a plan installs the
        real file through the WriteGate's rails, and the trash disposition
        lands the file in .caltrash; permanent is refused above."""
        self.enterContext(
            mock.patch("cquarry_cli.guards.calibre_running", return_value=False)
        )
        from cquarry_cli.plugins.gates import PluginContext, _WRITE_GATE
        from cquarry_cli.plugins.scratch import build_scratch

        with tempfile.TemporaryDirectory() as tmp:
            scratch = build_scratch(Path(tmp) / "lib")
            source = Path(tmp) / "src.epub"
            source.write_bytes(b"EPUB-PAYLOAD")
            ctx = PluginContext(
                plugin_name="p",
                capabilities=("read", "write"),
                db_path=str(scratch),
                dry_run=False,
            )
            install = ctx.write.plan_add_format_file(1, "EPUB", str(source))
            self.assertEqual(
                _WRITE_GATE.apply(
                    str(scratch), [install], backup_dir=str(Path(tmp) / "bak")
                ),
                0,
            )
            import sqlite3

            conn = sqlite3.connect(scratch)
            try:
                rows = conn.execute("SELECT format FROM data WHERE book = 1").fetchall()
            finally:
                conn.close()
            self.assertEqual([r[0] for r in rows], ["EPUB"])
            landed = list((Path(tmp) / "lib" / "Scratch One (1)").glob("*.epub"))
            self.assertEqual(len(landed), 1)

            remove = ctx.write.plan_remove_format(1, "EPUB", delete_files="trash")
            self.assertEqual(
                _WRITE_GATE.apply(
                    str(scratch), [remove], backup_dir=str(Path(tmp) / "bak2")
                ),
                0,
            )
            conn = sqlite3.connect(scratch)
            try:
                rows = conn.execute("SELECT format FROM data WHERE book = 1").fetchall()
            finally:
                conn.close()
            self.assertEqual(rows, [])
            trashed = list((Path(tmp) / "lib" / ".caltrash").rglob("*"))
            self.assertTrue(any(p.is_file() for p in trashed), trashed)

    def test_plan_setter_and_cover_factories_run_through_the_gate(self) -> None:
        """The slice-C gate factories (issue #186): tags/timestamp/
        series-index/cover-image/remove-cover all plan and apply through
        the WriteGate's rails."""
        self.enterContext(
            mock.patch("cquarry_cli.guards.calibre_running", return_value=False)
        )
        from cquarry_cli.plugins.gates import PluginContext, _WRITE_GATE
        from cquarry_cli.plugins.scratch import build_scratch

        with tempfile.TemporaryDirectory() as tmp:
            scratch = build_scratch(Path(tmp) / "lib")
            cover = Path(tmp) / "cover.jpg"
            cover.write_bytes(b"\xff\xd8\xff\xe0" + b"x" * 64)
            ctx = PluginContext(
                plugin_name="p",
                capabilities=("read", "write"),
                db_path=str(scratch),
                dry_run=False,
            )
            pairs = [
                ctx.write.plan_set_tags(1, ["fresh", "second"]),
                ctx.write.plan_set_timestamp(1, "2022-01-02"),
                ctx.write.plan_remove_cover(1),
            ]
            for label, _action in pairs:
                self.assertIsInstance(label, str)
            self.assertEqual(
                _WRITE_GATE.apply(
                    str(scratch), pairs, backup_dir=str(Path(tmp) / "bak")
                ),
                0,
            )
            import sqlite3

            conn = sqlite3.connect(scratch)
            try:
                tags = [
                    r[0]
                    for r in conn.execute(
                        "SELECT t.name FROM books_tags_link l JOIN tags t "
                        "ON t.id = l.tag WHERE l.book = 1 ORDER BY t.name"
                    ).fetchall()
                ]
                stamp = conn.execute(
                    "SELECT timestamp FROM books WHERE id = 1"
                ).fetchone()[0]
            finally:
                conn.close()
            self.assertEqual(tags, ["fresh", "second"])
            self.assertTrue(str(stamp).startswith("2022-01-02"))

            # The cover-image factory rides the same rails: the file's
            # bytes land as cover.jpg per the engine's naming law.
            pair = ctx.write.plan_set_cover_image(1, str(cover))
            self.assertEqual(
                _WRITE_GATE.apply(
                    str(scratch), [pair], backup_dir=str(Path(tmp) / "bak2")
                ),
                0,
            )
            landed = list((Path(tmp) / "lib" / "Scratch One (1)").glob("cover.*"))
            self.assertEqual(len(landed), 1)
            with open(landed[0], "rb") as f:
                self.assertTrue(f.read(4) == b"\xff\xd8\xff\xe0")

            # The bare index setter rides the same rails after a series
            # exists (one pass: assign the series, then index it).
            self.assertEqual(
                _WRITE_GATE.apply(
                    str(scratch),
                    [
                        ctx.write.plan_set_series(1, "Scratch Series"),
                        ctx.write.plan_set_series_index(1, 3),
                    ],
                    backup_dir=str(Path(tmp) / "bak3"),
                ),
                0,
            )
            conn = sqlite3.connect(scratch)
            try:
                index = conn.execute(
                    "SELECT series_index FROM books WHERE id = 1"
                ).fetchone()[0]
            finally:
                conn.close()
            self.assertEqual(index, 3.0)

    def test_sort_setter_factories_run_through_the_gate(self) -> None:
        self.enterContext(
            mock.patch("cquarry_cli.guards.calibre_running", return_value=False)
        )
        from cquarry_cli.plugins.gates import PluginContext, _WRITE_GATE
        from cquarry_cli.plugins.scratch import build_scratch

        with tempfile.TemporaryDirectory() as tmp:
            scratch = build_scratch(Path(tmp) / "lib")
            ctx = PluginContext(
                plugin_name="p",
                capabilities=("read", "write"),
                db_path=str(scratch),
                dry_run=False,
            )
            pairs = [
                ctx.write.plan_set_author_sort(1, "Sorted, Author"),
                ctx.write.plan_set_title_sort(1, "sorted title"),
            ]
            self.assertEqual(
                _WRITE_GATE.apply(
                    str(scratch), pairs, backup_dir=str(Path(tmp) / "bak")
                ),
                0,
            )
            import sqlite3

            conn = sqlite3.connect(scratch)
            try:
                row = conn.execute(
                    "SELECT author_sort, sort FROM books WHERE id = 1"
                ).fetchone()
            finally:
                conn.close()
            self.assertEqual(row[0], "Sorted, Author")
            self.assertEqual(row[1], "sorted title")


class TestPluginRunBackupRail(PluginHomeCase):
    """Issue #81's cmd_run half: --apply on a write-capable plugin
    requires --backup-dir at the host's own door, exit 2."""

    def test_cli_apply_checks_backup_and_probe_then_commits(self):
        from cquarry.db import CalibreDB
        from cquarry_cli.guards import CalibreProbeFailure

        plugin = _write_plugin(
            self.home / "sources", "fixture", capabilities=("read", "write")
        )
        (plugin / "example_plugin.py").write_text(
            "def register(context):\n"
            "    def change(ctx, argv):\n"
            "        if ctx.dry_run:\n"
            "            return 0\n"
            "        return ctx.write.apply(\n"
            "            ctx.db_path, [ctx.plan.plan_set_title(1, 'Changed')], backup_dir=ctx.backup_dir, quiet=True\n"
            "        )\n"
            "    return {'change': change}\n"
        )
        self.assertEqual(main(["plugin", "add", str(plugin), "--yes"]), 0)
        scratch = build_scratch(self.home / "library")
        backup = self.home / "backups"
        for backup_path, probe, expected in (
            (scratch.parent / "backups", False, 2),
            (backup, CalibreProbeFailure("fixture probe failed"), 1),
            (backup, False, 0),
        ):
            with (
                self.subTest(backup=backup_path, status=expected),
                mock.patch("cquarry_cli.guards.calibre_running", return_value=probe),
                contextlib.redirect_stderr(io.StringIO()) as err,
            ):
                code = main(
                    [
                        "plugin",
                        "run",
                        "--library",
                        str(scratch),
                        "--apply",
                        "--backup-dir",
                        str(backup_path),
                        "fixture",
                        "change",
                    ]
                )
                self.assertEqual(code, expected, err.getvalue())
                with CalibreDB(str(scratch)) as db:
                    self.assertEqual(
                        db.get_book(1)["title"],
                        "Changed" if expected == 0 else "Scratch One",
                    )
                self.assertEqual(
                    bool(list(backup.glob("metadata-*.db"))), expected == 0
                )

    def test_plugin_floor_and_io_errors_keep_status_and_logs(self):
        plugin = _write_plugin(self.home, "fixture")
        (plugin / "example_plugin.py").write_text(
            "import sqlite3\n"
            "from cquarry_cli.plugins.manifest import FloorError\n"
            "def register(context):\n"
            "    def check(ctx, argv):\n"
            "        ctx.log('fixture log')\n"
            "        error = {'floor': FloorError, 'io': OSError, 'db': sqlite3.DatabaseError}\n"
            "        raise error[argv[0]]('fixture failure')\n"
            "    return {'check': check}\n"
        )
        self.assertEqual(main(["plugin", "add", str(plugin)]), 0)
        scratch = build_scratch(self.home / "scratch")
        for failure in ("floor", "io", "db"):
            with (
                self.subTest(failure=failure),
                contextlib.redirect_stderr(io.StringIO()) as err,
            ):
                code = main(
                    [
                        "plugin",
                        "run",
                        "--library",
                        str(scratch),
                        "fixture",
                        "check",
                        failure,
                    ]
                )
            self.assertEqual(code, 1)
            self.assertIn("fixture log", err.getvalue())
            self.assertIn("fixture failure", err.getvalue())
            self.assertNotIn("Traceback", err.getvalue())

    def test_verify_prefers_installed_name_over_current_directory(self):
        installed = _write_plugin(self.home / "sources", "fixture", probes=["hello"])
        shadow = _write_plugin(self.home / "shadow", "fixture", probes=["missing"])
        self.assertEqual(main(["plugin", "add", str(installed)]), 0)
        with contextlib.chdir(shadow.parent):
            self.assertEqual(main(["plugin", "verify", "fixture"]), 0)
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(main(["plugin", "verify", "./fixture"]), 1)

    def test_apply_without_backup_dir_is_usage(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            url = _git_source(Path(tmp), "writer_repo", capabilities=("read", "write"))
            main(["plugin", "add", url, "--yes"])
            scratch = build_scratch(self.home / "s")
            self.assertEqual(
                main(
                    [
                        "plugin",
                        "run",
                        "--apply",
                        "--library",
                        str(scratch),
                        "writer_repo",
                        "hello",
                    ]
                ),
                2,
            )

    def test_dry_run_needs_no_backup_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            url = _git_source(Path(tmp), "writer_repo", capabilities=("read", "write"))
            main(["plugin", "add", url, "--yes"])
            scratch = build_scratch(self.home / "s")
            buffer = io.StringIO()
            with contextlib.redirect_stdout(buffer):
                self.assertEqual(
                    main(
                        [
                            "plugin",
                            "run",
                            "--library",
                            str(scratch),
                            "writer_repo",
                            "hello",
                        ]
                    ),
                    0,
                )

    def test_top_level_backup_dir_survives_the_subparser(self) -> None:
        # The --db clobber precedent: argparse copies subparser defaults
        # over the parent namespace, so a plain default=None on the
        # subparser's --backup-dir would eat a top-level set-mode
        # --backup-dir given before `plugin run` and false-refuse.
        with tempfile.TemporaryDirectory() as tmp:
            bak = str(Path(tmp) / "bak")
            parser = build_parser()
            args = parser.parse_args(
                ["--backup-dir", bak, "plugin", "run", "writer_repo"]
            )
            self.assertEqual(getattr(args, "backup_dir", None), bak)

    def test_top_level_apply_survives_the_plugin_run_subparser(self):
        # #109: the plugin-run subparser's --apply (store_true, default
        # False) clobbered the top-level set-mode --apply on the shared
        # namespace; SUPPRESS keeps the parent's value, and the verb's
        # read site tolerates the flag's absence.
        parser = build_parser()
        args = parser.parse_args(["--apply", "plugin", "run", "writer_repo"])
        self.assertTrue(getattr(args, "apply", False))
        # Without the top-level flag the parent's own default lands
        # (False), never the subparser's clobber.
        args2 = parser.parse_args(["plugin", "run", "writer_repo"])
        self.assertIs(getattr(args2, "apply", None), False)


if __name__ == "__main__":
    unittest.main()
