"""The verify-and-approve harness (Brandon's ruling, verbatim in the roadmap):

the engine runs a test run -- custom-written so the operator tests what
they want -- and asks approval before a writing plugin is added.
``plugin verify <name>`` runs the manifest's declared probes (and/or an
operator-supplied spec) in dry-run mode against a scratch library, renders
the report, and records the approval keyed by payload sha256; any payload,
version, or capability change re-gates. Read-only plugins install without
the prompt; write-capable ones cannot be added, updated, or re-enabled
without a recorded approval.
"""

from __future__ import annotations

import hashlib
import importlib
import importlib.machinery
import importlib.util
import json
import os
import shlex
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path
from types import ModuleType

from cquarry_cli.plugins.gates import PluginContext
from cquarry_cli.plugins.manifest import (
    FloorError,
    Manifest,
    ManifestError,
    check_floors,
    load_manifest,
)
from cquarry_cli.plugins.scratch import build_verification_library
from cquarry_cli.streams import feed


class _PluginSourceLoader(importlib.machinery.SourceFileLoader):
    def get_code(self, fullname):
        path = self.get_filename(fullname)
        return self.source_to_code(self.get_data(path), path)


class _PluginSourceFinder:
    """Load relative plugin imports from source, including inside a verb."""

    def find_spec(self, fullname, path=None, target=None):
        root_name, dot, _ = fullname.partition(".")
        if not dot or not root_name.startswith("cquarry_plugin_"):
            return None
        root = sys.modules.get(root_name)
        if not getattr(root, "__cquarry_plugin__", False):
            return None
        spec = importlib.machinery.PathFinder.find_spec(fullname, path, target)
        if spec is not None:
            if isinstance(spec.loader, importlib.machinery.SourcelessFileLoader):
                raise ImportError(f"plugin module {fullname} requires Python source")
            if isinstance(spec.loader, importlib.machinery.SourceFileLoader):
                spec.loader = _PluginSourceLoader(fullname, spec.loader.path)
        return spec


_PLUGIN_SOURCE_FINDER = _PluginSourceFinder()


def payload_hash(plugin_dir: Path) -> str:
    """Hash plugin files in path order so unchanged payloads keep approval.

    Git internals and Python bytecode in ``__pycache__/`` are excluded.
    Fetches can change the Git object database without changing the plugin,
    and the loader ignores bytecode. Other files in ``__pycache__/`` count
    because Python can import them (#499). The payload must use regular
    files and directories.
    """
    plugin_dir = Path(plugin_dir)
    if plugin_dir.is_symlink():
        raise ManifestError(f"plugin directory is a symbolic link: {plugin_dir}")
    digest = hashlib.sha256()
    for path in sorted(plugin_dir.rglob("*")):
        relative = path.relative_to(plugin_dir)
        if ".git" in relative.parts[:-1]:
            continue
        if path.is_symlink():
            raise ManifestError(f"plugin payload contains a symbolic link: {relative}")
        cached_bytecode = path.parent.name == "__pycache__" and path.suffix in (
            ".pyc",
            ".pyo",
        )
        if path.is_file() and relative.name != ".git" and not cached_bytecode:
            digest.update(relative.as_posix().encode("utf-8"))
            digest.update(b"\0")
            with path.open("rb") as stream:
                feed(stream, digest.update)
            digest.update(b"\0")
    return digest.hexdigest()


def load_plugin(manifest: Manifest, context: PluginContext):
    """Import the entry module from the plugin dir and call register(ctx).

    The plugin dir is scoped to its package; register() may return a dict of verb handlers ({name: callable(context, argv) -> int})
    or None. Import errors and register errors propagate -- verify surfaces
    them, install treats them as a refused load.
    """
    module_name, _, function_name = manifest.entry.partition(":")
    module_file = manifest.dir.joinpath(*module_name.split("."))
    if module_file.suffix != ".py":
        module_file = module_file.with_suffix(".py")
    if not module_file.is_file():
        raise ImportError(f"entry module file not found: {module_file}")
    # A unique per-plugin module name: two plugins may ship the same module
    # basename, and a stale sys.modules entry must never bind one plugin's
    # load to another's file (the cross-test ENOENT class).
    #
    dotted = "." in module_name
    # #317: manifest names may carry dots (load_manifest permits them),
    # but a dotted synthetic package name is not importable as a parent
    # anchor -- import_module("cquarry_plugin_my.plugin.sub") needs
    # "cquarry_plugin_my" in sys.modules. Slug the name dot-free.
    package_name = f"cquarry_plugin_{manifest.name.replace('.', '_')}"
    if not dotted:
        package_name += f"_{module_name}"

    def clear_package() -> None:
        for name in list(sys.modules):
            if name == package_name or name.startswith(package_name + "."):
                sys.modules.pop(name, None)

    clear_package()
    if _PLUGIN_SOURCE_FINDER not in sys.meta_path:
        sys.meta_path.insert(0, _PLUGIN_SOURCE_FINDER)
    try:
        qualified_name = package_name
        parent = None
        if dotted:
            # Use real parent packages for relative imports while keeping
            # the entry pinned to the manifest's declared Python file.
            package = ModuleType(package_name)
            package.__path__ = [str(manifest.dir)]
            package.__cquarry_plugin__ = True
            package.__package__ = package_name
            sys.modules[package_name] = package
            qualified_name = f"{package_name}.{module_name}"
            parent_name, _, child = qualified_name.rpartition(".")
            parent = importlib.import_module(parent_name)

        module = sys.modules.get(qualified_name)
        if module is None:
            # Flat entries keep their historic package-relative imports.
            spec = importlib.util.spec_from_file_location(
                qualified_name,
                module_file,
                loader=_PluginSourceLoader(qualified_name, str(module_file)),
                submodule_search_locations=None if dotted else [str(manifest.dir)],
            )
            if spec is None or spec.loader is None:
                raise ImportError(f"could not build a loader for {module_file}")
            module = importlib.util.module_from_spec(spec)
            if not dotted:
                module.__cquarry_plugin__ = True
            sys.modules[qualified_name] = module
            spec.loader.exec_module(module)
            if parent is not None:
                setattr(parent, child, module)
        elif (
            module.__file__ is None
            or Path(module.__file__).resolve() != module_file.resolve()
        ):
            # #317: compare resolved paths -- importlib's __file__ keeps
            # an unresolved spelling, so a symlinked CQUARRY_PLUGIN_HOME
            # (or /var/tmp -> /tmp) falsely failed this identity check.
            raise ImportError(
                f"entry did not resolve to the declared file: {module_file}"
            )

        register = getattr(module, function_name, None)
        if register is None:
            raise ImportError(
                f"entry function {function_name!r} not found in module {module_name!r}"
            )
        verbs = register(context)
    except BaseException:
        clear_package()
        raise
    return module, register, (verbs or {})


class VerifyReport:
    def __init__(self) -> None:
        self.lines: list[str] = []
        self.ok = True

    def good(self, line: str) -> None:
        self.lines.append(f"  ok: {line}")

    def bad(self, line: str) -> None:
        self.ok = False
        self.lines.append(f"  FAIL: {line}")

    def text(self, header: str) -> str:
        return "\n".join([header, *self.lines])


def _spec_probes(spec_path: Path | None) -> list[str]:
    """The operator's custom test spec: JSON {'probes': [argv, ...]}."""
    if spec_path is None:
        return []
    with spec_path.open(encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, dict):
        raise ValueError(f"{spec_path}: expected a JSON object")
    probes = data.get("probes", [])
    if not isinstance(probes, list) or any(not isinstance(p, str) for p in probes):
        raise ValueError(f"{spec_path}: 'probes' must be a list of argv strings")
    return probes


@contextmanager
def _scratch_plugin_home(path: Path):
    key = "CQUARRY_PLUGIN_HOME"
    original = os.environ.get(key)
    os.environ[key] = str(path.absolute())
    try:
        yield
    finally:
        if original is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = original


def run_probe(
    probe: str, manifest: Manifest, scratch_db: Path
) -> tuple[int, list[str]]:
    """One probe = one full dry-run of ``plugin run <name> <argv...>``.

    Fresh scratch library, fresh context, fresh module namespace each probe:
    a probe cannot leave state behind for the next one.
    """
    from cquarry_cli.plugins import verbs

    argv = shlex.split(probe)
    with (
        _scratch_plugin_home(scratch_db.parent / "plugin-home"),
        PluginContext(
            plugin_name=manifest.name,
            capabilities=manifest.capabilities_of(argv),
            db_path=str(scratch_db),
            dry_run=True,
        ) as context,
    ):
        try:
            code = verbs.run_plugin_verb(manifest, context, argv)
        except SystemExit as exit_signal:
            if exit_signal.code is None:
                code = 0
            elif isinstance(exit_signal.code, int):
                code = int(exit_signal.code)
            else:
                context.log(str(exit_signal.code))
                code = 1
        return code, context.log_lines


def verify(
    plugin_dir: Path,
    *,
    spec_path: Path | None = None,
    scratch_root: Path | None = None,
) -> tuple[VerifyReport, Manifest | None, str]:
    """The full verify pass; returns (report, manifest|None if loadable, payload hash).

    Stages: payload hash, manifest structure, floor gates, load + register,
    then every probe (manifest-declared plus operator-supplied) against a
    fresh scratch library. A refused stage stops the pass fail-closed.
    """
    from cquarry_cli.plugins.manifest import MANIFEST_NAME

    report = VerifyReport()
    manifest_path = Path(plugin_dir) / MANIFEST_NAME
    try:
        digest = payload_hash(Path(plugin_dir))
    except (ManifestError, OSError) as e:
        report.bad(f"payload refuses to hash: {e}")
        return report, None, ""
    try:
        manifest = load_manifest(manifest_path)
    except Exception as e:
        report.bad(f"manifest refuses to load: {e}")
        return report, None, digest
    report.good(
        f"manifest valid: {manifest.name} {manifest.version}, "
        f"capabilities {'/'.join(manifest.capabilities)}"
    )
    try:
        check_floors(manifest)
    except FloorError as e:
        report.bad(str(e))
        return report, manifest, digest
    report.good(
        f"floors satisfied: engine {manifest.requires_cquarry}, "
        f"host {manifest.requires_calibrequarry}"
    )
    try:
        probes = [*manifest.probes, *_spec_probes(spec_path)]
    except (OSError, ValueError) as e:
        report.bad(f"invalid verify spec: {e}")
        return report, manifest, digest
    if scratch_root is not None:
        scratch_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(
        dir=scratch_root, prefix="cquarry-verify-"
    ) as directory:
        try:
            with (
                _scratch_plugin_home(Path(directory) / "register-home"),
                PluginContext(
                    plugin_name=manifest.name,
                    capabilities=manifest.capabilities,
                    db_path=None,
                    dry_run=True,
                ) as context,
            ):
                _module, _register, verbs = load_plugin(manifest, context)
        except (Exception, SystemExit) as e:
            report.bad(f"load/register refused: {e}")
            return report, manifest, digest
        report.good(
            "load + register ok"
            + (f" ({len(verbs)} verb(s): {', '.join(sorted(verbs))})" if verbs else "")
        )
        if manifest.verbs and manifest.verbs.keys() != verbs.keys():
            wrong = ", ".join(sorted(manifest.verbs.keys() ^ verbs.keys()))
            report.bad(
                "the manifest's [verbs] and the registered verbs differ: " + wrong
            )
            return report, manifest, digest
        if not probes:
            report.good("no probes declared; the load pass is the whole test")
            return report, manifest, digest
        for index, probe in enumerate(probes, 1):
            try:
                scratch_db = build_verification_library(
                    Path(directory) / f"library-{index}"
                )
                code, log_lines = run_probe(probe, manifest, scratch_db)
            except Exception as e:
                report.bad(f"probe {probe!r} raised: {e}")
                continue
            if code == 0:
                report.good(
                    f"probe {probe!r} exited 0"
                    + (f" ({len(log_lines)} log lines)" if log_lines else "")
                )
            else:
                detail = f": {log_lines[-1]}" if log_lines else ""
                report.bad(f"probe {probe!r} exited {code}{detail}")
    return report, manifest, digest
