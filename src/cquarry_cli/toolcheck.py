"""``run config --check-tools``: which optional tools work here (#526)."""

from __future__ import annotations

import re
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from importlib.metadata import PackageNotFoundError, version
from importlib.util import find_spec
from typing import NamedTuple

from cquarry_cli.modes.epub_quality import _PLAN_FLOOR
from cquarry_cli.run_phases.phase1 import _BINDERY_MIN_VERSION

#: Calibre's tools start an interpreter, so a cold start takes seconds.
TIMEOUT = 20


class Tool(NamedTuple):
    name: str
    probe: tuple[str, ...]
    used_by: tuple[str, ...]
    minimum: tuple[int, ...] | None = None
    #: The DjVuLibre tools have no version option. Their help ends with this
    #: code, and only their own banner counts beside it.
    exit: int = 0
    banner: str = ""


_VERSION = ("--version",)
TOOLS = (
    Tool(
        "calibredb",
        _VERSION,
        ("run flush", "run export --update-metadata", "run catalog-epub")
        + ("run fts-index", "reconcile --apply"),
    ),
    Tool("ebook-convert", _VERSION, ("run convert", "run news")),
    Tool("ebook-polish", _VERSION, ("run polish",)),
    Tool(
        "ebook-meta",
        _VERSION,
        ("run phase1", "run cover-source", "stamp", "screen", "reconcile"),
    ),
    Tool("fetch-ebook-metadata", _VERSION, ("run backfill", "run phase2")),
    Tool("calibre-customize", _VERSION, ("run customize",)),
    Tool("calibre-debug", _VERSION, ("run debug-tools", "run notes")),
    Tool("ebook-device", _VERSION, ("run device",)),
    Tool(
        "bindery",
        _VERSION,
        ("run phase1", "run phase2", "run phase3", "--epub-quality")
        + (f"--epub-quality-plan ({'.'.join(map(str, _PLAN_FLOOR))} or newer)",),
        _BINDERY_MIN_VERSION,
    ),
    Tool(
        "qpdf",
        _VERSION,
        ("check pdf", "check pdf-pair", "stamp pdf", "audit drm")
        + ("reconcile --repair-pdf",),
    ),
    Tool("exiftool", ("-ver",), ("stamp pdf", "reconcile")),
    Tool("pdfinfo", ("-v",), ("stamp evidence",)),
    Tool("pdffonts", ("-v",), ("check pdf",)),
    Tool("pdfimages", ("-v",), ("check pdf",)),
    Tool(
        "pdftotext",
        ("-v",),
        ("check pdf", "check pdf-pair", "stamp evidence", "run cover-source"),
    ),
    Tool("pdftoppm", ("-v",), ("check pdf-pair", "run cover-source")),
    Tool("djvused", ("--help",), ("check pdf", "reconcile"), None, 10, "DjVuLibre-"),
    Tool("ddjvu", ("--help",), ("run cover-source",), None, 1, "DjVuLibre-"),
)


def _row(name, status, used_by, *, path=None, found=None, minimum=None, problem=None):
    return {
        "name": name,
        "status": status,
        "path": path,
        "version": found,
        "minimum": ".".join(map(str, minimum)) if minimum else None,
        "used_by": list(used_by),
        "problem": problem,
    }


def _check(tool: Tool) -> dict:
    path = shutil.which(tool.name)
    if path is None:
        return _row(tool.name, "missing", tool.used_by, minimum=tool.minimum)

    def row(status, found=None, problem=None):
        return _row(
            *(tool.name, status, tool.used_by),
            path=path,
            found=found,
            minimum=tool.minimum,
            problem=problem,
        )

    try:
        done = subprocess.run(
            [path, *tool.probe],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=TIMEOUT,
            check=False,
            stdin=subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired:
        return row("error", problem=f"no answer within {TIMEOUT} seconds")
    except OSError as e:
        return row("error", problem=f"could not run: {e.strerror or e}")
    if done.returncode != tool.exit:
        return row("error", problem=f"exited {done.returncode}")
    shown = f"{done.stdout}\n{done.stderr}"
    found = re.search(rf"{re.escape(tool.banner)}(\d+(?:\.\d+)+)", shown)
    if found is None:
        return row("error", problem="printed no version")
    number = found[1]
    if tool.minimum and tuple(map(int, number.split("."))) < tool.minimum:
        return row("outdated", number)
    return row("ok", number)


def _pillow() -> dict:
    """A dependency, but a broken install only costs the covers."""
    used_by = ("covers on book cards",)
    try:
        number = version("Pillow")
        spec = find_spec("PIL")
    except PackageNotFoundError:
        number = spec = None
    if spec is None:
        return _row("Pillow", "missing", used_by)
    return _row("Pillow", "ok", used_by, path=spec.origin, found=number)


def check_tools() -> list[dict]:
    """One row per tool. It opens no library and uses no network."""
    with ThreadPoolExecutor(max_workers=4) as pool:
        return [*pool.map(_check, TOOLS), _pillow()]


def lines(tools: list[dict]) -> list[str]:
    shown = ["", "optional tools:"]
    for tool in tools:
        status = tool["status"]
        if status == "outdated":
            status += f", needs {tool['minimum']}"
        state = " ".join(filter(None, (tool["version"], f"({status})")))
        shown.append(f"  {tool['name']:<21} {state}  {tool['path'] or ''}".rstrip())
        if tool["problem"]:
            shown.append(f"  {'':<21} {tool['problem']}")
        shown.append(f"  {'':<21} for {', '.join(tool['used_by'])}")
    return shown
