"""The plugin verb family: add, list, install, remove, update, verify, run.

Exit contract (helpcli.TOPIC_DETAILS["plugin"]): 0 clean; 1 a refused gate
(an unapproved write plugin, a floor block, a failed verify or probe, a dead
source); 2 usage. Every mutation is reported line by line; the approvals
ledger and the registry are the durable records.
"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import sys
from contextlib import ExitStack
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path

from cquarry_cli.plugins import gitops
from cquarry_cli.plugins.discovery import Source, discover
from cquarry_cli.plugins.gates import PluginContext
from cquarry_cli.plugins.harness import load_plugin, payload_hash, verify
from cquarry_cli.plugins.manifest import (
    MANIFEST_NAME,
    FloorError,
    Manifest,
    ManifestError,
    check_floors,
    load_manifest,
)
from cquarry_cli.plugins.store import Approvals, Registry, StoreError, cache_root

_NO_PLUGIN_SOURCES = (
    "no plugin sources registered (cquarry plugin add <git-url-or-path>)"
)


def _err(message: str) -> None:
    print(f"ERROR: {message}", file=sys.stderr)


def _usage(message: str) -> int:
    _err(message)
    return 2


def _confirm(question: str, yes: bool) -> tuple[bool, str]:
    """The interactive approval; non-interactive runs must pass --yes."""
    if yes:
        return True, ""
    if not sys.stdin.isatty():
        return False, (
            "non-interactive input: review the report above and re-run with "
            "--yes to record the approval"
        )
    try:
        answer = input(f"{question} [y/N] ").strip().lower()
    except EOFError:
        return False, "approval input ended"
    return answer in ("y", "yes"), ""


def _registry_payload(
    manifest: Manifest, digest: str, source_slug: str, plugin_dir: Path
) -> dict:
    from datetime import datetime, timezone

    return {
        "source": source_slug,
        "dir": str(plugin_dir),
        "version": manifest.version,
        "api_version": manifest.api_version,
        "capabilities": list(manifest.capabilities),
        "payload_sha256": digest,
        "installed": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }


def _stage_install(
    registry: Registry,
    approvals: Approvals,
    source_slug: str,
    manifest: Manifest,
    plugin_dir: Path,
    *,
    yes: bool,
) -> tuple[int, str]:
    """Stage a registry entry and any new approval after the gates pass."""
    try:
        check_floors(manifest)
    except FloorError as e:
        return 1, f"BLOCKED: {e}"
    digest = payload_hash(plugin_dir)
    if manifest.writes and not approvals.approves(manifest.name, digest):
        report, _manifest, verified_digest = verify(plugin_dir)
        print(
            report.text(f"verify: {manifest.name} (write-capable; the approval gate)")
        )
        if not report.ok:
            return 1, f"refused: verify failed for {manifest.name}"
        if verified_digest != digest:
            return 1, f"refused: {manifest.name} changed during verification"
        ok, reason = _confirm(
            f"approve {manifest.name} {manifest.version} (payload {digest[:12]})?", yes
        )
        if not ok:
            return 1, f"not approved: {manifest.name} stays uninstalled ({reason})"
        approvals.record(
            manifest.name, manifest.version, list(manifest.capabilities), digest
        )
    registry.plugins[manifest.name] = _registry_payload(
        manifest, digest, source_slug, plugin_dir
    )
    return 0, f"installed {manifest.name} {manifest.version} (payload {digest[:12]})"


def _gate_and_install(
    registry: Registry,
    approvals: Approvals,
    source_slug: str,
    manifest: Manifest,
    plugin_dir: Path,
    *,
    yes: bool,
) -> tuple[int, str]:
    previous = approvals.active(manifest.name)
    code, message = _stage_install(
        registry, approvals, source_slug, manifest, plugin_dir, yes=yes
    )
    if code == 0:
        if previous is not approvals.active(manifest.name):
            approvals.save()
        registry.save()
    return code, message


def _installed_names(registry: Registry, slug: str) -> set[str]:
    return {name for name, row in registry.plugins.items() if row["source"] == slug}


def _removed_plugins(
    registry: Registry, installed: set[str], source: Source | None
) -> set[str]:
    if source is not None:
        return installed - set(source.names)
    return {
        name
        for name in installed
        if not (Path(registry.plugins[name]["dir"]) / MANIFEST_NAME).is_file()
    }


def _missing_plugins_message(slug: str, names: set[str]) -> str:
    missing = ", ".join(sorted(names))
    return (
        f"{slug}: installed plugins missing upstream: {missing}. "
        "Remove their registry entries explicitly before retrying."
    )


def _save_source_refresh(
    registry: Registry, approvals: Approvals, previous_approvals: dict
) -> None:
    changed = approvals.entries != previous_approvals
    if changed:
        approvals.save()
    try:
        registry.save()
    except OSError:
        if changed:
            Approvals(previous_approvals).save()
        raise


def cmd_add(args) -> int:
    target = args.url
    registry = Registry.load()
    approvals = Approvals.load()
    local_root = Path(target).expanduser()
    is_local = local_root.is_dir()
    kind = "local" if is_local else "git"
    url = str(local_root.resolve()) if is_local else target
    known = registry.source_for_url(url)
    try:
        slug = known["slug"] if known else gitops.slug_for(url)
    except ValueError as e:
        return _usage(f"invalid source: {e}")
    if known is None and registry.source(slug) is not None:
        return _usage(f"source name {slug!r} belongs to a different source")
    if known and not args.force:
        print(f"source {slug} already registered; --force re-discovers")
        return 0
    commit = ""
    # #317: a --force refresh of a LOCAL source runs the same
    # removed-plugin detection and atomic save as a git source; the old
    # `and not is_local` left local refreshes silently skipping both.
    refreshing = known is not None
    installed = _installed_names(registry, slug) if refreshing else set()
    with ExitStack() as cleanup:
        if is_local:
            root = Path(url)
        else:
            root = _source_cache_path(slug)
            if root is None:
                return _usage(f"invalid cache directory for source {slug!r}")
            if root.exists():
                if not args.force:
                    return _usage(
                        f"cache dir {root} already exists; --force re-discovers it"
                    )
                try:
                    same_origin = gitops.origin_url(root) == url
                except gitops.GitError:
                    same_origin = False
                if not same_origin:
                    return _usage(f"cache dir {root} belongs to a different source")
                previous_head = gitops.head_commit(root)
                cleanup.callback(gitops.reset_to, root, previous_head)
                commit = gitops.sync(root)
            else:
                cleanup.callback(_discard_clone, root)
                commit = gitops.clone(url, root)
        try:
            source: Source = discover(root)
        except Exception as e:
            missing = _removed_plugins(registry, installed, None)
            if missing:
                _err(_missing_plugins_message(slug, missing))
                return 1
            return _usage(f"source discovery failed for {slug}: {e}")
        missing = _removed_plugins(registry, installed, source)
        if missing:
            _err(_missing_plugins_message(slug, missing))
            return 1
        wanted = set(args.plugin) if args.plugin and not args.no_install else None
        if wanted is not None:
            unknown = wanted - set(source.names)
            if unknown:
                return _usage(
                    f"--plugin names not in source {slug}: {', '.join(sorted(unknown))}"
                )
        entry = known or registry.add_source(slug, url, kind, str(root))
        entry.update(url=url, kind=kind, path=str(root), last_commit=commit)
        if refreshing:
            previous_approvals = deepcopy(approvals.entries)
            messages = []
            for manifest in source.plugins:
                selected = not args.no_install and (
                    wanted is None or manifest.name in wanted
                )
                if not selected and manifest.name not in installed:
                    continue
                code, message = _stage_install(
                    registry, approvals, slug, manifest, manifest.dir, yes=args.yes
                )
                if code:
                    print(message)
                    return code
                messages.append(message)
            _save_source_refresh(registry, approvals, previous_approvals)
        else:
            registry.save()
        cleanup.pop_all()

    shape = "multi-plugin" if source.shape == "multi" else "single-plugin"
    print(f"source {slug} ({shape}): {len(source.plugins)} plugin(s)")
    for manifest in source.plugins:
        print(
            f"  {manifest.name} {manifest.version} "
            f"[{'/'.join(manifest.capabilities)}] {manifest.description}"
        )
    if refreshing:
        for message in messages:
            print(message)
        return 0
    if args.no_install:
        print(f"registered {slug}; install with: cquarry plugin install <name>")
        return 0
    exit_code = 0
    for manifest in source.plugins:
        if wanted is not None and manifest.name not in wanted:
            continue
        code, message = _gate_and_install(
            registry, approvals, slug, manifest, manifest.dir, yes=args.yes
        )
        print(message)
        exit_code = max(exit_code, code)
    return exit_code


def _discard_clone(root: Path) -> None:
    try:
        shutil.rmtree(root)
    except FileNotFoundError:
        pass


@dataclass
class Installed:
    """One installed plugin as it is on disk now."""

    name: str
    entry: dict
    approval: dict | None
    manifest: Manifest | None = None
    payload: str | None = None
    re_gated: bool = False
    floor_error: str | None = None
    error: str | None = None

    @property
    def state(self) -> str:
        """Why it can't run or write, or that it can."""
        if self.error is not None:
            return "unreadable"
        if self.floor_error is not None:
            return "blocked"
        if self.re_gated:
            return "needs approval"
        return "approved" if self.manifest.writes or self.approval else "ready"


def installed_plugins(registry: Registry | None = None) -> list[Installed]:
    """Every installed plugin with its approval and floor state. Reads the
    manifests; loads no plugin code."""
    registry = registry or Registry.load()
    approvals = Approvals.load()
    found = []
    for name, entry in sorted(registry.plugins.items()):
        row = Installed(name, entry, approvals.active(name))
        found.append(row)
        try:
            plugin_dir = Path(entry["dir"])
            row.manifest = load_manifest(plugin_dir / MANIFEST_NAME)
            row.payload = payload_hash(plugin_dir)
        except (KeyError, TypeError, ManifestError, OSError) as e:
            row.error = str(e)
            continue
        row.re_gated = row.manifest.writes and not approvals.approves(name, row.payload)
        try:
            check_floors(row.manifest)
        except FloorError as exc:
            row.floor_error = str(exc)
    return found


def cmd_list(args) -> int:
    from cquarry_cli.operations import plugin_operations

    registry = Registry.load()
    if args.format not in (None, "json"):
        return _usage("plugin list supports --format json only")
    as_json = args.format == "json"
    payload = {"sources": registry.sources, "plugins": {}}
    if not as_json:
        if not registry.sources and not registry.plugins:
            print(_NO_PLUGIN_SOURCES)
            return 0
        for source in registry.sources:
            commit = (source.get("last_commit") or "")[:12] or "-"
            state = f"{source['kind']} source, last synced {commit}"
            print(f"source {source['slug']}: {source['url']} ({state})")
    failed = False
    for row in installed_plugins(registry):
        name = row.name
        if row.error is not None:
            _err(f"{name}: could not read installed plugin: {row.error}")
            if as_json:
                payload["plugins"][name] = {
                    **row.entry,
                    "approval": row.approval,
                    "error": row.error,
                }
            failed = True
            continue
        if as_json:
            described, reason = plugin_operations(row)
            payload["plugins"][name] = {
                **row.entry,
                "operations": described,
                "operations_unavailable": reason,
                "approval": row.approval,
                "live_payload_sha256": row.payload,
                "re_gated": row.re_gated,
                "floor_error": row.floor_error,
            }
            continue
        manifest = row.manifest
        bits = [
            f"plugin {name} {manifest.version} [{'/'.join(manifest.capabilities)}]",
            f"from {row.entry['source']}",
            f"payload {row.payload[:12]}",
        ]
        if row.re_gated:
            bits.append(
                "RE-GATED (payload changed; cquarry plugin verify " + name + ")"
            )
        elif manifest.writes or row.approval:
            bits.append("approved")
        bits.append(
            "floors ok" if row.floor_error is None else f"BLOCKED: {row.floor_error}"
        )
        print("  " + " | ".join(bits))
    if as_json:
        print(json.dumps(payload, indent=2, sort_keys=True))
    return 1 if failed else 0


def record_approval(manifest: Manifest, digest: str) -> None:
    """Approve exactly this payload for writing."""
    approvals = Approvals.load()
    approvals.record(
        manifest.name, manifest.version, list(manifest.capabilities), digest
    )
    approvals.save()


def _find_source_plugin(registry: Registry, name: str) -> tuple[str, Manifest] | None:
    for source in registry.sources:
        try:
            discovered = discover(Path(source["path"]))
        except Exception:
            continue
        for manifest in discovered.plugins:
            if manifest.name == name:
                return source["slug"], manifest
    return None


def _source_cache_path(slug: str) -> Path | None:
    cache = cache_root().resolve()
    candidate = cache / slug
    if candidate.is_symlink() or candidate.resolve().parent != cache:
        return None
    return candidate


def cmd_install(args) -> int:
    registry = Registry.load()
    approvals = Approvals.load()
    if args.name in registry.plugins:
        return _usage(f"{args.name} is already installed")
    found = _find_source_plugin(registry, args.name)
    if found is None:
        return _usage(
            f"{args.name} is not provided by any registered source "
            "(cquarry plugin add <git-url-or-path> first)"
        )
    slug, manifest = found
    code, message = _gate_and_install(
        registry, approvals, slug, manifest, manifest.dir, yes=args.yes
    )
    print(message)
    return code


def cmd_remove(args) -> int:
    if args.name is not None and args.source is not None:
        return _usage("remove accepts either a plugin name or --source")
    registry = Registry.load()
    if args.source:
        entry = registry.source(args.source) or registry.source_for_url(args.source)
        if entry is None:
            entry = registry.source_for_url(
                str(Path(args.source).expanduser().resolve())
            )
        if entry is None:
            return _usage(f"unknown source: {args.source}")
        slug = entry["slug"]
        clone = None
        if entry["kind"] == "git":
            candidate = _source_cache_path(slug)
            if (
                candidate is not None
                and candidate.is_dir()
                and Path(entry["path"]).resolve() == candidate
            ):
                try:
                    if gitops.origin_url(candidate) == entry["url"]:
                        clone = candidate
                except gitops.GitError as e:
                    _err(f"could not identify the cached clone at {candidate}: {e}")
        dropped = registry.drop_source(slug)
        registry.save()
        if clone is not None:
            _discard_clone(clone)
        print(f"removed source {slug} and {dropped} plugin(s) it provided")
        return 0
    if args.name is None:
        return _usage("remove wants a plugin name, or --source <url-or-slug>")
    if args.name not in registry.plugins:
        return _usage(f"{args.name} is not installed")
    slug = registry.plugins[args.name]["source"]
    del registry.plugins[args.name]
    registry.save()
    print(
        f"removed {args.name} (its approvals entry stays as history; source {slug} keeps)"
    )
    return 0


def cmd_update(args) -> int:
    if args.all and args.names:
        return _usage("update accepts either plugin names or --all")
    registry = Registry.load()
    approvals = Approvals.load()
    if args.all:
        if not registry.sources:
            print(_NO_PLUGIN_SOURCES)
            return 0
        slugs = [s["slug"] for s in registry.sources]
    elif args.names:
        slugs = []
        for name in args.names:
            if name not in registry.plugins:
                return _usage(f"{name} is not installed")
            slugs.append(registry.plugins[name]["source"])
    else:
        return _usage("update wants plugin names or --all")
    exit_code = 0
    failures: list[str] = []

    def rollback(slug: str, root: Path, commit: str) -> None:
        try:
            gitops.reset_to(root, commit)
        except gitops.GitError as e:
            failures.append(f"{slug}: could not restore the previous checkout: {e}")

    for slug in dict.fromkeys(slugs):
        source = registry.source(slug)
        if source is None:
            failures.append(f"{slug}: source vanished from the registry")
            exit_code = 1
            continue
        root = Path(source["path"])
        if source["kind"] == "local":
            print(f"source {slug}: local source; nothing to fetch")
            continue
        try:
            old_commit = gitops.head_commit(root)
        except gitops.GitError as e:
            failures.append(f"{slug}: {e}")
            exit_code = 1
            continue
        with ExitStack() as restore:
            restore.callback(rollback, slug, root, old_commit)
            try:
                new_commit = gitops.sync(root)
            except gitops.GitError as e:
                failures.append(f"{slug}: {e}")
                exit_code = 1
                continue
            # The tree now holds the NEW code. Every gate runs BEFORE the
            # registry records anything, and a source with any failed gate
            # rolls its tree back whole, so "the old payload stays installed"
            # stays true and a later re-run re-gates from the same position
            # (issue #82: the sync used to land and last_commit used to
            # advance before the gates, stranding declined write plugins at
            # a false "up to date").
            installed_names = _installed_names(registry, slug)
            try:
                discovered = discover(root)
            except Exception as e:
                missing = _removed_plugins(registry, installed_names, None)
                failures.append(
                    _missing_plugins_message(slug, missing)
                    if missing
                    else f"{slug}: discovery failed after fetch: {e}"
                )
                exit_code = 1
                continue
            missing = _removed_plugins(registry, installed_names, discovered)
            if missing:
                failures.append(_missing_plugins_message(slug, missing))
                exit_code = 1
                continue
            updates: list[tuple[Manifest, str]] = []
            declined = False
            for manifest in discovered.plugins:
                if manifest.name not in installed_names:
                    print(
                        f"source {slug}: {manifest.name} {manifest.version} is available "
                        f"(cquarry plugin install {manifest.name})"
                    )
                    continue
                old = registry.plugins[manifest.name]
                try:
                    live = payload_hash(manifest.dir)
                except (ManifestError, OSError) as e:
                    failures.append(f"{manifest.name}: {e}")
                    exit_code = 1
                    declined = True
                    continue
                if live == old.get("payload_sha256"):
                    print(f"plugin {manifest.name}: unchanged")
                    continue
                # Floors gate BOTH branches (issue #82: a changed read-only
                # payload used to skip them entirely).
                try:
                    check_floors(manifest)
                except FloorError as e:
                    failures.append(f"{manifest.name}: {e}")
                    exit_code = 1
                    declined = True
                    continue
                if not manifest.writes:
                    updates.append((manifest, live))
                    continue
                report, _, verified_digest = verify(manifest.dir)
                print(report.text(f"verify: {manifest.name} (changed; write-capable)"))
                if not report.ok:
                    failures.append(f"{manifest.name}: verify failed")
                    exit_code = 1
                    declined = True
                    continue
                if verified_digest != live:
                    failures.append(
                        f"{manifest.name}: payload changed during verification"
                    )
                    exit_code = 1
                    declined = True
                    continue
                ok, reason = _confirm(
                    f"approve {manifest.name} {manifest.version} (payload {live[:12]})?",
                    args.yes,
                )
                if not ok:
                    failures.append(f"{manifest.name}: not approved ({reason})")
                    exit_code = 1
                    declined = True
                    continue
                updates.append((manifest, live))
            if declined:
                # Nothing records: the tree goes back to the old payload and
                # last_commit stays, so the registry never describes files
                # that are not on disk and a later `plugin update --yes`
                # re-gates from the same position instead of printing
                # "up to date".
                for held_back, _live in updates:
                    failures.append(
                        f"{held_back.name}: held back with its source (a sibling "
                        "plugin's gate failed; resolve it and re-run update)"
                    )
                continue
            if not updates and new_commit == source.get("last_commit"):
                print(f"source {slug}: up to date ({new_commit[:12]})")
                restore.pop_all()
                continue
            previous_approvals = deepcopy(approvals.entries)
            for manifest, live in updates:
                if manifest.writes:
                    approvals.record(
                        manifest.name,
                        manifest.version,
                        list(manifest.capabilities),
                        live,
                    )
                # The whole record refreshes (version, api_version,
                # capabilities, dir), not just the hash: the registry row must
                # describe the payload that is on disk.
                registry.plugins[manifest.name] = _registry_payload(
                    manifest, live, slug, manifest.dir
                )
            # Advancing the recorded commit is safe here: no gate failed, and
            # installed payloads are either unchanged (their files at the old
            # commit hash the same) or freshly gated against the tree that
            # now holds the new commit.
            source["last_commit"] = new_commit
            _save_source_refresh(registry, approvals, previous_approvals)
            restore.pop_all()
            for manifest, _live in updates:
                tail = " (re-approved)" if manifest.writes else ""
                print(f"plugin {manifest.name}: updated to {manifest.version}{tail}")
    if failures:
        for failure in failures:
            _err(failure)
        return 1
    return exit_code


def _resolve_plugin(name: str, registry: Registry) -> Path | None:
    if name in registry.plugins:
        return Path(registry.plugins[name]["dir"])
    found = _find_source_plugin(registry, name)
    return found[1].dir if found else None


def cmd_verify(args) -> int:
    registry = Registry.load()
    raw = Path(args.name).expanduser()
    explicit_path = args.name.startswith((".", "~")) or any(
        separator in args.name for separator in (os.sep, os.altsep) if separator
    )
    plugin_dir = None if explicit_path else _resolve_plugin(args.name, registry)
    if plugin_dir is None and raw.is_dir():
        plugin_dir = raw.resolve()
    if plugin_dir is None:
        return _usage(
            f"{args.name} is neither installed nor provided by a registered source"
        )
    spec_path = Path(args.spec).expanduser() if args.spec else None
    if spec_path is not None and not spec_path.is_file():
        return _usage(f"--spec file not found: {spec_path}")
    report, manifest, digest = verify(plugin_dir, spec_path=spec_path)
    print(report.text(f"verify: {args.name}"))
    if not report.ok or manifest is None:
        for line in report.lines:
            if line.startswith("  FAIL: "):
                _err(line.removeprefix("  FAIL: "))
        return 1
    if manifest.writes:
        if payload_hash(plugin_dir) != digest:
            _err(f"{manifest.name} changed during verification; not approved")
            return 1
        active_ok = Approvals.load().approves(manifest.name, digest)
        if active_ok:
            print(f"approval already recorded for payload {digest[:12]}")
            return 0
        ok, reason = _confirm(
            f"approve {manifest.name} {manifest.version} (payload {digest[:12]})?",
            args.yes,
        )
        if not ok:
            print(f"not approved ({reason})")
            return 1
        record_approval(manifest, digest)
        print(f"approved {manifest.name} (payload {digest[:12]})")
    return 0


def run_plugin_verb(manifest: Manifest, context: PluginContext, argv: list[str]) -> int:
    """Load the plugin, pick the verb, run it; the probe and cmd_run seam."""
    _module, _register, verbs = load_plugin(manifest, context)
    if not argv:
        if verbs:
            print(f"verbs for {manifest.name}: {', '.join(sorted(verbs))}")
            return 0
        _err(f"{manifest.name} registers no verbs")
        return 2
    verb, tail = argv[0], argv[1:]
    handler = verbs.get(verb)
    if handler is None:
        _err(
            f"unknown verb {verb!r} for {manifest.name}; verbs: {', '.join(sorted(verbs))}"
        )
        return 2
    code = handler(context, tail)
    return int(code) if code is not None else 0


def cmd_run(args) -> int:
    library = getattr(args, "library", None)
    db = getattr(args, "db", None)
    if library is not None and db is not None:
        return _usage("plugin run accepts either --db or --library")
    registry = Registry.load()
    name = args.plugin_name
    installed = registry.plugins.get(name)
    if installed is None:
        return _usage(f"{name} is not installed; run cquarry plugin install {name}")
    plugin_dir = Path(installed["dir"])
    digest = payload_hash(plugin_dir)
    manifest = load_manifest(plugin_dir / MANIFEST_NAME)
    try:
        check_floors(manifest)
    except FloorError as e:
        _err(str(e))
        return 1
    approvals = Approvals.load()
    approved = not manifest.writes or approvals.approves(manifest.name, digest)
    if getattr(args, "apply", False) and manifest.writes and not approved:
        _err(
            f"{manifest.name}'s payload {digest[:12]} is not the approved one; "
            "cquarry plugin verify <name> re-gates it"
        )
        return 1
    from cquarry.helpers import find_db

    named = library or db
    try:
        # A library directory resolves to its metadata.db (#356).
        db_path = find_db(named)
    except FileNotFoundError as e:
        # #317: a missing library is a usage problem, not the exit 1 that
        # dispatch_plugin gives other OSErrors. A bare run only lists the
        # plugin's verbs, so it doesn't need the named library to exist.
        if not named or args.plugin_args:
            _err(
                str(e)
                if named
                else "no calibre library found (cquarry --db PATH to name one)"
            )
            return 2
        db_path = named
    backup_dir = getattr(args, "backup_dir", None)
    if getattr(args, "apply", False) and manifest.writes and not backup_dir:
        # Argument validation before any probe, the setwrite order.
        return _usage(
            "--apply on a write-capable plugin requires --backup-dir "
            "(the mandatory out-of-tree backup rail)"
        )
    with PluginContext(
        plugin_name=manifest.name,
        capabilities=manifest.capabilities_of(args.plugin_args),
        db_path=str(db_path),
        dry_run=not getattr(args, "apply", False),
        backup_dir=str(backup_dir) if backup_dir else None,
    ) as context:
        try:
            return run_plugin_verb(manifest, context, args.plugin_args)
        except (FloorError, PermissionError) as e:
            _err(str(e))
            return 1
        except ValueError as e:
            _err(str(e))
            return 2
        finally:
            for line in context.log_lines:
                print(line, file=sys.stderr)


def dispatch_plugin(args) -> int:
    handler = {
        "add": cmd_add,
        "list": cmd_list,
        "install": cmd_install,
        "remove": cmd_remove,
        "update": cmd_update,
        "verify": cmd_verify,
        "run": cmd_run,
    }[args.plugin_command]
    try:
        return handler(args)
    except (gitops.GitError, ManifestError, StoreError, OSError, sqlite3.Error) as e:
        _err(str(e))
        return 1
