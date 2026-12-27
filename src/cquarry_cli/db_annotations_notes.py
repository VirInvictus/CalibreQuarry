"""The annotations and notes run verbs (#327)."""

from __future__ import annotations

import json
import sys
from datetime import datetime

from cquarry_cli.db_ops_common import _parse_csv_ids, _readonly_connect


def run_annotations_verbs(args) -> int:
    """``cquarry run annotations`` (issue #188, calibredb annotations
    parity): import (a calibre_annotation_collection v1 payload or a raw
    annotation list), remove by annotation row id, and the FTS reindex,
    through the engine's ``WritableCalibreDB`` tier.

    Dry run by default: a read-only plan over a ``mode=ro`` connection
    (the payload validated with the engine's own import validator, the
    book resolved, the row set listed), nothing written, exit 0.
    ``--apply`` takes the full rails (closed Calibre, out-of-tree
    ``--backup-dir``) and runs ONE engine call per verb. Usage doors
    (a malformed payload, an unknown book or row id, a half-specified
    import) exit 2 before anything opens; engine refusals at apply are
    exit 1 with the cause."""
    from cquarry_cli.cli import find_db

    db_path = find_db(getattr(args, "db", None))
    as_json = getattr(args, "format", None) == "json"
    quiet = bool(getattr(args, "quiet", False))

    import_selected = (
        getattr(args, "import_book", None) is not None
        or getattr(args, "import_format", None) is not None
        or getattr(args, "import_file", None) is not None
    )
    remove_selected = getattr(args, "remove_ids", None) is not None
    reindex_selected = bool(getattr(args, "reindex", False))
    actions = [s for s in (import_selected, remove_selected, reindex_selected) if s]
    if len(actions) != 1:
        print(
            "ERROR: run annotations takes exactly one action: "
            "--import-book/--import-format/--import-file (together), "
            "--remove-ids ID[,ID...], or --reindex.",
            file=sys.stderr,
        )
        return 2
    if import_selected and (
        getattr(args, "import_book", None) is None
        or not getattr(args, "import_format", None)
        or not getattr(args, "import_file", None)
    ):
        print(
            "ERROR: --import-book, --import-format, and --import-file travel together.",
            file=sys.stderr,
        )
        return 2

    # The read-only pre-checks and the dry-run plan read through one
    # mode=ro connection; nothing here writes.
    con = _readonly_connect(db_path)
    try:
        if import_selected:
            return _annotations_import(con, db_path, args, as_json=as_json, quiet=quiet)
        if remove_selected:
            return _annotations_remove(con, db_path, args, as_json=as_json, quiet=quiet)
        return _annotations_reindex(con, db_path, args, as_json=as_json, quiet=quiet)
    finally:
        con.close()


def _read_import_payload(raw_file: str) -> object:
    """The --import-file payload: '-' reads stdin, otherwise the file."""
    import sys as _sys

    if raw_file == "-":
        return json.loads(_sys.stdin.read())
    with open(raw_file, encoding="utf-8") as fh:
        return json.load(fh)


def _validate_annotation_entry(entry: object, position: int) -> str | None:
    """The raw-list pre-check (#271): the structural shape, plus a
    timestamp the engine can actually parse — ``datetime.fromisoformat``
    is the engine's own rule (``_annotation_datetime``), applied here so
    a dry run cannot plan an import the apply would refuse after the
    backup. The deep validation stays the engine's own, at apply, where
    it raises before writing. None means the entry has the shape of a
    live bookmark/highlight."""
    if not isinstance(entry, dict):
        return f"entry {position}: expected an object, got {type(entry).__name__}"
    kind = entry.get("type")
    if kind not in ("bookmark", "highlight"):
        return f"entry {position}: type must be 'bookmark' or 'highlight'"
    identity = "title" if kind == "bookmark" else "uuid"
    if not isinstance(entry.get(identity), str) or not entry[identity]:
        return f"entry {position}: missing the {kind} identity field ({identity})"
    if not isinstance(entry.get("timestamp"), str):
        return f"entry {position}: timestamp must be a string"
    try:
        datetime.fromisoformat(entry["timestamp"])
    except ValueError:
        return (
            f"entry {position}: timestamp {entry['timestamp']!r} is not an "
            "ISO instant the engine can parse"
        )
    return None


def _annotations_import(con, db_path, args, *, as_json: bool, quiet: bool) -> int:
    import sqlite3 as _sqlite3

    from cquarry.annotations import validate_annotation_collection
    from cquarry_cli import guards

    if getattr(args, "annot_book_ids", None) is not None:
        # The scope flag is the reindex door's; silence here would lie
        # (#267): the payload names its own book, so --ids can only
        # mislead. Refused before the payload is read.
        print("ERROR: --ids is a modifier of --reindex.", file=sys.stderr)
        return 2

    book_id = args.import_book
    fmt = str(args.import_format).strip().upper()
    try:
        payload = _read_import_payload(args.import_file)
    except (OSError, ValueError) as e:
        print(f"ERROR: could not read the import payload: {e}", file=sys.stderr)
        return 2

    skipped = 0
    if isinstance(payload, dict):
        try:
            annotations, skipped = validate_annotation_collection(payload, fmt)
        except ValueError as e:
            print(f"ERROR: invalid annotation collection: {e}", file=sys.stderr)
            return 2
    elif isinstance(payload, list):
        problems = [
            problem
            for position, entry in enumerate(payload, 1)
            if (problem := _validate_annotation_entry(entry, position)) is not None
        ]
        if problems:
            for line in problems[:10]:
                print(f"ERROR: {line}", file=sys.stderr)
            if len(problems) > 10:
                print(f"ERROR: ... and {len(problems) - 10} more", file=sys.stderr)
            return 2
        annotations = payload
    else:
        print(
            "ERROR: the import payload must be a collection object or an "
            f"annotation array, got {type(payload).__name__}.",
            file=sys.stderr,
        )
        return 2

    row = con.execute("SELECT title FROM books WHERE id = ?", (book_id,)).fetchone()
    if row is None:
        print(
            f"ERROR: unknown book id {book_id}: nothing to import into.",
            file=sys.stderr,
        )
        return 2

    kinds: dict[str, int] = {}
    for entry in annotations:
        kinds[entry.get("type", "?")] = kinds.get(entry.get("type", "?"), 0) + 1
    if not getattr(args, "apply", False):
        plan = {
            "book": book_id,
            "title": row[0],
            "format": fmt,
            "annotations": len(annotations),
            "skipped_format": skipped,
            "kinds": kinds,
        }
        if as_json:
            print(json.dumps({"plan": plan}, indent=2, ensure_ascii=False))
        elif not quiet:
            print(
                f"run annotations import plan: {len(annotations)} annotation(s) "
                f"into book {book_id} ({row[0]}) format {fmt}"
                + (f", {skipped} skipped (other format)" if skipped else "")
                + "."
            )
            print(
                "Dry run: nothing written. --apply with --backup-dir "
                "(outside the library, Calibre closed) imports."
            )
        return 0

    rc, _backup = guards.preflight_write_rails(
        db_path,
        backup_dir=getattr(args, "backup_dir", None),
        require_backup=True,
        context_label="--apply",
    )
    if rc:
        return rc

    from cquarry.write import WritableCalibreDB

    try:
        with WritableCalibreDB(db_path) as wdb:
            outcome = wdb.merge_annotations(book_id, fmt, payload)
    except _sqlite3.OperationalError as e:
        print(guards.format_lock_error(e), file=sys.stderr)
        return 1
    except ValueError as e:
        print(f"ERROR: the engine refused the import: {e}", file=sys.stderr)
        return 1
    if as_json:
        print(
            json.dumps({"book": book_id, "format": fmt, "outcome": outcome}, indent=2)
        )
    elif not quiet:
        skipped_note = (
            f", {outcome.get('skipped', 0)} skipped" if outcome.get("skipped") else ""
        )
        print(
            f"Imported {outcome.get('imported', 0)} annotation(s) into book "
            f"{book_id} ({outcome.get('unchanged', 0)} unchanged{skipped_note})."
        )
    return 0


def _annotations_remove(con, db_path, args, *, as_json: bool, quiet: bool) -> int:
    import sqlite3 as _sqlite3

    from cquarry_cli import guards

    if getattr(args, "annot_book_ids", None) is not None:
        # The scope flag is the reindex door's; silence here would lie.
        print("ERROR: --ids is a modifier of --reindex.", file=sys.stderr)
        return 2
    try:
        ids = _parse_csv_ids(args.remove_ids, "--remove-ids")
    except ValueError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2
    try:
        placeholders = ",".join("?" * len(ids))
        rows = con.execute(
            "SELECT id, book, format, annot_type, timestamp FROM annotations "
            f"WHERE id IN ({placeholders})",
            ids,
        ).fetchall()
    except _sqlite3.OperationalError as e:
        # A schema predating Calibre 6 has no annotations table at all.
        if "no such table" in str(e).lower():
            print(
                "ERROR: this library has no annotations table (its schema "
                "predates Calibre 6): nothing to remove.",
                file=sys.stderr,
            )
            return 1
        raise
    found = {row[0] for row in rows}
    unknown = [i for i in ids if i not in found]
    if unknown:
        print(
            f"ERROR: unknown annotation row id(s) {unknown}: nothing removed.",
            file=sys.stderr,
        )
        return 2

    if not getattr(args, "apply", False):
        plan = [
            {
                "id": r[0],
                "book": r[1],
                "format": r[2],
                "kind": r[3],
                "timestamp": r[4],
            }
            for r in rows
        ]
        if as_json:
            print(json.dumps({"plan": plan, "count": len(plan)}, indent=2))
        elif not quiet:
            print(f"run annotations remove plan: {len(plan)} annotation(s):")
            for r in rows:
                print(f"  [{r[0]}] book {r[1]} {r[2]} {r[3]} {str(r[4])[:10]}")
            print(
                "Dry run: nothing written. --apply with --backup-dir "
                "(outside the library, Calibre closed) removes."
            )
        return 0

    rc, _backup = guards.preflight_write_rails(
        db_path,
        backup_dir=getattr(args, "backup_dir", None),
        require_backup=True,
        context_label="--apply",
    )
    if rc:
        return rc

    from cquarry.write import WritableCalibreDB

    try:
        with WritableCalibreDB(db_path) as wdb:
            removed = wdb.delete_annotations(ids)
    except _sqlite3.OperationalError as e:
        print(guards.format_lock_error(e), file=sys.stderr)
        return 1
    except ValueError as e:
        # The engine's typed tier refusals (a schema without the
        # annotations table, an unsupported row shape).
        print(f"ERROR: the engine refused the removal: {e}", file=sys.stderr)
        return 1
    if as_json:
        print(json.dumps({"removed": removed}, indent=2))
    elif not quiet:
        print(f"Removed {removed} annotation(s).")
    return 0


def _engine_scopes_reindex() -> bool:
    """True when the installed engine scopes ``reindex_annotations``
    itself (cquarry 2.17.0, upstream #160): ``book_ids`` then limits the
    rebuild, not just the returned count. Older floors rebuild
    library-wide and ``book_ids`` only limits the count; the dry-run
    plan says which one apply will run (#267). An unparseable version
    describes the floor's semantics."""
    import cquarry

    try:
        major, minor = (int(p) for p in str(cquarry.__version__).split(".")[:2])
    except ValueError, AttributeError, IndexError:
        return False
    return (major, minor) >= (2, 17)


def _annotations_reindex(con, db_path, args, *, as_json: bool, quiet: bool) -> int:
    import sqlite3 as _sqlite3

    from cquarry_cli import guards

    raw_scope = getattr(args, "annot_book_ids", None)
    try:
        book_ids = _parse_csv_ids(raw_scope, "--ids") if raw_scope is not None else None
    except ValueError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2
    if book_ids:
        placeholders = ",".join("?" * len(book_ids))
        found = {
            r[0]
            for r in con.execute(
                f"SELECT id FROM books WHERE id IN ({placeholders})", book_ids
            ).fetchall()
        }
        unknown = [b for b in book_ids if b not in found]
        if unknown:
            print(f"ERROR: unknown book id(s) {unknown}.", file=sys.stderr)
            return 2

    try:
        if book_ids:
            # The reported count honors the scope (#267). What the
            # REBUILD itself covers depends on the engine: 2.17.0
            # (upstream #160) made book_ids scope the rebuild, older
            # floors rebuild library-wide and book_ids only limits the
            # count. The plan says which one apply will run.
            placeholders = ",".join("?" * len(book_ids))
            total = con.execute(
                f"SELECT COUNT(*) FROM annotations WHERE book IN ({placeholders})",
                book_ids,
            ).fetchone()[0]
        else:
            total = con.execute("SELECT COUNT(*) FROM annotations").fetchone()[0]
    except _sqlite3.OperationalError as e:
        if "no such table" in str(e).lower():
            total = 0
        else:
            raise
    rebuild_scoped = book_ids is not None and _engine_scopes_reindex()
    if not getattr(args, "apply", False):
        plan = {
            "annotations": total,
            "count_scope": book_ids,
            "rebuild_scope": "books" if rebuild_scoped else "library-wide",
        }
        if as_json:
            print(json.dumps({"plan": plan}, indent=2))
        elif not quiet:
            if rebuild_scoped:
                head = (
                    f"run annotations reindex plan: rebuild the annotation "
                    f"search indexes for books "
                    f"{', '.join(map(str, book_ids))}; {total} annotation(s) "
                    "in scope."
                )
            elif book_ids:
                head = (
                    f"run annotations reindex plan: rebuild both FTS tables "
                    f"library-wide (this engine's rebuild is always "
                    f"library-wide; --ids limits the reported count); "
                    f"{total} annotation(s) in count scope."
                )
            else:
                head = (
                    f"run annotations reindex plan: rebuild both FTS tables "
                    f"library-wide; {total} annotation(s) in the library."
                )
            print(head)
            print(
                "Dry run: nothing written. --apply with --backup-dir "
                "(outside the library, Calibre closed) reindexes."
            )
        return 0

    rc, _backup = guards.preflight_write_rails(
        db_path,
        backup_dir=getattr(args, "backup_dir", None),
        require_backup=True,
        context_label="--apply",
    )
    if rc:
        return rc

    from cquarry.write import WritableCalibreDB

    try:
        with WritableCalibreDB(db_path) as wdb:
            reindexed = wdb.reindex_annotations(book_ids)
    except _sqlite3.OperationalError as e:
        print(guards.format_lock_error(e), file=sys.stderr)
        return 1
    except ValueError as e:
        # The engine's typed refusals: a schema without the annotations
        # table, or FTS tables a never-indexed library has never built.
        print(f"ERROR: the engine refused the reindex: {e}", file=sys.stderr)
        return 1
    if as_json:
        print(json.dumps({"reindexed": reindexed}, indent=2))
    elif not quiet:
        print(f"Reindexed {reindexed} annotation(s).")
    return 0


def run_notes_verbs(args) -> int:
    """``cquarry run notes`` (issue #188): set or remove one entity note
    through the notes seam shipped in 4.21.0 (``writeops.NotesWriteOp``
    over cquarry's ``NotesWriter``; the engine dispatches through
    Calibre's own interpreter behind a whole-tree ``.calnotes/``
    snapshot, because the ``notes_fts`` triggers tokenize with Calibre's
    compiled C tokenizer).

    Dry run by default: ``preview_notes_write`` renders the engine's
    per-op preview rows read-only. ``--apply`` takes the notes rails:
    the mandatory out-of-tree ``--backup-dir`` receives the snapshot,
    the closed-Calibre guard holds, and a verification mismatch exits 1
    with the retained snapshot's restore path. A directive naming a
    FORBIDDEN_COLUMNS label refuses at the door (exit 2) like every
    column write; an engine plan refusal (no sidecar, unknown field or
    item) is exit 1."""
    from cquarry_cli.writeops import (
        notes_write_op,
        preview_notes_write,
        run_notes_write,
    )

    set_note = getattr(args, "set_note", None)
    remove_note = getattr(args, "remove_note", None)
    if (set_note is None) == (remove_note is None):
        print(
            "ERROR: run notes takes exactly one of --set-note FIELD ITEM FILE "
            "or --remove-note FIELD ITEM.",
            file=sys.stderr,
        )
        return 2

    def _item(raw: str) -> int | None:
        try:
            return int(raw)
        except ValueError:
            return None

    if set_note is not None:
        field, item_raw, doc_file = set_note
        item_id = _item(item_raw)
        if item_id is None:
            print(
                f"ERROR: --set-note ITEM_ID must be an integer, got {item_raw!r}.",
                file=sys.stderr,
            )
            return 2
        try:
            if doc_file == "-":
                doc = sys.stdin.read()
            else:
                with open(doc_file, encoding="utf-8") as fh:
                    doc = fh.read()
        except OSError as e:
            print(f"ERROR: could not read the note document: {e}", file=sys.stderr)
            return 2
        except UnicodeDecodeError as e:
            print(
                f"ERROR: the note document is not valid UTF-8: {e}. "
                "Save it as UTF-8 and retry.",
                file=sys.stderr,
            )
            return 2
        if doc == "":
            # The engine's delete sentinel is exactly the empty string
            # (#269): an empty redirect or an empty generated file would
            # silently plan a delete-and-retire. Removal is the explicit
            # --remove-note action's job.
            print(
                "ERROR: --set-note refuses an empty document: the engine "
                "reads an empty doc as a deletion. To remove the note, "
                "use --remove-note FIELD ITEM.",
                file=sys.stderr,
            )
            return 2
        directives = [{"colname": field, "item": item_id, "doc": doc}]
    else:
        field, item_raw = remove_note
        item_id = _item(item_raw)
        if item_id is None:
            print(
                f"ERROR: --remove-note ITEM_ID must be an integer, got {item_raw!r}.",
                file=sys.stderr,
            )
            return 2
        # The engine's delete shape: an empty doc removes the note (and
        # its resources ride the GC pass).
        directives = [{"colname": field, "item": item_id, "doc": ""}]

    try:
        op = notes_write_op(set_notes=directives)
    except ValueError as e:
        # The door: a FORBIDDEN_COLUMNS label or a malformed directive is
        # a usage refusal, the argument-door shape.
        print(f"ERROR: {e}", file=sys.stderr)
        return 2

    db_path = getattr(args, "db", None)
    from cquarry_cli.cli import find_db

    db_path = find_db(db_path)
    as_json = getattr(args, "format", None) == "json"
    quiet = bool(getattr(args, "quiet", False))

    if getattr(args, "apply", False) and not getattr(args, "backup_dir", None):
        # The seam validates whatever directory it is GIVEN, so the
        # missing-directory door is the verb's: passing run_notes_write a
        # falsy backup_dir would snapshot into the literal path "None".
        print(
            "ERROR: run notes --apply requires --backup-dir (outside the "
            "library): the notes pass snapshots .calnotes there.",
            file=sys.stderr,
        )
        return 2

    if not getattr(args, "apply", False):
        try:
            rows = preview_notes_write(db_path, op)
        except ValueError as e:
            # The engine's plan refusals surface here too (no sidecar, a
            # non-canon colname, an unknown item): exit 1 with the cause,
            # the seam's own shape for plan-time refusals.
            print(f"ERROR: {e}", file=sys.stderr)
            return 1
        if as_json:
            print(json.dumps({"plan": rows}, indent=2, ensure_ascii=False))
        elif not quiet:
            action = "set" if set_note is not None else "remove"
            print(f"run notes {action} plan ({len(rows)} op row(s)):")
            for row in rows:
                print(f"  {json.dumps(row, ensure_ascii=False, default=str)}")
            print(
                "Dry run: nothing written. --apply with --backup-dir "
                "(outside the library, Calibre closed) applies."
            )
        return 0

    if as_json:
        # JSON callers get the engine's planned op rows beside the rc; the
        # seam's human report (per-op statuses and the snapshot path)
        # stays a non-JSON render, so machine output stays parseable.
        try:
            rows = preview_notes_write(db_path, op)
        except ValueError:
            rows = []
        rc = run_notes_write(
            db_path, op, backup_dir=getattr(args, "backup_dir", None), quiet=True
        )
        # #307: --quiet silences chatter, never the JSON payload (the
        # dry-run branch above already emits under --quiet).
        if rc == 0:
            print(
                json.dumps(
                    {
                        "op": "set" if set_note is not None else "remove",
                        "ops": rows,
                        "applied": True,
                    },
                    indent=2,
                    ensure_ascii=False,
                    default=str,
                )
            )
        return rc

    return run_notes_write(
        db_path, op, backup_dir=getattr(args, "backup_dir", None), quiet=quiet
    )
