"""run flush: embed database metadata into the queued books' files."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

from cquarry_cli import content_proof, integrate
from cquarry_cli.db_ops_common import emit_verb_json
from cquarry_cli.epubdates import canonical_date_target
from cquarry_cli.preserve import flush_receipts, preservation_line, refuse_store
from cquarry_cli.stagedwrite import StagedWrite
from cquarry_cli.targets import resolve_targets

# Every format Calibre's metadata writers can edit.
CALIBRE_METADATA_FORMATS = content_proof.PROVABLE_FORMATS - {"DJVU"} | {
    "AZW1",
    "FB2",
    "FBZ",
    "LRF",
    "PDB",
    "RTF",
    "TPZ",
}


def run_flush(db, args, *, apply: bool, before_apply=None) -> int:
    """Embed database metadata into the files of every book in the
    metadata_dirtied queue, on staged copies (issue #386).

    ``stagedwrite`` compares each edited copy with its original before the
    library changes, so a failed, partial or unprovable edit leaves the
    library file as it was."""
    if refuse_store(getattr(args, "preservation_store", None), db.db_path):
        return 2
    ids = db.get_dirtied_books()
    queued = len(ids)
    as_json = getattr(args, "format", None) == "json"
    quiet = bool(getattr(args, "quiet", False))
    if getattr(args, "ids", None) or getattr(args, "search", None):
        try:
            selected = set(resolve_targets(db, args))
        except ValueError as e:
            # A bad --ids list or search expression is a usage error,
            # not a traceback (every other verb wraps resolve_targets).
            print(f"ERROR: {e}", file=sys.stderr)
            return 2
        ids = [i for i in ids if i in selected]
    if not ids and not as_json:
        # Two different empty states, named apart (the flush-honesty fix):
        # an empty queue and an empty intersection with a target set read
        # as the same old line, which lied about the queue's state.
        if quiet:
            pass
        elif getattr(args, "ids", None) or getattr(args, "search", None):
            print("No targeted book is in the OPF queue: nothing to flush.")
        else:
            print("The OPF queue is empty: nothing to flush.")
        return 0
    chunk = max(1, args.chunk or 50)
    targets, skipped = _plan_flush_files(db, ids)
    if not apply:
        if as_json or not quiet:
            _print_flush_plan(ids, chunk, targets, skipped, as_json=as_json)
        return 0
    if not ids:
        return _print_flush_json(queue_remaining=queued)
    if not shutil.which("calibredb"):
        print("ERROR: calibredb is not on PATH.", file=sys.stderr)
        return 2
    if before_apply and (rc := before_apply()):
        return rc

    def run(book_ids: list[int], library: Path) -> str | None:
        # embed_metadata takes space-separated ids (its hyphen range is a
        # COUNT of every book between the endpoints, and the dirtied set is
        # generally non-contiguous: "5-900" once wrote 896 books the queue
        # never named); --library is a DIRECTORY, here the staged copy.
        names = [str(i) for i in book_ids]
        try:
            proc = subprocess.run(
                ["calibredb", "embed_metadata", "--library", str(library), *names],
                capture_output=True,
                text=True,
                errors="replace",
                timeout=1800,
            )
        except subprocess.TimeoutExpired:
            return f"embed_metadata {names} timed out"
        except OSError as e:
            return f"embed_metadata {names} failed: {e}"
        if proc.returncode != 0:
            return f"embed_metadata {names} failed: {proc.stderr.strip()[:200]}"
        return None

    def finish(book_id: int, fmt: str, copy: Path, outcome) -> str | None:
        # The dc:date, identifier and NCX dtb:uid cleanups ride every EPUB
        # embed (issues #3, #11 and #37): calibredb's writer leaves junk
        # dates, scheme-less identifiers and the old NCX id behind.
        if fmt != "EPUB":
            return None
        book = db.get_book(book_id)
        result = integrate.normalize_epub(
            copy,
            date_target=canonical_date_target(book["pubdate"]),
            identifiers=book["identifiers"],
            uuid=book.get("uuid", ""),
            stop_on_failure=True,
        )
        for name, label in (
            ("dates", "dc:date"),
            ("identifiers", "identifier"),
            ("ncx", "NCX dtb:uid"),
        ):
            if not getattr(result, name):
                return f"{label} normalization failed on {outcome.path}"
        return None

    with StagedWrite(db, args.backup_dir, "flush") as staged:
        for book_id, fmt, path, code, detail in skipped:
            staged.hold(book_id, fmt, path, code, detail)
        staged.embed(targets, run, finish=finish, chunk=chunk)
    outcomes = staged.outcomes
    for outcome in outcomes:
        if not outcome.clean:
            print(f"ERROR: {outcome.line()}", file=sys.stderr)
    differs = integrate._flush_read_back(db, outcomes)
    for row in differs:
        print(
            f"ERROR: #{row['book_id']} [{row['format']}]: the file still differs "
            f"from the database in {', '.join(row['fields'])}",
            file=sys.stderr,
        )
    store_path = getattr(args, "preservation_store", None)
    preservation_count = 0
    if store_path and outcomes:
        preservation_count = flush_receipts(
            store_path,
            db,
            outcomes,
            library_root=str(Path(db.db_path).parent),
        )
    troubled = {o.book_id for o in outcomes if not o.clean}
    done = len({o.book_id for o in outcomes} - troubled)
    # An EPUB finishes only when all three cleanup steps did.
    normalized = sum(o.clean and o.format == "EPUB" for o in outcomes)
    changed = sum(o.result == "changed" for o in outcomes)
    unchanged = sum(o.result == "unchanged" for o in outcomes)
    resized = sum(
        o.result == "changed" and o.before["size"] != o.after["size"] for o in outcomes
    )
    # Embedding never drains Calibre's queue, and neither does this: re-read
    # it so what is still waiting is reported, not silent.
    remaining = db.get_dirtied_books()
    if as_json:
        _print_flush_json(
            flushed=done,
            dates=normalized,
            identifiers=normalized,
            ncx=normalized,
            resized=resized,
            queue_remaining=len(remaining),
            held=[
                {
                    "book_id": o.book_id,
                    "format": o.format,
                    "reason": o.code,
                    "detail": o.detail,
                }
                for o in outcomes
                if o.result == "held"
            ],
            files=[
                {
                    "book_id": o.book_id,
                    "format": o.format,
                    "result": o.result,
                    "reason": o.code,
                    "detail": o.detail,
                }
                for o in outcomes
            ],
            differs=differs,
            receipt=str(staged.receipt) if outcomes else None,
        )
    elif not quiet:
        line = f"Flushed {done} book(s): embedded metadata regenerated."
        if normalized:
            line += (
                f" dc:date normalized in {normalized} EPUB file(s)."
                f" identifiers normalized in {normalized} EPUB file(s)."
                f" NCX dtb:uid normalized in {normalized} EPUB file(s)."
            )
        if resized:
            line += f" size re-synced in {resized} file(s)."
        print(line)
        print(
            f"Files: {changed} changed, {unchanged} unchanged, "
            f"{sum(o.result == 'held' for o in outcomes)} held, "
            f"{sum(o.result == 'failed' for o in outcomes)} failed."
        )
        if outcomes:
            print(f"File receipt: {staged.receipt}")
        preserve_line = preservation_line(preservation_count, store_path)
        if preserve_line is not None:
            print(preserve_line)
        if remaining:
            print(
                f"Queue after flush: {len(remaining)} book(s) still queued "
                "(the queue drains on Calibre's next start too)."
            )
    return 1 if troubled or differs else 0


def _plan_flush_files(db, ids) -> tuple[dict, list]:
    """The files a flush stages per book, and those it won't touch."""
    targets: dict[int, dict[str, Path]] = {}
    skipped = []
    for book_id in ids:
        files = {
            fmt: Path(entry["path"])
            for fmt, entry in db.get_formats(book_id).items()
            if fmt in CALIBRE_METADATA_FORMATS
        }
        for fmt in [f for f in files if not files[f].is_file()]:
            path = files.pop(fmt)
            skipped.append((book_id, fmt, path, "missing_file", "the file is missing"))
        # A protected EPUB holds its whole book, as it did when Calibre
        # edited every format in place.
        epub = files.get("EPUB")
        if epub is not None and (refusal := integrate.inspect_metadata_edit(epub)):
            skipped.append((book_id, "EPUB", epub, refusal.code, str(refusal)))
            continue
        for fmt in [f for f in files if f not in content_proof.PROVABLE_FORMATS]:
            skipped.append(
                (
                    book_id,
                    fmt,
                    files.pop(fmt),
                    "unsupported_format",
                    f"an edited {fmt} file can't be compared with its original",
                )
            )
        if files:
            targets[book_id] = files
    return targets, skipped


def _print_flush_plan(ids, chunk, targets, skipped, *, as_json: bool) -> None:
    chunks = -(-len(ids) // chunk)
    rows = [
        {
            "book_id": book_id,
            "format": fmt,
            "path": str(path),
            "size": path.stat().st_size,
            "action": "stage",
        }
        for book_id, files in targets.items()
        for fmt, path in files.items()
    ] + [
        {
            "book_id": book_id,
            "format": fmt,
            "path": str(path),
            "size": path.stat().st_size if path.is_file() else None,
            "action": "hold",
            "reason": code,
            "detail": detail,
        }
        for book_id, fmt, path, code, detail in skipped
    ]
    covers = [
        str(folder / "cover.jpg")
        for folder in sorted({p.parent for f in targets.values() for p in f.values()})
        if (folder / "cover.jpg").is_file()
    ]
    if as_json:
        plan = {
            "verb": "flush",
            "ids": ids,
            "chunks": chunks,
            "chunk_size": chunk,
            "files": rows,
            "covers_read": covers,
            "queues_added": ["metadata", "full_text", "pages"] if targets else [],
        }
        emit_verb_json({"plan": plan}, indent=1, ensure_ascii=True)
        return
    print(
        f"flush plan: {len(ids)} dirtied book(s) in {chunks} "
        f"chunk(s) of up to {chunk}: embed_metadata each"
    )
    for row in rows:
        note = f" (held: {row['detail']})" if row["action"] == "hold" else ""
        print(f"  #{row['book_id']} [{row['format']}] {row['path']}{note}")
    if targets:
        staged = [row for row in rows if row["action"] == "stage"]
        size = sum(row["size"] for row in staged) / 1048576
        print(
            f"--apply edits copies of {len(staged)} file(s) ({size:.1f} MB), compares "
            "each with its original, and replaces only the ones whose content is "
            f"unchanged. It reads {len(covers)} cover.jpg file(s) and leaves "
            "metadata.opf files alone. Each replaced file queues its book for OPF "
            "backup, full-text indexing and a page count."
        )


def _flush_read_back(db, outcomes) -> list[dict]:
    """Fields a finished file still has wrong, for formats that can be read.

    A zero exit is not proof of a write. The fields the AZW3 and MOBI writers
    can't carry are documented limits, not failures."""
    from cquarry_cli.intake import reconcile_file_metadata as reconcile

    rows = []
    comments = db.get_comments() if any(o.clean for o in outcomes) else {}
    for outcome in outcomes:
        if not outcome.clean or outcome.format not in reconcile.CALIBREDB_FORMATS:
            continue
        book = db.get_book(outcome.book_id)
        record = reconcile.db_record(book, comments.get(outcome.book_id) or "", {})
        found = reconcile.verify_embedded(
            [(record, Path(outcome.path), outcome.format)]
        )
        for book_id, _title, fmt, fields in found:
            if not reconcile.format_limited(fmt, fields):
                rows.append({"book_id": book_id, "format": fmt, "fields": fields})
    return rows


def _print_flush_json(
    *,
    flushed=0,
    dates=0,
    identifiers=0,
    ncx=0,
    resized=0,
    queue_remaining=0,
    held=(),
    files=(),
    differs=(),
    receipt=None,
) -> int:
    emit_verb_json(
        {
            "results": {
                "flushed": flushed,
                "epub_dates_normalized": dates,
                "epub_identifiers_normalized": identifiers,
                "epub_ncx_normalized": ncx,
                "epub_sizes_resynced": resized,
                "queue_remaining": queue_remaining,
                **({"held": held} if held else {}),
                "files": list(files),
                "still_differs": list(differs),
                "receipt": receipt,
            }
        },
        indent=1,
        ensure_ascii=True,
    )
    return 0
