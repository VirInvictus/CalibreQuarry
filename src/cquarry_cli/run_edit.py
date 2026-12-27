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

import contextlib
import json
import math
import os
import shlex
import subprocess
import sys
import tempfile
from datetime import datetime

from cquarry_cli.targets import selector_problem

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
    """The editor command, or None when neither variable names one.
    Raises ValueError for a value the shell grammar cannot split."""
    # $VISUAL/$EDITOR only (#330's shape): guessing an editor would
    # launch an interactive program a script cannot drive.
    for key in ("VISUAL", "EDITOR"):
        value = os.environ.get(key, "")
        if not value.strip():
            continue
        try:
            argv = shlex.split(value)
        except ValueError as e:
            raise ValueError(f"${key} is not a usable command ({e})") from None
        if not argv[0]:
            raise ValueError(f"${key} is not a usable command (empty program name)")
        return argv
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
        if isinstance(raw_id, bool):
            raise ValueError(f"book id {raw_id!r} is not an integer")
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
            if field == "series_index" and isinstance(new, bool):
                # True == 1.0, so this has to precede the equality test
                raise ValueError(f"book {bid}: series_index must be a number")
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
            if field in ("authors", "tags", "languages"):
                if not isinstance(new, list) or not all(
                    isinstance(item, str) for item in new
                ):
                    raise ValueError(
                        f"book {bid}: {field} must be a JSON array of strings"
                    )
            elif field != "series_index" and not isinstance(new, str):
                raise ValueError(f"book {bid}: {field} must be a JSON string")
            if field == "pubdate" and new:
                try:
                    datetime.fromisoformat(new)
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


def _preflight(db_path: str, args, *, backup: bool) -> int:
    from cquarry_cli import guards

    rc, _backup = guards.preflight_write_rails(
        db_path,
        backup_dir=getattr(args, "backup_dir", None),
        require_backup=True,
        make_backup_now=backup,
        context_label="--apply",
        missing_backup_message=(
            "ERROR: run edit --apply requires --backup-dir (outside the library)."
        ),
    )
    return rc


def dispatch_edit(args) -> int:
    """The ``run edit`` door: usage checks (exit 2 before anything
    opens), the read-only buffer, the editor, validation, the diff, and
    the dry-run/apply lifecycle."""
    from cquarry_cli.cli import find_db

    if args.plan is not None or args.export is not None:
        from cquarry_cli.run_editplan import dispatch_edit_plan

        return dispatch_edit_plan(args)
    if args.expect is not None:
        print("ERROR: run edit --expect goes with --plan.", file=sys.stderr)
        return 2
    ids_raw = getattr(args, "ids", None)
    search = getattr(args, "search", None)
    problem = selector_problem(search, ids_raw)
    if (search is None) == (ids_raw is None):
        problem = "takes exactly one of --ids or --search"
    if problem:
        print(f"ERROR: run edit: {problem}.", file=sys.stderr)
        return 2
    apply = bool(getattr(args, "apply", False))
    try:
        fields = parse_fields(getattr(args, "fields", None))
    except ValueError as e:
        print(f"ERROR: {e}.", file=sys.stderr)
        return 2

    if not sys.stdin.isatty():
        print(
            "ERROR: run edit launches $EDITOR and needs a terminal; "
            "scripts should use --export and --plan, or the set verbs.",
            file=sys.stderr,
        )
        return 2
    try:
        editor = _editor_argv()
    except ValueError as e:
        print(f"ERROR: {e}.", file=sys.stderr)
        return 2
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
        if apply:
            # Every rail that can refuse does so before the editor opens;
            # a refusal afterwards would throw the session's edits away.
            rc = _preflight(db_path, args, backup=False)
            if rc:
                return rc
        with CalibreDB(db_path) as db:
            try:
                ids = resolve_ids(db, ids_raw, search)
            except ParseException as e:
                print(
                    f"ERROR: could not parse the search expression: {e}",
                    file=sys.stderr,
                )
                return 1
            except ValueError as e:
                print(f"ERROR: {e}", file=sys.stderr)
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
        except (json.JSONDecodeError, UnicodeDecodeError) as e:
            print(
                f"ERROR: the edited buffer is not valid JSON ({e}); nothing written.",
                file=sys.stderr,
            )
            return 2
    finally:
        with contextlib.suppress(FileNotFoundError):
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

    try:
        collected = [row[2:] for row in build_actions(changes, original)]
    except ValueError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2
    rc = _preflight(db_path, args, backup=True)
    if rc:
        return rc
    rc = writeops.run_write_batch(
        db_path,
        collected,
        quiet=bool(getattr(args, "quiet", False)),
    )
    if rc == 0 and not getattr(args, "quiet", False):
        print(
            f"Edited {len(changes)} field(s) across {len({c[0] for c in changes})} book(s)."
        )
    return rc


def parse_fields(raw: str | None) -> list[str]:
    """``--fields`` as a list, every editable field when it is absent."""
    if raw is None:
        return list(_EDITABLE_FIELDS)
    # a duplicate edits twice
    fields = list(dict.fromkeys(f.strip() for f in raw.split(",") if f.strip()))
    unknown = [f for f in fields if f not in _EDITABLE_FIELDS]
    if unknown:
        raise ValueError(
            "--fields names unknown or non-editable field(s): "
            + ", ".join(unknown)
            + f"; editable: {', '.join(_EDITABLE_FIELDS)}"
        )
    if not fields:
        raise ValueError("--fields names no fields")
    return fields


def resolve_ids(db, ids_raw: str | None, search: str | None) -> list[int]:
    """The target set, sorted. Raises ValueError for a bad or unknown id and
    ParseException for a search that doesn't parse."""
    problem = selector_problem(search, ids_raw)
    if problem:
        raise ValueError(problem)
    if search is not None:
        from cquarry_cli.restrict import evaluate_search

        ids = sorted(evaluate_search(db, search))
    else:
        try:
            ids = sorted({int(x) for x in str(ids_raw).split(",") if x.strip()})
        except ValueError:
            raise ValueError(
                "--ids expects comma-separated integer book ids."
            ) from None
    known = db.all_ids()
    unknown = [str(i) for i in ids if i not in known]
    if unknown:
        raise ValueError(
            "--ids names book(s) missing from the library: " + ", ".join(unknown[:8])
        )
    return ids


def build_actions(changes, original) -> list[tuple]:
    """``(book_id, fields, label, action)`` rows for the validated changes."""
    from cquarry_cli import writeops

    # A renamed series and its new index are one engine call. Separately,
    # their order decided which value survived.
    edited_index = {
        bid: value for bid, field, value in changes if field == "series_index"
    }
    renamed = {bid for bid, field, _value in changes if field == "series"}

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
            index = edited_index.get(book_id, original[book_id].get("series_index"))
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

    rows = []
    for bid, field, value in changes:
        if field == "series_index" and bid in renamed:
            continue
        covers = (field,)
        if field == "series" and bid in edited_index:
            covers = ("series", "series_index")
        rows.append((bid, covers, f"edit book {bid} {field}", build(bid, field, value)))
    return rows


class _BufferView:
    """A minimal mapping over the already-fetched rows so the buffer
    builder reads without re-opening the database."""

    def __init__(self, rows: dict):
        self._rows = rows

    def get_book(self, bid):
        return self._rows.get(bid) or {}
