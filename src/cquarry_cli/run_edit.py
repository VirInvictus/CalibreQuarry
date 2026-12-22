"""The ``run edit`` verb (#330, beets-edit inspired, Option A): one
``$EDITOR`` session over a target set's metadata, a per-field diff
review, and one ``batch()`` behind the standard write rails.

The buffer is stdlib JSON (one object per book, keyed by the immutable
``id``); the editable vocabulary is title, authors, publisher, pubdate,
series, series_index, tags, languages -- the NON-NEGOTIABLES columns
are refused by label like every other door, and ``id`` edits are
ignored-with-a-note (the buffer's ids only SELECT books). Validation
failures are clean exit 2s naming the field; the verb never half-writes
(the apply pass is one ``run_write_batch``)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile

_EDITABLE_FIELDS = (
    "title",
    "authors",
    "publisher",
    "pubdate",
    "series",
    "series_index",
    "tags",
    "languages",
)


def _editor_argv() -> list[str] | None:
    import shlex

    # $VISUAL/$EDITOR only (#330's shape): guessing an editor would
    # launch an interactive program a script cannot drive.
    for key in ("VISUAL", "EDITOR"):
        value = os.environ.get(key)
        if value:
            return shlex.split(value)
    return None


def _book_buffer(db, ids: list[int], fields: list[str]) -> str:
    books = []
    for bid in ids:
        book = db.get_book(bid)
        row = {"id": bid}
        for field in fields:
            value = book.get(field)
            row[field] = list(value) if isinstance(value, (list, tuple)) else value
        books.append(row)
    return json.dumps(books, indent=2, ensure_ascii=False, default=str) + "\n"


def _validate(edited: list, original: dict[int, dict], fields: list[str]):
    """Returns (actions_spec, notes): the per-book field changes as
    (book_id, field, new_value) triples, plus ignored-edit notes. Raises
    ValueError on shape or vocabulary problems."""
    if not isinstance(edited, list):
        raise ValueError("the buffer must be a JSON array of book objects")
    changes: list[tuple[int, str, object]] = []
    notes: list[str] = []
    seen: set[int] = set()
    for entry in edited:
        if not isinstance(entry, dict):
            raise ValueError("every buffer entry must be a JSON object")
        raw_id = entry.get("id")
        if raw_id is None:
            raise ValueError("every buffer entry needs an id")
        try:
            bid = int(raw_id)
        except TypeError, ValueError:
            raise ValueError(f"book id {raw_id!r} is not an integer") from None
        if bid in seen:
            raise ValueError(f"duplicate buffer entry for book {bid}")
        seen.add(bid)
        if bid not in original:
            raise ValueError(f"book {bid} was not in the target set; ids only select")
        injected = sorted(set(entry) - set(fields) - {"id"})
        if injected:
            raise ValueError(
                "non-editable field(s) in the buffer: "
                + ", ".join(injected)
                + "; the NON-NEGOTIABLES and engine identity fields are "
                "never editable through this door"
            )
        for field in fields:
            if field not in entry:
                continue
            new = entry[field]
            old = original[bid].get(field)
            old_norm = list(old) if isinstance(old, (list, tuple)) else old
            new_norm = list(new) if isinstance(new, (list, tuple)) else new
            if new_norm == old_norm:
                continue
            if new is None:
                # a CHANGED-to-null field (an untouched null stayed equal
                # above): clearing is the clear verbs' job
                raise ValueError(
                    f"book {bid}: {field} is null; clear it with the "
                    "clear verbs (--batch-clear-*, --remove-*) instead"
                )
            if field in ("authors", "tags", "languages") and not isinstance(new, list):
                raise ValueError(
                    f"book {bid}: {field} must be a JSON array of strings"
                    " (a bare string would commit one tag per character)"
                )
            if field == "pubdate" and str(new):
                from datetime import datetime

                try:
                    datetime.fromisoformat(str(new))
                except ValueError:
                    raise ValueError(
                        f"book {bid}: pubdate {new!r} is not an ISO date"
                        " (calibre stores unparseable dates as the unset"
                        " sentinel)"
                    ) from None
            if field == "series_index":
                try:
                    new = float(new)
                except TypeError, ValueError:
                    raise ValueError(
                        f"book {bid}: series_index must be a number"
                    ) from None
                import math

                if not math.isfinite(new):
                    raise ValueError(
                        f"book {bid}: series_index must be a finite number"
                    )
            changes.append((bid, field, new))
    return changes, notes


def _diff_lines(changes, original) -> list[str]:
    lines = []
    for bid, field, new in changes:
        old = original[bid].get(field)
        title = original[bid].get("title") or f"book {bid}"
        old_disp = (
            " & ".join(old) if field == "authors" and isinstance(old, list) else old
        )
        new_disp = (
            " & ".join(new) if field == "authors" and isinstance(new, list) else new
        )
        lines.append(f"  book {bid} ({title}):")
        lines.append(f"    {field}: {old_disp!r} -> {new_disp!r}")
    return lines


def dispatch_edit(args) -> int:
    """The ``run edit`` door: usage checks (exit 2 before anything
    opens), the read-only buffer, the editor, validation, the diff, and
    the dry-run/apply lifecycle."""
    from cquarry_cli.cli import find_db

    ids_raw = getattr(args, "ids", None)
    search = getattr(args, "search", None)
    if bool(ids_raw) == bool(search):
        print(
            "ERROR: run edit takes exactly one of --ids or --search.", file=sys.stderr
        )
        return 2
    apply = bool(getattr(args, "apply", False))
    fields_opt = getattr(args, "fields", None)
    if fields_opt:
        requested = [f.strip() for f in fields_opt.split(",") if f.strip()]
        requested = list(dict.fromkeys(requested))  # a duplicate edits twice
        unknown = [f for f in requested if f not in _EDITABLE_FIELDS]
        if unknown:
            print(
                "ERROR: --fields names unknown or non-editable field(s): "
                + ", ".join(unknown)
                + f"; editable: {', '.join(_EDITABLE_FIELDS)}.",
                file=sys.stderr,
            )
            return 2
        fields = requested
    else:
        fields = list(_EDITABLE_FIELDS)

    if not sys.stdin.isatty():
        print(
            "ERROR: run edit launches $EDITOR and needs a terminal; "
            "scripts should use the set-verb doors.",
            file=sys.stderr,
        )
        return 2
    editor = _editor_argv()
    if editor is None:
        print(
            "ERROR: no editor to launch; set $VISUAL or $EDITOR.",
            file=sys.stderr,
        )
        return 2

    from cquarry.db import CalibreDB
    from cquarry.search import ParseException

    try:
        db_path = find_db(getattr(args, "db", None))
        with CalibreDB(db_path) as db:
            if search:
                from cquarry_cli.restrict import evaluate_search

                try:
                    ids = sorted(evaluate_search(db, search))
                except ParseException as e:
                    print(
                        f"ERROR: could not parse the search expression: {e}",
                        file=sys.stderr,
                    )
                    return 1
            else:
                try:
                    ids = sorted({int(x) for x in str(ids_raw).split(",") if x.strip()})
                except ValueError:
                    print(
                        "ERROR: --ids expects comma-separated integer book ids.",
                        file=sys.stderr,
                    )
                    return 2
            known = db.all_ids()
            unknown = [str(i) for i in ids if i not in known]
            if unknown:
                print(
                    "ERROR: --ids names book(s) missing from the library: "
                    + ", ".join(unknown[:8]),
                    file=sys.stderr,
                )
                return 2
            if not ids:
                print("No books matched the selection: nothing to edit.")
                return 0
            rows = {bid: db.get_book(bid) for bid in ids}
    except FileNotFoundError:
        print("ERROR: no calibre library found.", file=sys.stderr)
        return 2

    original = {}
    for bid, book in rows.items():
        original[bid] = {field: book.get(field) for field in fields}
        if "series" in original[bid] and "series_index" not in original[bid]:
            original[bid]["series_index"] = book.get("series_index")

    fd, buffer_path = tempfile.mkstemp(suffix=".json", prefix="cquarry-edit-")
    os.close(fd)
    try:
        with open(buffer_path, "w", encoding="utf-8") as f:
            f.write(_book_buffer(_BufferView(rows), ids, fields))
        proc = subprocess.run([*editor, buffer_path])
        if proc.returncode != 0:
            print(f"ERROR: the editor exited {proc.returncode}.", file=sys.stderr)
            return 1
        try:
            with open(buffer_path, encoding="utf-8") as f:
                edited = json.load(f)
        except json.JSONDecodeError as e:
            print(
                f"ERROR: the edited buffer is not valid JSON ({e}); nothing written.",
                file=sys.stderr,
            )
            return 2
    finally:
        os.unlink(buffer_path)

    try:
        changes, _notes = _validate(edited, original, fields)
    except ValueError as e:
        print(f"ERROR: {e}; nothing written.", file=sys.stderr)
        return 2
    if not changes:
        print("No changes: the buffer matched the library. Nothing written.")
        return 0

    from cquarry_cli import writeops

    if not apply:
        print(f"run edit plan ({len(changes)} change(s)):")
        for line in _diff_lines(changes, original):
            print(line)
        print(
            "Dry run: nothing executed. --apply with --backup-dir "
            "(outside the library, Calibre closed) runs it."
        )
        return 0

    from cquarry_cli import guards

    rc, _backup = guards.preflight_write_rails(
        find_db(getattr(args, "db", None)),
        backup_dir=getattr(args, "backup_dir", None),
        require_backup=True,
        context_label="--apply",
        missing_backup_message=(
            "ERROR: run edit --apply requires --backup-dir (outside the library)."
        ),
    )
    if rc:
        return rc

    def build(book_id: int, field: str, value):
        if field == "title":
            return writeops.action_set_title(book_id, str(value), quiet=True)
        if field == "authors":
            return writeops.action_set_authors(
                book_id, [str(a) for a in value], quiet=True
            )
        if field == "publisher":
            return writeops.action_set_publisher(book_id, str(value), quiet=True)
        if field == "pubdate":
            return writeops.action_set_pubdate(book_id, str(value), quiet=True)
        if field == "series":
            index = original[book_id].get("series_index")
            return writeops.action_set_series(book_id, str(value), index, quiet=True)
        if field == "series_index":
            return writeops.action_set_series_index(book_id, float(value), quiet=True)
        if field == "tags":
            return writeops.action_set_tags(
                book_id, [str(t) for t in value], quiet=True
            )
        if field == "languages":
            return writeops.action_set_languages(
                book_id, [str(x) for x in value], quiet=True
            )
        raise ValueError(f"uneditable field {field!r}")

    collected = []
    for bid, field, value in changes:
        try:
            collected.append((f"edit book {bid} {field}", build(bid, field, value)))
        except ValueError as e:
            print(f"ERROR: {e}", file=sys.stderr)
            return 2
    rc = writeops.run_write_batch(
        find_db(getattr(args, "db", None)),
        collected,
        quiet=bool(getattr(args, "quiet", False)),
    )
    if rc == 0 and not getattr(args, "quiet", False):
        print(
            f"Edited {len(changes)} field(s) across {len({c[0] for c in changes})} book(s)."
        )
    return rc


class _BufferView:
    """A minimal mapping over the already-fetched rows so the buffer
    builder reads without re-opening the database."""

    def __init__(self, rows: dict):
        self._rows = rows

    def get_book(self, bid):
        return self._rows.get(bid) or {}
