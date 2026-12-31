"""``cquarry run config``: which files, folders and settings are in use (#451).

It opens no library, uses no network and writes nothing. ``find_db`` saves the
first library it discovers and can ask for one, so this works through the same
places in the same order without calling it for them."""

from __future__ import annotations

import json
import os
import sys
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

from vir_tui import available_themes

from cquarry_cli import style
from cquarry_cli.db_ops_common import emit_verb_json

SCHEMA = "cquarry-config/1"


def _file(path: Path | str) -> dict:
    """A settings file and whether it can be used."""
    path = Path(path).expanduser().absolute()
    try:
        with path.open(encoding="utf-8") as stream:
            usable = isinstance(json.load(stream), dict)
        state = "ok" if usable else "invalid"
    except FileNotFoundError:
        state = "missing"
    except ValueError, RecursionError:
        state = "invalid"
    except OSError:
        state = "unreadable"
    return {"path": str(path), "state": state}


def _library(explicit: str | None) -> dict:
    """The library a command would open, and what decided it."""
    from cquarry.config import CONFIG_FILE, DEFAULT_DB_PATHS
    from cquarry.helpers import find_db

    def found(source: str, path: str, problem: str | None = None) -> dict:
        return {"path": path, "source": source, "problem": problem}

    if explicit:
        try:
            return found("--db", find_db(explicit))
        except OSError as e:
            return {"path": None, "source": "--db", "problem": str(e)}
    problem = None
    saved = None
    if _file(CONFIG_FILE)["state"] == "ok":
        saved = json.loads(Path(CONFIG_FILE).read_text(encoding="utf-8")).get("db_path")
    if isinstance(saved, str) and saved:
        try:
            return found("saved", find_db(saved))
        except OSError:
            problem = f"the saved library is missing: {saved}"
    for path in DEFAULT_DB_PATHS:
        if os.path.isfile(path):
            return found("default location", os.path.abspath(path), problem)
    return {
        "path": None,
        "source": None,
        "problem": problem or "no library is saved, and none is in the usual places",
    }


def _theme(flag: str | None) -> dict:
    wanted = os.environ.get("VIR_TUI_THEME", "")
    known = wanted in available_themes()
    source = "--theme" if flag else "VIR_TUI_THEME" if known else "default"
    return {
        "name": style.active_theme(),
        "source": source,
        "problem": f"VIR_TUI_THEME names no theme: {wanted}"
        if wanted and not known and not flag
        else None,
        "no_color": bool(os.environ.get("NO_COLOR")),
    }


def _editor() -> dict:
    for name in ("VISUAL", "EDITOR"):
        if value := os.environ.get(name, "").strip():
            return {"command": value, "source": name}
    return {"command": None, "source": None}


def _version(package: str) -> str | None:
    try:
        return version(package)
    except PackageNotFoundError:
        return None


def report(db: str | None, theme: str | None) -> dict:
    from cquarry.config import CONFIG_FILE, VERSION

    from cquarry_cli import __version__
    from cquarry_cli.plugins import store

    override = os.environ.get("CQUARRY_PLUGIN_HOME")
    return {
        "schema": SCHEMA,
        "versions": {
            "calibrequarry": __version__,
            "cquarry": VERSION,
            "vir-tui": _version("vir-tui"),
            "python": ".".join(map(str, sys.version_info[:3])),
        },
        "library": _library(db),
        "config": _file(CONFIG_FILE),
        "plugins": {
            "home": str(store.plugin_home().absolute()),
            "source": "CQUARRY_PLUGIN_HOME" if override else "default",
            "registry": _file(store.registry_path()),
            "approvals": _file(store.approvals_path()),
        },
        "theme": _theme(theme),
        "editor": _editor(),
    }


def run_config(args) -> int:
    found = report(getattr(args, "db", None), getattr(args, "theme", None))
    if getattr(args, "check_tools", False):
        from cquarry_cli.toolcheck import check_tools

        found["tools"] = check_tools()
    if getattr(args, "format", None) == "json":
        emit_verb_json(found)
        return 0
    library, plugins, theme = found["library"], found["plugins"], found["theme"]
    editor = found["editor"]

    def because(source: str | None) -> str:
        return f"  ({source})" if source else ""

    rows = [
        ("library", (library["path"] or "none") + because(library["source"])),
        ("", library["problem"]),
        ("settings", f"{found['config']['path']}  ({found['config']['state']})"),
        ("plugin folder", plugins["home"] + because(plugins["source"])),
        *(
            (f"plugin {name}", f"{plugins[name]['path']}  ({plugins[name]['state']})")
            for name in ("registry", "approvals")
        ),
        ("theme", theme["name"] + because(theme["source"])),
        ("", theme["problem"]),
        (
            "",
            "NO_COLOR is set, so nothing is colored"
            if theme["no_color"] and not getattr(args, "quiet", False)
            else None,
        ),
        ("editor", (editor["command"] or "none") + because(editor["source"])),
        ("versions", ", ".join(f"{k} {v}" for k, v in found["versions"].items() if v)),
    ]
    for label, text in rows:
        if text:
            print(f"{f'{label}:' if label else '':<18} {text}")
    if "tools" in found:
        from cquarry_cli.toolcheck import lines

        print("\n".join(lines(found["tools"])))
    return 0
