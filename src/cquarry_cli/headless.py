"""Headless Calibre-automation run verbs (no library required).

Extracted from ``integrate.py`` (#103): ``customize``, ``debug-tools``,
and ``device`` (plus dispatching ``news`` to :mod:`cquarry_cli.news`).
None of these opens ``metadata.db``; ``dispatch_run`` routes them before
any database resolution. Mutating actions respect the house dry-run
default and closed-Calibre guard.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

from cquarry_cli.guards import preflight_write_rails

_CUSTOMIZE_ACTIONS = (
    "list-plugins",
    "add-plugin",
    "remove-plugin",
    "enable-plugin",
    "disable-plugin",
)


def run_customize(args, *, calibre_probe: Callable[[], bool] | None = None) -> int:
    """`run customize`: calibre-customize, the headless plugin surface (the
    motivating case: installing the Bindery Repair plugin zip without the
    GUI). --list-plugins reads; the four mutators are dry-run by default
    and take the closed-Calibre guard at --apply, because a live GUI keeps
    its plugin state in memory and writes its config on exit."""
    chosen = [
        action
        for action, value in (
            ("list-plugins", getattr(args, "list_plugins", False)),
            ("add-plugin", getattr(args, "add_plugin", None)),
            ("remove-plugin", getattr(args, "remove_plugin", None)),
            ("enable-plugin", getattr(args, "enable_plugin", None)),
            ("disable-plugin", getattr(args, "disable_plugin", None)),
        )
        if value
    ]
    if not chosen:
        print(
            "ERROR: run customize needs one of --list-plugins, --add-plugin "
            "ZIP, --remove-plugin NAME, --enable-plugin NAME, "
            "--disable-plugin NAME.",
            file=sys.stderr,
        )
        return 2
    if len(chosen) > 1:
        print(
            f"ERROR: run customize takes exactly one action, got: "
            f"{', '.join('--' + c for c in chosen)}.",
            file=sys.stderr,
        )
        return 2
    action = chosen[0]
    apply = bool(getattr(args, "apply", False))

    from cquarry_cli.db_ops_common import emit_verb_json, verb_format

    as_json = verb_format(args) is not None
    quiet = bool(getattr(args, "quiet", False))
    if action == "list-plugins":
        if not shutil.which("calibre-customize"):
            print("ERROR: calibre-customize is not on PATH.", file=sys.stderr)
            return 2
        proc = subprocess.run(
            ["calibre-customize", "-l"],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=300,
        )
        if proc.returncode != 0:
            print(
                f"ERROR: calibre-customize -l failed: {proc.stderr[:300]}",
                file=sys.stderr,
            )
            return 1
        # the listing is calibre's own format: JSON wraps it verbatim
        if as_json:
            emit_verb_json({"verb": "list-plugins", "output": proc.stdout.strip()})
        else:
            print(proc.stdout.strip())
        return 0

    value = {
        "add-plugin": getattr(args, "add_plugin", None),
        "remove-plugin": getattr(args, "remove_plugin", None),
        "enable-plugin": getattr(args, "enable_plugin", None),
        "disable-plugin": getattr(args, "disable_plugin", None),
    }[action]
    flag = {
        "add-plugin": "-a",
        "remove-plugin": "-r",
        "enable-plugin": "--enable-plugin",
        "disable-plugin": "--disable-plugin",
    }[action]
    if action == "add-plugin":
        zip_path = Path(value).expanduser()
        if not zip_path.is_file():
            print(f"ERROR: --add-plugin zip not found: {zip_path}", file=sys.stderr)
            return 2
        value = str(zip_path)
    verb = {
        "add-plugin": "install",
        "remove-plugin": "remove",
        "enable-plugin": "enable",
        "disable-plugin": "disable",
    }[action]
    if not apply:
        if as_json:
            emit_verb_json(
                {"plan": {"verb": f"customize-{verb}", "target": str(value)}}
            )
        elif not quiet:
            print(f"customize plan: {verb} {value} (calibre-customize {flag})")
            print(
                "Dry run: nothing executed. --apply runs it (Calibre closed: a "
                "live GUI keeps its plugin state in memory and writes its "
                "config on exit)."
            )
        return 0
    rc, _ = preflight_write_rails(
        None,
        require_backup=False,
        check_calibre=True,
        calibre_probe=calibre_probe,
        context_label="--apply",
    )
    if rc:
        return rc
    if not shutil.which("calibre-customize"):
        print("ERROR: calibre-customize is not on PATH.", file=sys.stderr)
        return 2
    proc = subprocess.run(
        ["calibre-customize", flag, str(value)],
        capture_output=True,
        text=True,
        errors="replace",
        timeout=600,
    )
    if proc.returncode != 0:
        print(
            f"ERROR: calibre-customize {flag} failed: {proc.stderr[:300]}",
            file=sys.stderr,
        )
        return 1
    past = {"install": "installed"}.get(verb, f"{verb}d")
    if as_json:
        emit_verb_json(
            {
                "verb": f"customize-{verb}",
                "target": str(value),
                "output": proc.stdout.strip(),
            }
        )
    elif not quiet:
        print(proc.stdout.strip() or f"{past.capitalize()}: {value}")
    return 0


_DEBUG_TOOLS = (
    "explode",
    "implode",
    "diff",
    "kepubify",
    "un-kepubify",
    "inspect-mobi",
)


def run_debug_tools(args, *, calibre_probe: Callable[[], bool] | None = None) -> int:
    """`run debug-tools`: the curated calibre-debug subset (explode, implode,
    diff, kepubify, un-kepubify, inspect-mobi). The -e/--exec-file surface
    stays out on purpose: arbitrary code execution is not a verb. The file
    mutators are dry-run by default with the closed-Calibre guard at
    --apply; explode/kepubify/un-kepubify create new files (originals
    untouched) and implode's source dir is the content of record, so no
    --backup-dir is demanded (the trash precedent for verb-owned backup
    rules). diff and inspect-mobi are reads and run immediately."""
    actions = {
        "explode": getattr(args, "explode", None),
        "implode": getattr(args, "implode", None),
        "diff": getattr(args, "diff", None),
        "kepubify": getattr(args, "kepubify", None),
        "un-kepubify": getattr(args, "un_kepubify", None),
        "inspect-mobi": getattr(args, "inspect_mobi", None),
    }
    chosen = [name for name, value in actions.items() if value]
    if not chosen:
        print(
            "ERROR: run debug-tools needs exactly one of --explode FILE DIR, "
            "--implode DIR FILE, --diff OLD NEW, --kepubify FILE, "
            "--un-kepubify FILE, --inspect-mobi FILE.",
            file=sys.stderr,
        )
        return 2
    if len(chosen) > 1:
        print(
            "ERROR: run debug-tools takes exactly one action, got: "
            f"{', '.join('--' + c for c in chosen)}.",
            file=sys.stderr,
        )
        return 2
    action = chosen[0]
    targets = [str(Path(path).expanduser().absolute()) for path in actions[action]]
    apply = bool(getattr(args, "apply", False))
    mutating = action in ("explode", "implode", "kepubify", "un-kepubify")

    # Existence checks at the plan door: a typo'd INPUT path is a usage
    # error however the verb is run. explode's DIR and implode's FILE are
    # OUTPUTS upstream creates on demand, so only the input side of each
    # is checked.
    checked = targets[:1] if action in ("explode", "implode") else targets
    for path in checked:
        if not Path(path).exists():
            print(f"ERROR: {action}: no such path: {path}", file=sys.stderr)
            return 2
    cmd = ["calibre-debug"]
    if action == "explode":
        cmd += ["--explode-book", targets[0], targets[1]]
    elif action == "implode":
        cmd += ["--implode-book", targets[0], targets[1]]
    elif action == "diff":
        cmd += ["--diff", targets[0], targets[1]]
    elif action == "kepubify":
        cmd += ["--kepubify", *targets]
    elif action == "un-kepubify":
        cmd += ["--un-kepubify", *targets]
    else:
        cmd += ["--inspect-mobi", *targets]

    from cquarry_cli.db_ops_common import emit_verb_json, verb_format

    as_json = verb_format(args) is not None
    quiet = bool(getattr(args, "quiet", False))
    if mutating and not apply:
        if as_json:
            emit_verb_json({"plan": {"verb": f"debug-{action}", "command": cmd}})
        elif not quiet:
            print(f"debug-tools plan: {' '.join(cmd)}")
            print(
                "Dry run: nothing executed. --apply runs it (Calibre closed "
                "when the targets live in the library)."
            )
        return 0
    if mutating:
        rc, _ = preflight_write_rails(
            None,
            require_backup=False,
            check_calibre=True,
            calibre_probe=calibre_probe,
            context_label="--apply",
        )
        if rc:
            return rc
    if not shutil.which("calibre-debug"):
        print("ERROR: calibre-debug is not on PATH.", file=sys.stderr)
        return 2
    proc = subprocess.run(
        cmd, capture_output=True, text=True, errors="replace", timeout=1800
    )
    if proc.returncode != 0:
        print(
            f"ERROR: calibre-debug {action} failed: {proc.stderr[:300]}",
            file=sys.stderr,
        )
        return 1
    if as_json:
        emit_verb_json({"verb": f"debug-{action}", "output": proc.stdout.strip()})
    elif proc.stdout.strip() and not (quiet and mutating):
        print(proc.stdout.strip())
    elif not quiet:
        print(f"calibre-debug {action} completed.")
    return 0


#: The ebook-device USBMS subset: (flag, write?) -- reads execute
#: immediately, writes are dry-run by default. MTP and the wireless
#: Calibre-Companion stack stay out of parity by roadmap decision.
_DEVICE_ACTIONS = (
    ("device_ls", False),
    ("device_df", False),
    ("device_books", False),
    ("device_cat", False),
    ("device_mkdir", True),
    ("device_cp", True),
    ("device_rm", True),
    ("device_touch", True),
)


def run_device(args) -> int:
    """`run device`: the ebook-device USBMS subset (ls/df/books/cat/mkdir/
    cp/rm/touch). No library, no database, and therefore no closed-Calibre
    guard: the guard protects metadata.db and this verb never opens it.
    Reads execute immediately; the writes are dry-run by default."""
    chosen = []
    for dest, writes in _DEVICE_ACTIONS:
        value = getattr(args, dest, None)
        if value is not None and value is not False:
            chosen.append((dest, writes))
    if not chosen:
        print(
            "ERROR: run device needs exactly one of --device-ls PATH, "
            "--device-df, --device-books, --device-cat PATH, --device-mkdir "
            "PATH, --device-cp SRC DST, --device-rm PATH, --device-touch PATH.",
            file=sys.stderr,
        )
        return 2
    if len(chosen) > 1:
        print(
            f"ERROR: run device takes exactly one action, got {len(chosen)}.",
            file=sys.stderr,
        )
        return 2
    dest, writes = chosen[0]
    value = getattr(args, dest)
    targets = list(value) if isinstance(value, (list, tuple)) else []
    # #315: spell a leading-dash operand as an absolute path so
    # ebook-device parses it as a file, never as its own options (the
    # dry-run plan prints the effective operands). Remote device paths
    # (/mnt, carda:) never start with a dash, so a dash-leading target
    # is by definition a local path.
    from cquarry_cli.intake.common import file_operand

    targets = [file_operand(t) for t in targets]
    command = dest.removeprefix("device_")
    apply = bool(getattr(args, "apply", False))

    from cquarry_cli.db_ops_common import emit_verb_json, verb_format

    as_json = verb_format(args) is not None
    quiet = bool(getattr(args, "quiet", False))
    if writes and not apply:
        if as_json:
            emit_verb_json({"plan": {"verb": f"device-{command}", "targets": targets}})
        elif not quiet:
            print(f"device plan: ebook-device {command} {' '.join(targets)}")
            print(
                "Dry run: nothing executed. --apply runs it against the connected device."
            )
        return 0
    if not shutil.which("ebook-device"):
        print("ERROR: ebook-device is not on PATH.", file=sys.stderr)
        return 2
    proc = subprocess.run(
        ["ebook-device", command, *targets],
        capture_output=True,
        text=True,
        errors="replace",
        timeout=1800,
    )
    if proc.returncode != 0:
        print(
            f"ERROR: ebook-device {command} failed: "
            f"{(proc.stderr or proc.stdout).strip()[:300]}",
            file=sys.stderr,
        )
        return 1
    if as_json:
        emit_verb_json({"verb": f"device-{command}", "output": proc.stdout.strip()})
        return 0
    if quiet and writes:
        return 0
    if proc.stdout.strip():
        print(proc.stdout.strip())
    elif proc.stderr.strip():
        print(proc.stderr.strip())
    elif not quiet:
        print(f"ebook-device {command} completed.")
    return 0


def dispatch_headless(args) -> int:
    """The no-library run verbs: routed by dispatch_run before any database
    resolution, because none of them opens one. customize, debug-tools,
    device, and news."""
    if args.phase == "customize":
        return run_customize(args)
    if args.phase == "debug-tools":
        return run_debug_tools(args)
    if args.phase == "news":
        from cquarry_cli.news import run_news

        return run_news(args)
    return run_device(args)
