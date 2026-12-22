"""The direct book-add verb: ``cquarry run add`` (issue #186, calibredb-add parity).

Imports book FILES into the library through cquarry's ``add_book``, or
creates one ``--empty`` record. This is the small door beside the
acquisition pathway: no manifest, no stamps, no review pass -- the
operator (or an agent) names the files and the standing rails apply:
dry-run by default, ``--apply`` with a closed Calibre and an out-of-tree
``--backup-dir``, one ``batch()`` per pass (a failed file rolls the whole
import back, zero rows, zero directories), exit 0/1/2. Sources are
copy-only; the originals are never moved.

Metadata seeding: title, authors, publisher, pubdate, language, and tags
come from the file's embedded metadata, read through ``ebook-meta`` (the
phase-1 spawn precedent). The reader below mirrors phase 1's
``_stamps_from_embedded`` rules (stderr-traceback disable, "Unknown"
placeholder drop, the whole-list author bracket cut) but is deliberately
a sibling copy, not an import: the phase-1 seeder's return set is
contract-frozen into the acquisition pipeline (the #186 fence keeps
``run phase1``/``sign``/``phase2``/``phase3`` untouched), and this reader
carries tags, which phase 1 must never seed. A file with no usable
title/authors seed fails its row naming ``--title``/``--authors``;
filename-derived guesses are never written (the phase-1 standing ruling).

Duplicate handling follows calibredb's ``--automerge`` vocabulary, off by
default: with a policy enabled, each file's seed is matched against the
library through ``find_identical_books`` and the policy decides --
``ignore`` skips the file entirely, ``overwrite`` and ``new_record``
reuse or duplicate through ``add_book``'s ``merge_into``. ``--empty``
records never match anything and refuse ``--automerge``.

The dry run opens the database in write mode to compute the engine's
plan (``add_book(dry_run=True)`` inserts and rolls back internally,
leaving nothing behind) and reports the predicted id, the catalogued
path, and the merge intent per file. A database Calibre holds surfaces
the standard lock error, exit 1.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from cquarry_cli import writeops


class _UsageError(ValueError):
    """Argument-level problem: printed by dispatch_add, exit code 2."""


def _split_list(raw: str | None, flag: str) -> list[str]:
    """A comma-separated flag value; blanks inside are refused (the
    set-mode rule: an empty string is a refused argument, clearing has
    its own door)."""
    if raw is None:
        return []
    if not str(raw).strip():
        raise _UsageError(f"{flag}: an empty value is refused.")
    values = [v.strip() for v in raw.split(",")]
    if any(not v for v in values):
        raise _UsageError(f"{flag}: blank entries are refused (got {raw!r}).")
    return values


def _read_embedded(path: str) -> dict:
    """The file's embedded metadata seed, read through the ebook-meta
    spawn. Returns {} when ebook-meta is missing, the read fails, or the
    file carries nothing usable. The three calibre-display rules (a
    traceback on stderr disables the read, "Unknown" placeholders drop,
    the author bracket wraps the WHOLE list so the cut precedes the
    split) are phase 1's ``_stamps_from_embedded`` contract, mirrored
    here; see the module docstring for why this is a sibling, not a
    shared helper."""
    if shutil.which("ebook-meta") is None:
        return {}
    from cquarry_cli import run
    from cquarry_cli.intake.common import file_operand

    try:
        # #315: spell a leading-dash filename as an absolute path so
        # ebook-meta reads it as an operand, never as its own options.
        proc = run._run(["ebook-meta", file_operand(path)], timeout=120)
    except OSError, subprocess.TimeoutExpired:
        return {}
    if proc.returncode != 0:
        return {}
    if "traceback" in (proc.stderr or "").lower():
        return {}
    fields: dict[str, str] = {}
    for line in (proc.stdout or "").splitlines():
        if " : " not in line:
            continue
        label, value = line.split(" : ", 1)
        fields[label.strip()] = value.strip()

    seed: dict = {}
    title = fields.get("Title") or ""
    if title and title != "Unknown":
        seed["title"] = title
    author_line = (fields.get("Author(s)") or "").partition(" [")[0]
    authors = [a.strip() for a in author_line.split(" & ") if a.strip()]
    if authors and authors != ["Unknown"]:
        seed["authors"] = authors
    if fields.get("Publisher"):
        seed["publisher"] = fields["Publisher"]
    published = fields.get("Published") or ""
    if published:
        try:
            datetime.fromisoformat(published)
        except ValueError:
            published = ""
    if published:
        seed["pubdate"] = published
    languages = [
        v.strip() for v in (fields.get("Languages") or "").split(",") if v.strip()
    ]
    if languages:
        seed["languages"] = languages
    tags = [v.strip() for v in (fields.get("Tags") or "").split(",") if v.strip()]
    if tags:
        seed["tags"] = tags
    return seed


def _seed_row(path: str, title: str | None, authors: list[str] | None) -> dict:
    """One file's resolved seed: the CLI overrides win; the embedded
    metadata fills the rest; a missing title or author list fails the
    row with the escape hatch named."""
    row: dict = {"file": path, "status": "planned"}
    seed = _read_embedded(path)
    row["title"] = title or seed.get("title")
    row["authors"] = authors if authors is not None else seed.get("authors")
    row["publisher"] = seed.get("publisher")
    row["pubdate"] = seed.get("pubdate")
    row["languages"] = seed.get("languages")
    row["tags"] = seed.get("tags")
    if not row["title"] or not row["authors"]:
        row["status"] = "failed"
        row["detail"] = (
            "no embedded title/authors calibre could read; pass --title and "
            "--authors to supply them (filename guesses are never written)"
        )
    return row


def _usage_doors(args) -> tuple[list[str], str | None, list[str]]:
    """Validate the flag combination; returns (files, title, authors).
    Every refusal is exit 2 before the library resolves."""
    files = [str(f) for f in (getattr(args, "files", None) or [])]
    empty = bool(getattr(args, "empty", False))
    title = getattr(args, "title", None)
    authors_raw = getattr(args, "authors", None)
    series = getattr(args, "series", None)
    series_index = getattr(args, "series_index", None)
    automerge = getattr(args, "automerge", "disabled")
    cover = getattr(args, "cover", None)

    if empty and files:
        raise _UsageError(
            "--empty creates one record without files; drop the file "
            "arguments or drop --empty."
        )
    if not empty and not files:
        raise _UsageError(
            "run add needs book files to import, or --empty with --title and --authors."
        )
    if empty and (not title or not authors_raw):
        raise _UsageError("--empty requires --title and --authors.")
    if not empty and len(files) > 1 and (title or authors_raw):
        raise _UsageError(
            "--title/--authors name ONE file's metadata; import the other "
            "files in a separate pass or let their embedded metadata speak."
        )
    if series_index is not None and not series:
        raise _UsageError("--series-index needs --series NAME.")
    if empty and automerge != "disabled":
        raise _UsageError(
            "--automerge matches files against existing books; an --empty "
            "record is explicitly wanted and never matches."
        )
    if cover is not None and not Path(cover).is_file():
        raise _UsageError(f"--cover: {cover!r} is not a readable file.")

    authors = None
    if authors_raw is not None:
        try:
            # _ArgError subclasses ValueError; the door re-raises as
            # usage so every refusal here is exit 2.
            authors = writeops.parse_author_names(authors_raw, "--authors")
        except ValueError as e:
            raise _UsageError(str(e)) from e

    # Blank list values are refused arguments (the set-mode rule).
    _split_list(getattr(args, "tags", None), "--tags")
    _split_list(getattr(args, "languages", None), "--languages")
    return files, title, authors


def _duplicate_scan(db_path: str, row: dict, automerge: str) -> None:
    """Fill duplicate_of/merge on a seed row when a policy is enabled.

    ``add_missing`` (#276) also projects the format outcome: the matched
    book's registered formats decide whether the incoming file would be
    ADDED to the book or SKIPPED as a collision, so the dry run says
    which before anything runs. The apply re-checks the live formats,
    which makes the projection honest across a multi-file pass (an
    earlier row's merge is visible to a later row's check)."""
    if automerge == "disabled":
        return
    from cquarry.db import CalibreDB

    db = CalibreDB(db_path)
    try:
        matches = db.find_identical_books(row["title"], row["authors"])
        if not matches:
            return
        book = db.get_book(min(matches)) if automerge == "add_missing" else None
    finally:
        db.close()
    row["duplicate_of"] = min(matches)
    row["merge"] = automerge
    if book is not None:
        registered = _format_names(book)
        incoming = _incoming_format(row)
        row["format_projection"] = (
            "skip" if incoming is not None and incoming in registered else "add"
        )


def _format_names(book: dict | None) -> set[str]:
    """The registered format names of one book row (upper-cased; the
    hydrated shape carries a list, some engines a mapping)."""
    formats = (book or {}).get("formats") or []
    if isinstance(formats, dict):
        formats = formats.keys()
    return {str(f).strip().upper() for f in formats}


def _incoming_format(row: dict) -> str | None:
    """The incoming file's format stem, upper-cased (a row without a
    file — the --empty record — has none)."""
    path = row.get("file")
    if not path:
        return None
    return Path(path).suffix.lstrip(".").upper() or None


def _add_kwargs(row: dict, args, *, for_apply: bool) -> dict:
    """The add_book call for one planned row. Explicit CLI values win over
    the seeds; the engine's new-book defaults stay on (calibredb parity)."""
    automerge = getattr(args, "automerge", "disabled")
    kwargs: dict = {
        "title": row["title"],
        "authors": row["authors"],
        # The engine's vocabulary only: add_missing rides the engine's
        # reuse-only merge policy against a caller-found match (#276).
        "automerge": "ignore" if automerge == "add_missing" else automerge,
    }
    tags = _split_list(getattr(args, "tags", None), "--tags")
    kwargs["tags"] = tags if tags else row.get("tags")
    languages = _split_list(getattr(args, "languages", None), "--languages")
    if languages:
        kwargs["languages"] = languages
    elif row.get("languages"):
        kwargs["languages"] = row["languages"]
    if row.get("publisher"):
        kwargs["publisher"] = row["publisher"]
    if row.get("pubdate"):
        kwargs["pubdate"] = row["pubdate"]
    if row.get("series"):
        kwargs["series"] = row["series"]
        kwargs["series_index"] = row.get("series_index")
    if row.get("cover"):
        kwargs["cover"] = getattr(args, "cover", None)
    if for_apply and row.get("file"):
        kwargs["formats"] = [str(Path(row["file"]))]
        if row.get("duplicate_of") is not None:
            # The engine's enabled policies are reuse-only: they ride a
            # caller-found match (merge_into). A file with NO duplicate
            # imports as a plain add (the policy governs only what
            # happens when a duplicate exists).
            kwargs["merge_into"] = row["duplicate_of"]
        else:
            kwargs["automerge"] = "disabled"
    return kwargs


def _render_row(row: dict) -> str:
    who = f"'{row['title']}' ({' & '.join(row['authors'])})"
    head = f"  #{row.get('predicted_id', '?')} {who}"
    if row.get("path"):
        head += f" -> {row['path']}"
    bits = []
    if row.get("tags"):
        bits.append("tags: " + ", ".join(row["tags"]))
    if row.get("languages"):
        bits.append("languages: " + ", ".join(row["languages"]))
    if row.get("series"):
        index = row.get("series_index")
        text = f"series: {row['series']}"
        if index is not None:
            text += f" #{index:g}"
        bits.append(text)
    if row.get("cover"):
        bits.append("cover")
    if bits:
        head += "  [" + "; ".join(bits) + "]"
    return head


def _plan_empty(args, authors: list[str]) -> list[dict]:
    """The --empty row as a pure dict (#303): planning opens no
    WritableCalibreDB here, so --apply fails in preflight before any
    write handle opens, and the dry-run loop plans the row exactly once
    (the old eager add_book(dry_run=True) ran twice and opened the
    database before the --backup-dir rail)."""
    row: dict = {
        "title": args.title,
        "authors": authors,
        "series": getattr(args, "series", None),
        "series_index": getattr(args, "series_index", None),
        "cover": bool(getattr(args, "cover", None)),
        "status": "planned",
    }
    return [row]


def dispatch_add(args) -> int:
    """The ``run add`` door: usage doors first (exit 2 before the library
    resolves), then the dry-run/apply lifecycle."""
    from cquarry_cli.cli import find_db

    try:
        files, title, authors = _usage_doors(args)
    except _UsageError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2

    db_path = find_db(getattr(args, "db", None))
    quiet = bool(getattr(args, "quiet", False))
    apply = bool(getattr(args, "apply", False))
    automerge = getattr(args, "automerge", "disabled")

    if not files:
        rows = _plan_empty(args, authors or [])
    else:
        rows = []
        for path in files:
            if not Path(path).is_file():
                rows.append(
                    {
                        "file": path,
                        "status": "failed",
                        "detail": "no such file",
                    }
                )
                continue
            row = _seed_row(path, title, authors)
            if row["status"] == "planned":
                _duplicate_scan(db_path, row, automerge)
            # The flag annotations ride the row for rendering and the
            # apply kwargs; the seeds never carry them.
            row["series"] = getattr(args, "series", None)
            row["series_index"] = getattr(args, "series_index", None)
            row["cover"] = bool(getattr(args, "cover", None))
            rows.append(row)

    # #303: --tags/--languages are effective values at add_book time;
    # stamp them onto every planned row (file seeds and --empty alike)
    # so the dry-run text and JSON show what --apply would write, not
    # the stale embedded values.
    tags = _split_list(getattr(args, "tags", None), "--tags")
    languages = _split_list(getattr(args, "languages", None), "--languages")
    for row in rows:
        if tags:
            row["tags"] = tags
        if languages:
            row["languages"] = languages

    if not apply:
        # The engine's own dry plan per planned row: predicted id and the
        # catalogued path. Duplicate-ignore rows are skipped (they never
        # create a book). The engine predicts each id from sqlite_sequence,
        # which a dry run does not advance, so row k of N new books shows
        # base+k and the id inside the predicted path is shifted the same
        # way -- the sequence a real pass would produce.
        from cquarry_cli import guards

        planned = [
            r
            for r in rows
            if r["status"] == "planned" and r.get("duplicate_of") is None
        ]
        if planned:
            import sqlite3 as _sqlite3

            try:
                from cquarry.write import WritableCalibreDB

                with WritableCalibreDB(db_path) as wdb:
                    for offset, row in enumerate(planned):
                        kwargs = _add_kwargs(row, args, for_apply=True)
                        kwargs["dry_run"] = True
                        try:
                            plan = wdb.add_book(**kwargs)
                        except ValueError as e:
                            # The engine's own refusals (the byte-identical
                            # re-import guard) degrade to a failed row at
                            # plan time; at apply they abort the batch.
                            row["status"] = "failed"
                            row["detail"] = str(e)
                            continue
                        base = plan["predicted_id"]
                        row["predicted_id"] = base + offset
                        row["path"] = plan["books_row"]["path"].replace(
                            f"({base})", f"({base + offset})"
                        )
            except _sqlite3.OperationalError as e:
                print(guards.format_lock_error(e), file=sys.stderr)
                return 1
        # Recomputed AFTER the dry plan: engine refusals fail rows here.
        failed = [r for r in rows if r["status"] == "failed"]
        if getattr(args, "format", None) == "json":
            print(json.dumps({"plan": rows}, indent=2, ensure_ascii=False))
        elif not quiet:
            print(f"run add plan ({len(rows)} row(s)):")
            for row in rows:
                if row["status"] == "failed":
                    continue
                print(_render_row(row))
                if row.get("duplicate_of") is not None:
                    policy = row.get("merge")
                    if policy == "add_missing":
                        # The projected outcome, expressed per row (#276).
                        incoming = _incoming_format(row)
                        if row.get("format_projection") == "skip":
                            verdict = f"would be skipped: {incoming} already registered"
                        else:
                            verdict = f"would add its {incoming or 'formats'}"
                    elif policy == "ignore":
                        verdict = "would be ignored"
                    else:
                        verdict = f"would merge with policy {policy!r}"
                    print(f"    duplicate of book {row['duplicate_of']}: {verdict}")
            print(
                "Dry run: nothing executed. --apply with --backup-dir "
                "(outside the library, Calibre closed) runs it."
            )
        for row in failed:
            print(
                f"  [{row['status']}] {row.get('file', '(empty record)')}: "
                f"{row.get('detail', '')}",
                file=sys.stderr,
            )
        return 1 if failed else 0

    return _apply_pass(args, db_path, rows, quiet=quiet)


def _apply_pass(args, db_path: str, rows: list[dict], *, quiet: bool) -> int:
    """The apply lifecycle: rails first, then ONE batch() over the planned
    rows. A failure anywhere rolls the whole import back (zero rows, zero
    directories), the run_write_batch contract."""
    import sqlite3 as _sqlite3

    from cquarry_cli import guards

    rc, _backup_path = guards.preflight_write_rails(
        db_path,
        backup_dir=getattr(args, "backup_dir", None),
        require_backup=True,
        context_label="--apply",
        missing_backup_message=(
            "ERROR: run add --apply requires --backup-dir (outside the "
            "library): the import copies files into it."
        ),
    )
    if rc:
        return rc

    from cquarry.write import WritableCalibreDB

    def _identity_key(row: dict) -> tuple:
        # The IN-PASS duplicate rule: exact case-folded title and author
        # set. The pass created these books itself, so the seeds are
        # explicit; the engine's fuzzy find_identical_books rule governs
        # matches against PRE-EXISTING books (the plan-time scan).
        return (
            str(row["title"]).strip().casefold(),
            frozenset(str(a).strip().casefold() for a in row["authors"]),
        )

    results: list[dict] = []
    try:
        in_pass: dict[tuple, int] = {}
        with WritableCalibreDB(db_path) as wdb, wdb.batch():
            for row in rows:
                if row["status"] == "failed":
                    raise ValueError(row.get("detail") or row["file"])
                # In-pass duplicates: a file matching an EARLIER row of
                # this same batch (the pre-pass scan cannot see it).
                if getattr(args, "automerge", "disabled") != "disabled":
                    key = _identity_key(row)
                    if row.get("duplicate_of") is None and key in in_pass:
                        row["duplicate_of"] = in_pass[key]
                        row["merge"] = getattr(args, "automerge", "disabled")
                if row.get("duplicate_of") is not None and row.get("merge") == "ignore":
                    results.append({**row, "status": "ignored"})
                    continue
                if (
                    row.get("duplicate_of") is not None
                    and row.get("merge") == "add_missing"
                ):
                    # The live re-check is the pass-level truth (#276): a
                    # format an earlier row of this pass merged in is
                    # already registered here, so the colliding file
                    # skips with its bytes untouched. The engine's
                    # catalogued_format_path reads through THIS handle's
                    # connection, so uncommitted batch rows are visible.
                    incoming = _incoming_format(row)
                    already = False
                    if incoming:
                        try:
                            wdb.catalogued_format_path(
                                row["duplicate_of"], incoming, verify=False
                            )
                            already = True
                        except ValueError, FileNotFoundError:
                            already = False
                    if already:
                        results.append(
                            {
                                **row,
                                "status": "skipped",
                                "detail": (
                                    f"{incoming} already registered on "
                                    f"book {row['duplicate_of']}"
                                ),
                            }
                        )
                        continue
                kwargs = _add_kwargs(row, args, for_apply=True)
                book_id = wdb.add_book(**kwargs)
                if getattr(args, "automerge", "disabled") != "disabled":
                    in_pass.setdefault(_identity_key(row), book_id)
                results.append({**row, "status": "applied", "id": book_id})
    except ValueError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        print(
            "Nothing was written: the whole import rolled back.",
            file=sys.stderr,
        )
        return 1
    except _sqlite3.OperationalError as e:
        print(guards.format_lock_error(e), file=sys.stderr)
        return 1

    applied = sum(1 for r in results if r["status"] == "applied")
    ignored = sum(1 for r in results if r["status"] == "ignored")
    skipped = sum(1 for r in results if r["status"] == "skipped")
    if getattr(args, "format", None) == "json":
        print(
            json.dumps(
                {
                    "results": results,
                    "applied": applied,
                    "ignored": ignored,
                    "skipped": skipped,
                },
                indent=2,
                ensure_ascii=False,
            )
        )
    elif not quiet:
        for r in results:
            if r["status"] == "applied":
                print(
                    f"applied: book {r['id']} '{r['title']}' "
                    f"({' & '.join(r['authors'])})"
                )
            elif r["status"] == "skipped":
                print(
                    f"skipped: {r.get('detail', 'colliding format')}"
                    + (f" ({r['file']})" if r.get("file") else "")
                )
            else:
                print(f"ignored: duplicate of book {r['duplicate_of']}")
        print(
            f"Applied {applied}, ignored {ignored}, skipped {skipped}; "
            "committed as one transaction."
        )
    return 0
