"""The acquisition run verbs: ``cquarry run phase1|phase2|phase3``.

Phase 17 (roadmap): Brandon's three-phase acquisition pathway as commands
a user or an AI agent can run, surfacing judgment calls as structured
manifest decisions instead of re-reading prose. The manifest
(``acquisition-manifest/1``, :mod:`cquarry_cli.manifest`) is the hand-off;
the installed intake commands and ``bindery run`` provide the checks.
The 2026-09-06 decisions are encoded here:

- phase 1 is READ-ONLY against ``metadata.db`` and dry against book files
  unless ``--stamp`` (PDF stamping), ``--apply-lossy`` (bindery's gated
  content repairs), or ``--quarantine`` (moving true DRM hits aside) are
  passed; all three are file-side consents.
- phase 2 refuses to start unless the manifest is signed (the signature is
  the standing lossy consent for exactly the files the report listed),
  ``decisions_needed`` is empty, and Calibre is closed; it backs
  ``metadata.db`` up first (``--backup-dir``, outside the library) and
  commits the whole import as ONE ``batch()``. ``#source`` is stamped from
  manifest provenance and verified in-batch (a stamp that writes no state
  rolls the batch back), ``#audience`` unconditionally, tags and rating are
  cleared on the imported ids only. A file the library already has is
  refused and flagged, never imported twice. Metadata downloads run after
  the DB pass; a failure or ambiguity is a decision, never a guess.
- phase 3 consumes the manifest, curates via prompts on a TTY or an
  ``--answer-file``, commits its fixes as ONE ``batch()``, then drives
  ``bindery run phase3`` and ``cquarry reconcile`` and re-validates
  to 0 errors before emitting the prose batch record.

Intake commands run in-process. External tools such as Bindery and
Calibre run as subprocesses.

The phase bodies live under :mod:`cquarry_cli.run_phases` (issue #153).
This module stays the import and patch surface: every historical
``cquarry_cli.run`` name still resolves here (module ``__getattr__``),
and the moved code references the names tests patch -- ``run._run``,
``run.capture``, ``run._bindery_phase1``, and friends -- through this
namespace at call time, so ``mock.patch("cquarry_cli.run.<name>")``
keeps intercepting.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from cquarry_cli import writeops
from cquarry_cli.manifest import DEFAULT_AUDIENCE

#: This module's own namespace, for the call-time seam lookups in
#: dispatch_run: the phase functions resolve through the module dict
#: (and __getattr__ when unbound), so a test patch on
#: ``cquarry_cli.run.run_phase1`` intercepts exactly as it did before
#: the #153 split.
_THIS_MODULE = sys.modules[__name__]

#: The library NON-NEGOTIABLES columns (single source of truth in writeops).
_BANNED_ANSWER_FIELDS = writeops.FORBIDDEN_COLUMNS


def _run(
    cmd: list[str],
    *,
    cwd: str | None = None,
    timeout: int = 600,
    stream: bool = False,
) -> subprocess.CompletedProcess:
    # stream=True lets the child write straight through to the caller's
    # stdout/stderr (issue #544: a captured 10-15 minute bindery sweep left
    # the run log at zero bytes and every progress watcher blind). The
    # child's stdout/stderr are None on a streamed run, so callers that
    # quote them must read `or ""`.
    if stream:
        return subprocess.run(
            cmd, text=True, errors="replace", timeout=timeout, cwd=cwd
        )
    return subprocess.run(
        cmd, capture_output=True, text=True, errors="replace", timeout=timeout, cwd=cwd
    )


INTEGRATE_PHASES = (
    "convert",
    "polish",
    "cover",
    "cover-source",
    "export",
    "merge",
    "flush",
    "backfill",
    "trash",
    "backup-metadata",
    "restore-database",
    "create-library",
    "clone",
    "fts-index",
    "catalog-epub",
    "catalog-bibtex",
    "data-files",
)


def dispatch_run(args) -> int:
    """The `cquarry run` subcommand dispatch (the acquisition phases and
    the Phase 19 C integration verbs)."""
    from cquarry_cli.cli import find_db

    # --restrict scopes the read surface only (spec 3.4); the run verbs
    # take explicit targets. main() dispatches `run` before the
    # read-surface refusal gate, so `--restrict EXPR run ...` used to
    # silently ignore the modifier entirely.
    if getattr(args, "restrict", None):
        print(
            "ERROR: --restrict scopes read modes only; the run verbs "
            "take explicit targets (--ids/--search).",
            file=sys.stderr,
        )
        return 2

    try:
        if args.phase in ("customize", "debug-tools", "device", "news"):
            # The no-library verbs route before any database resolution.
            from cquarry_cli.headless import dispatch_headless

            return dispatch_headless(args)

        if args.phase in INTEGRATE_PHASES:
            from cquarry_cli.integrate import dispatch_integrate

            return dispatch_integrate(args)
    except subprocess.TimeoutExpired as e:
        executable = e.cmd[0] if isinstance(e.cmd, (list, tuple)) and e.cmd else e.cmd
        tool = Path(executable).name if isinstance(executable, str) else args.phase
        print(f"ERROR: {tool} timed out after {e.timeout:g} seconds.", file=sys.stderr)
        return 1

    quiet = bool(getattr(args, "quiet", False))
    # Usage guards precede the library resolution for every phase: a
    # missing argument must exit 2 whether or not a library is
    # discoverable, and the seal works on the manifest file alone.
    if args.phase == "sign":
        if not args.manifest:
            print("ERROR: run sign needs --manifest FILE.", file=sys.stderr)
            return 2
        return _THIS_MODULE.sign_manifest(args.manifest)
    if args.phase == "phase1":
        staged = getattr(args, "staged", None)
        if staged is None and not args.dir:
            print("ERROR: run phase1 needs the downloads directory.", file=sys.stderr)
            return 2
        if staged is not None and (
            args.dir or args.quarantine or args.exclude_dirs or args.exclude_globs
        ):
            print(
                "ERROR: --staged takes exactly the files in its receipt, so it "
                "can't be combined with a directory, --quarantine, --exclude-dir "
                "or --exclude.",
                file=sys.stderr,
            )
            return 2
    if (
        args.phase in ("approve", "verify-seal", "phase2", "phase3")
        and not args.manifest
    ):
        print(f"ERROR: run {args.phase} needs --manifest FILE.", file=sys.stderr)
        return 2
    if args.phase == "approve":
        return _THIS_MODULE.approve_manifest(args.manifest)
    if args.phase == "verify-seal":
        return _THIS_MODULE.verify_manifest_seal(
            args.manifest, as_json=getattr(args, "format", None) == "json"
        )
    if args.phase == "config":
        from cquarry_cli.run_config import run_config

        return run_config(args)
    if args.phase == "status":
        from cquarry_cli.run_phases.status import run_status

        return run_status(args, find_db)
    if args.phase == "add":
        # The direct book-add verb (issue #186): its usage doors run
        # before the library resolves, so it takes only args.
        from cquarry_cli.run_add import dispatch_add

        return dispatch_add(args)
    if args.phase == "edit":
        # The editor-driven curation verb (#330): same shape, usage
        # doors before the library resolves.
        from cquarry_cli.run_edit import dispatch_edit

        return dispatch_edit(args)
    if args.phase == "versions":
        # The version-repository verb (#389): routes before the library
        # resolution because most of its actions run without one, and
        # the actions that read the library do their own find_db.
        from cquarry_cli.run_versions import dispatch_versions

        return dispatch_versions(args)
    if args.phase == "maintain":
        from cquarry_cli.db_maintain import run_maintain

        return run_maintain(args)
    if args.phase == "refresh-sizes":
        from cquarry_cli.db_maintain import run_refresh_sizes

        return run_refresh_sizes(args)
    if args.phase == "recover":
        from cquarry_cli.db_maintain import run_recover

        return run_recover(args)
    if args.phase == "annotations":
        from cquarry_cli.db_annotations_notes import run_annotations_verbs

        return run_annotations_verbs(args)
    if args.phase == "notes":
        from cquarry_cli.db_annotations_notes import run_notes_verbs

        return run_notes_verbs(args)
    db_path = find_db(getattr(args, "db", None))
    try:
        if args.phase == "phase1" and getattr(args, "staged", None) is not None:
            return _THIS_MODULE.run_staged(
                args.staged,
                db_path,
                bindery_report=args.bindery_report,
                stamp=args.stamp,
                apply_lossy=args.apply_lossy,
                quiet=quiet,
            )
        if args.phase == "phase1":
            return _THIS_MODULE.run_phase1(
                args.dir,
                db_path,
                bindery_report=args.bindery_report,
                stamp=args.stamp,
                apply_lossy=args.apply_lossy,
                quarantine=args.quarantine,
                quiet=quiet,
                exclude_dirs=args.exclude_dirs or (),
                exclude_globs=args.exclude_globs or (),
            )
        if args.phase == "phase2":
            return _THIS_MODULE.run_phase2(
                args.manifest,
                db_path,
                backup_dir=args.backup_dir,
                # No flag means the documented default, never the literal
                # string 'None' the old argparse None produced.
                audience=args.audience or DEFAULT_AUDIENCE,
                no_download=args.no_download,
                quiet=quiet,
                preservation_store=getattr(args, "preservation_store", None),
            )
        resume = bool(getattr(args, "resume", False))
        if resume and any(
            getattr(args, name, None) is not None
            for name in ("answer_file", "plan", "export_plan", "recover_reconcile")
        ):
            print(
                "ERROR: run phase3 --resume curates nothing, so it can't be "
                "combined with --answer-file, --plan, --export-plan or "
                "--recover-reconcile.",
                file=sys.stderr,
            )
            return 2
        if getattr(args, "recover_reconcile", None) is not None:
            if not args.recover_reconcile.strip():
                print("ERROR: --recover-reconcile is blank.", file=sys.stderr)
                return 2
            if args.answer_file or args.reviewed_associations:
                print(
                    "ERROR: --recover-reconcile only records an interrupted "
                    "stage; pass answers to the next phase 3 run.",
                    file=sys.stderr,
                )
                return 2
            return _THIS_MODULE.recover_reconcile(
                args.manifest, db_path, args.recover_reconcile, quiet=quiet
            )
        if (
            getattr(args, "plan", None) is not None
            or getattr(args, "export_plan", None) is not None
        ):
            from cquarry_cli.run_phases import curation

            args.backup_dir = getattr(args, "backup_dir", None)
            return curation.dispatch(args, db_path, quiet=quiet)
        if getattr(args, "expect", None) is not None:
            print("ERROR: run phase3 --expect goes with --plan.", file=sys.stderr)
            return 2
        rebaseline = bool(getattr(args, "rebaseline", False))
        if rebaseline and not resume:
            print(
                "ERROR: run phase3 --rebaseline goes with --resume: it "
                "adopts the current files into the receipt before the "
                "resumed stages run.",
                file=sys.stderr,
            )
            return 2
        return _THIS_MODULE.run_phase3(
            args.manifest,
            db_path,
            answer_file=args.answer_file,
            backup_dir=getattr(args, "backup_dir", None),
            reviewed_associations=getattr(args, "reviewed_associations", None),
            quiet=quiet,
            resume=resume,
            rebaseline=rebaseline,
        )
    except subprocess.TimeoutExpired as e:
        # #320: the acquisition phases spawn bindery with their own
        # timeouts; a blown deadline is a clean exit 1 like the
        # headless/integrate verbs above, never a traceback.
        executable = e.cmd[0] if isinstance(e.cmd, (list, tuple)) and e.cmd else e.cmd
        tool = Path(executable).name if isinstance(executable, str) else args.phase
        print(f"ERROR: {tool} timed out after {e.timeout:g} seconds.", file=sys.stderr)
        return 1


#: Import-seam names the phases reach through this facade without
#: importing themselves: patch targets such as
#: ``mock.patch("cquarry_cli.run.capture")`` must resolve to the same
#: object the moved callers get via ``run.capture``.
_ORIGIN_SEAMS = {
    "capture": "cquarry_cli.intake.common",
    "declared_epub_cover": "cquarry_cli.coverfind",
    "shutil": "shutil",
}


def __getattr__(name: str):
    """Resolve the historical ``cquarry_cli.run`` surface (issue #153).

    Called only when the name is not bound in this module. A test patch
    binds the name here, and the phases' run references then resolve
    the patch first; unpatched names resolve to the phase modules
    definitions (or the origin module, for the import seams), so
    imports and patch targets keep working unchanged.
    """
    import importlib

    for phase in ("phase1", "phase2", "phase3", "sealing"):
        module = importlib.import_module(f"cquarry_cli.run_phases.{phase}")
        try:
            return getattr(module, name)
        except AttributeError:
            continue
    origin = _ORIGIN_SEAMS.get(name)
    if origin is not None:
        return getattr(importlib.import_module(origin), name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
