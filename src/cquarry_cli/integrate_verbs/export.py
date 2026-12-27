"""run export, catalog-epub and catalog-bibtex: write outside the library."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

from cquarry_cli.db_ops_common import emit_verb_json, verb_format
from cquarry_cli.output import outside_library_target
from cquarry_cli.targets import resolve_targets


def plan_export(db, args) -> list[dict]:
    if not getattr(args, "dest", None):
        raise ValueError("run export needs --dest DIR")
    dest = outside_library_target(args.dest, db.db_path)
    if os.path.exists(dest) and not os.path.isdir(dest):
        raise ValueError(f"--dest is not a directory: {dest}")
    ids = resolve_targets(db, args)
    if not ids:
        raise ValueError("no books matched the selection")
    template = args.template or "{author_sort}/{title} {id}"
    return [
        {"book": bid, "action": "export", "dest": dest, "template": template}
        for bid in ids
    ]


def run_export(db, args, *, apply: bool, before_apply=None) -> int:
    """Copy original formats natively, or embed metadata through Calibre."""
    from cquarry.export import export_books, plan_export as plan_files

    as_json = verb_format(args) is not None

    try:
        books = plan_export(db, args)
        ids = [row["book"] for row in books]
        dest = books[0]["dest"]
        options = {
            "template": books[0]["template"],
            "write_opf": getattr(args, "write_opf", False),
            "save_cover": getattr(args, "save_cover", True),
            "save_extra_files": getattr(args, "save_extra_files", True),
            "single_dir": getattr(args, "single_dir", False),
            "asciiize": getattr(args, "asciiize", True),
            "lowercase": getattr(args, "to_lowercase", False),
            "replace_whitespace": getattr(args, "replace_whitespace", False),
        }
        files = plan_files(db, ids, dest, **options)
    except (ValueError, OSError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    embed = getattr(args, "update_metadata", False)
    quiet = bool(getattr(args, "quiet", False))
    if not apply:
        if as_json:
            emit_verb_json(
                {
                    "plan": {
                        "verb": "export",
                        "books": len(ids),
                        "files": len(files),
                        "dest": str(dest),
                        "template": options["template"],
                        "destinations": [row.destination for row in files],
                        "embed_metadata": embed,
                    }
                }
            )
            return 0
        if not quiet:
            print(
                f"export plan: {len(ids)} book(s), {len(files)} file(s) -> {dest} "
                f"(template {options['template']!r})"
            )
            for row in files:
                print(f"  #{row.book_id} {row.destination}")
            if embed:
                print("Calibre will embed metadata into the exported copies.")
        return 0
    if embed and not shutil.which("calibredb"):
        print("ERROR: calibredb is required for --update-metadata.", file=sys.stderr)
        return 2
    if before_apply and (rc := before_apply()):
        return rc
    if embed:
        library = str(Path(db.db_path).resolve().parent)
        cmd = [
            "calibredb",
            "export",
            "--library",
            library,
            "--to-dir",
            dest,
            "--template",
            options["template"],
        ]
        for key, flag in (
            ("write_opf", "--dont-write-opf"),
            ("save_cover", "--dont-save-cover"),
            ("save_extra_files", "--dont-save-extra-files"),
            ("asciiize", "--dont-asciiize"),
        ):
            if not options[key]:
                cmd.append(flag)
        for key, flag in (
            ("single_dir", "--single-dir"),
            ("lowercase", "--to-lowercase"),
            ("replace_whitespace", "--replace-whitespace"),
        ):
            if options[key]:
                cmd.append(flag)
        cmd.append(",".join(map(str, ids)))
        proc = subprocess.run(
            cmd, capture_output=True, text=True, errors="replace", timeout=3600
        )
        if proc.returncode != 0:
            print(
                f"ERROR: calibredb export failed: {proc.stderr[:300]}", file=sys.stderr
            )
            return 1
    else:
        try:
            export_books(db, ids, dest, **options)
        except (OSError, ValueError) as exc:
            print(f"ERROR: export failed: {exc}", file=sys.stderr)
            return 1
    if as_json:
        emit_verb_json({"verb": "export", "books": len(ids), "dest": str(dest)})
    elif not bool(getattr(args, "quiet", False)):
        print(f"Exported {len(ids)} book(s) to {dest}.")
    return 0


_CATALOG_EXTS = {"catalog-epub": ".epub", "catalog-bibtex": ".bib"}


def run_catalog(db, args, *, apply: bool, before_apply=None) -> int:
    """`run catalog-epub` / `run catalog-bibtex`: calibredb catalog through
    the EPUB_MOBI and BIBTEX catalog plugins (the CSV/XML half of catalog
    output is already native, `--catalog --format csv`). Targets resolve
    read-only first (no selection means the whole library, upstream's
    default). The verb touches nothing in the library: no backup, ever."""
    phase = args.phase
    ext = _CATALOG_EXTS[phase]
    as_json = verb_format(args) is not None
    quiet = bool(getattr(args, "quiet", False))
    dest_raw = getattr(args, "dest", None)
    if not dest_raw:
        print(f"ERROR: run {phase} needs --dest FILE (a {ext} path).", file=sys.stderr)
        return 2
    dest = Path(dest_raw).expanduser()
    if dest.suffix.lower() != ext:
        print(
            f"ERROR: run {phase} writes a {ext} file; got {dest.name}. calibredb "
            "catalog picks its plugin from the extension and silently falls "
            "back to EPUB on anything else, so the extension is enforced.",
            file=sys.stderr,
        )
        return 2
    explicit_selection = args.search is not None or args.ids is not None
    try:
        output_path = outside_library_target(dest_raw, db.db_path)
        if os.path.isdir(output_path):
            raise ValueError(f"--dest is a directory: {output_path}")
        ids = resolve_targets(db, args) if explicit_selection else sorted(db.all_ids())
    except ValueError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2
    if not ids:
        if as_json:
            emit_verb_json({"plan": {"verb": phase, "books": 0}})
        elif not quiet:
            message = (
                "0 book(s) matched the selection: nothing to catalog."
                if explicit_selection
                else "The library has no books: nothing to catalog."
            )
            print(message)
        return 0
    library = str(Path(db.db_path).resolve().parent)
    if not apply:
        if as_json:
            emit_verb_json(
                {"plan": {"verb": phase, "books": len(ids), "dest": str(dest)}}
            )
            return 0
        if not quiet:
            print(f"{phase} plan: {len(ids)} book(s) -> {dest}")
            print("Dry run: nothing executed. Pass --apply to write the catalog.")
        return 0
    if phase == "catalog-bibtex":
        from cquarry_cli.bibtex import write_bibtex
        from cquarry_cli.output import OutputRefusedError

        if before_apply and (rc := before_apply()):
            return rc
        try:
            write_bibtex(db, ids, output_path)
        except OutputRefusedError as e:
            # #315: an unguarded write seam must fail as a clean usage
            # refusal, not a traceback.
            print(f"ERROR: {e}", file=sys.stderr)
            return 2
        except OSError as e:
            print(f"ERROR: could not write the catalog: {e}", file=sys.stderr)
            return 1
        if as_json:
            emit_verb_json({"verb": phase, "wrote": str(dest), "books": len(ids)})
        elif not quiet:
            print(f"Wrote {dest} ({len(ids)} book(s)).")
        return 0
    if not shutil.which("calibredb"):
        print("ERROR: calibredb is not on PATH.", file=sys.stderr)
        return 2
    if before_apply and (rc := before_apply()):
        return rc
    # calibredb catalog's hand-written parser enforces a shape no other
    # command uses (verified live against calibre 9.15): the output
    # filename must be the FIRST token after the subcommand and every
    # option -- the library's own --library-path included -- comes after
    # it. Any option before the filename dies with "Must specify the
    # catalog output filename before any options", and the placement every
    # other verb uses (--library after the subcommand) dies with it.
    proc = subprocess.run(
        [
            "calibredb",
            "catalog",
            output_path,
            "--library-path",
            library,
            "--ids",
            ",".join(str(i) for i in ids),
        ],
        capture_output=True,
        text=True,
        errors="replace",
        timeout=3600,
    )
    if proc.returncode != 0:
        print(f"ERROR: calibredb catalog failed: {proc.stderr[:300]}", file=sys.stderr)
        return 1
    if as_json:
        emit_verb_json({"verb": phase, "wrote": str(dest), "books": len(ids)})
    elif not quiet:
        print(f"Wrote {dest} ({len(ids)} book(s)).")
    return 0
