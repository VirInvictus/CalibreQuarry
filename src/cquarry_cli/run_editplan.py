"""``run edit --export`` and ``run edit --plan`` (#373): the editor verb's
JSON buffer as a file, for scripts.

An exported plan holds the selected books twice: ``original`` is the baseline
a later run compares with the library, ``books`` is the copy to edit. The dry
run executes the edits on the engine's isolated snapshot, so it reports what
an apply would do, books outside the plan included. An apply repeats that
snapshot, then commits one batch that starts by re-reading the baseline under
the write lock."""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import sys

from cquarry_cli.db_ops_common import emit_verb_json, verb_format
from cquarry_cli.run_edit import (
    _EDITABLE_FIELDS,
    _diff_lines,
    _preflight,
    _validate,
    build_actions,
    has_selection,
    parse_fields,
    selected_ids,
    selection_problem,
)

SCHEMA_VERSION = 1

_PLAN_KEYS = {"schema_version", "fields", "original", "books"}
_LIST_FIELDS = ("authors", "tags", "languages")
#: Fields stored as one shared row per name, whatever its case.
_SHARED_FIELDS = ("authors", "tags", "series", "publisher")


class PlanError(Exception):
    """A refusal with a stable code for the JSON report."""

    def __init__(self, code: str, message: str, *, rc: int = 2, books=()):
        super().__init__(message)
        self.code, self.rc, self.books = code, rc, list(books)


def _listed(ids) -> str:
    ids = list(ids)
    more = f" and {len(ids) - 8} more" if len(ids) > 8 else ""
    return ", ".join(str(i) for i in ids[:8]) + more


def _snapshot(db, ids, fields) -> dict[int, dict]:
    """The books' current values as JSON reads them back."""
    rows = {}
    for bid in ids:
        book = db.get_book(bid)
        row = {}
        for field in fields:
            value = book.get(field)
            if field in _LIST_FIELDS:
                value = list(value or ())
            row[field] = value
        rows[bid] = json.loads(json.dumps(row, default=str))
    return rows


def _unique_keys(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        seen = set()
        repeated = next(k for k, _ in pairs if k in seen or seen.add(k))
        raise ValueError(f"the key {repeated!r} appears twice in one object")
    return data


def _load(path: str):
    try:
        if path == "-":
            return json.load(sys.stdin, object_pairs_hook=_unique_keys)
        with open(path, encoding="utf-8") as stream:
            return json.load(stream, object_pairs_hook=_unique_keys)
    except OSError as e:
        raise PlanError("unreadable", f"--plan: {e}") from None
    except (ValueError, RecursionError) as e:
        raise PlanError("invalid_json", f"--plan: not usable JSON ({e})") from None


def _entries(rows, name: str) -> dict[int, dict]:
    """A plan list keyed by book id."""
    if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
        raise PlanError("invalid_plan", f"{name!r} must be a list of book objects")
    found: dict[int, dict] = {}
    for row in rows:
        bid = row.get("id")
        if type(bid) is not int:
            raise PlanError("invalid_plan", f"{name!r}: {bid!r} is not a book id")
        if bid in found:
            raise PlanError(
                "duplicate_ids", f"{name!r}: book {bid} is listed twice", books=[bid]
            )
        found[bid] = row
    return found


def _rows_from_map(data: dict) -> list[dict]:
    """``{"42": {...}}`` or, for tags alone, ``{"42": ["Tag"]}``."""
    rows = []
    for key, value in data.items():
        if not (key.isascii() and key.isdigit() and str(int(key)) == key):
            raise PlanError(
                "invalid_plan",
                f"unknown key {key!r}; expected an exported plan, a list of "
                "books, or an object keyed by book id",
            )
        if isinstance(value, list):
            value = {"tags": value}
        if not isinstance(value, dict) or "id" in value:
            raise PlanError(
                "invalid_plan", f"book {key}: expected its fields or a list of tags"
            )
        rows.append({"id": int(key)} | value)
    return rows


def _read_plan(data) -> tuple[list[str], dict[int, dict], list[dict]]:
    """An exported plan's fields, baseline and edited books."""
    if data.keys() != _PLAN_KEYS:
        odd = sorted(data.keys() ^ _PLAN_KEYS)
        raise PlanError("invalid_plan", f"missing or unknown key(s): {', '.join(odd)}")
    version = data["schema_version"]
    if type(version) is not int or version != SCHEMA_VERSION:
        raise PlanError("invalid_plan", f"unsupported schema_version {version!r}")
    fields = data["fields"]
    if (
        not isinstance(fields, list)
        or not fields
        or not all(isinstance(f, str) for f in fields)
        or len(set(fields)) != len(fields)
    ):
        raise PlanError("invalid_plan", "'fields' must list each field once")
    unknown = [f for f in fields if f not in _EDITABLE_FIELDS]
    if unknown:
        raise PlanError(
            "unknown_field",
            f"unknown or non-editable field(s): {', '.join(unknown)}; "
            f"editable: {', '.join(_EDITABLE_FIELDS)}",
        )
    original = _entries(data["original"], "original")
    for bid, row in original.items():
        if row.keys() != {"id", *fields}:
            raise PlanError(
                "invalid_plan",
                f"'original' must hold exactly the plan's fields for book {bid}",
                books=[bid],
            )
    return (
        fields,
        {b: {f: r[f] for f in fields} for b, r in original.items()},
        data["books"],
    )


def _check_values(changes) -> None:
    """Refuse values the engine would reject, trim or merge."""
    spellings: dict[tuple[str, str], tuple[str, int]] = {}
    for bid, field, new in changes:
        values = new if field in _LIST_FIELDS else [new]
        if field in _LIST_FIELDS:
            seen = set()
            for item in new:
                problem = None
                if not item.strip():
                    problem = "an empty name"
                elif item != item.strip():
                    problem = f"spaces around {item!r}"
                elif field == "tags" and "," in item:
                    problem = f"a comma in {item!r}; Calibre reads that as two tags"
                elif item.lower() in seen:
                    problem = f"{item!r} twice"
                if problem:
                    raise PlanError(
                        "invalid_value",
                        f"book {bid}: {field} has {problem}",
                        books=[bid],
                    )
                seen.add(item.lower())
            if field == "authors" and not new:
                raise PlanError(
                    "invalid_value", f"book {bid}: authors is empty", books=[bid]
                )
        elif field == "title" and not new.strip():
            raise PlanError("invalid_value", f"book {bid}: title is empty", books=[bid])
        elif field in ("title", "publisher", "series") and new != new.strip():
            raise PlanError(
                "invalid_value",
                f"book {bid}: {field} has spaces around {new!r}",
                books=[bid],
            )
        if field not in _SHARED_FIELDS:
            continue
        for item in values:
            first, other = spellings.setdefault((field, item.lower()), (item, bid))
            if first != item:
                raise PlanError(
                    "invalid_value",
                    f"{field}: book {other} has {first!r} and book {bid} has "
                    f"{item!r}; Calibre keeps one spelling",
                    books=[other, bid],
                )


def _check_current(db, original, fields) -> None:
    known = db.all_ids()
    gone = [bid for bid in original if bid not in known]
    if gone:
        raise PlanError(
            "stale",
            f"no longer in the library: book(s) {_listed(gone)}; export again",
            rc=1,
            books=gone,
        )
    now = _snapshot(db, original, fields)
    stale = [bid for bid, row in original.items() if now[bid] != row]
    if stale:
        raise PlanError(
            "stale",
            f"changed since the plan was exported: book(s) {_listed(stale)}; "
            "export again",
            rc=1,
            books=stale,
        )


@contextlib.contextmanager
def _relayed():
    """Collect what a shared helper prints to stderr, and still print it."""
    caught = io.StringIO()
    try:
        with contextlib.redirect_stderr(caught):
            yield caught
    finally:
        sys.stderr.write(caught.getvalue())


def _refusal(code: str, caught, rc: int) -> PlanError:
    text = " ".join(caught.getvalue().split()).removeprefix("ERROR: ")
    error = PlanError(code, text or "refused", rc=rc)
    error.printed = True
    return error


def _kept_indexes(db, changes, fields) -> dict[int, float]:
    """The series numbers a plan without ``series_index`` has to keep: the
    engine resets the number of a book whose series changes."""
    if "series_index" in fields:
        return {}
    return {
        bid: db.get_book(bid)["series_index"]
        for bid, field, _new in changes
        if field == "series"
    }


def _plan_id(rows, preview) -> str:
    cascade = {
        str(i): preview["books"].get(str(i)) for i in preview["cascade_book_ids"]
    }
    text = json.dumps([rows, cascade], sort_keys=True, default=str)
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def _export(args, db, fields) -> int:
    from cquarry_cli.output import open_output

    ids = selected_ids(args, db)
    if args.from_pick and not ids:
        if not getattr(args, "quiet", False):
            print("Nothing chosen. Nothing written.", file=sys.stderr)
        return 0
    rows = [{"id": bid} | row for bid, row in _snapshot(db, ids, fields).items()]
    plan = {
        "schema_version": SCHEMA_VERSION,
        "fields": fields,
        "original": rows,
        "books": rows,
    }
    target = None if args.export == "-" else args.export
    with open_output(target, db.db_path) as (stream, path):
        json.dump(plan, stream, indent=2, ensure_ascii=False)
        stream.write("\n")
    if path and not getattr(args, "quiet", False):
        print(f"Exported {len(rows)} book(s) to {path}", file=sys.stderr)
    return 0


def _usage(args) -> None:
    problem = selection_problem(args)
    if problem:
        raise PlanError("usage", problem)
    if args.plan is not None and args.from_pick:
        raise PlanError(
            "usage", "--plan doesn't take --from-pick; name its books with --ids"
        )
    if args.plan == "-" and (args.ids or "").strip() == "-":
        raise PlanError("usage", "--plan - and --ids - can't both read standard input")
    if args.export is not None:
        if not args.export.strip():
            raise PlanError(
                "usage", "--export is blank; name a file, or - for standard output"
            )
        if args.plan is not None:
            raise PlanError("usage", "--export and --plan can't be used together")
        for flag in ("apply", "backup_dir", "expect"):
            if getattr(args, flag, None) not in (None, False):
                name = flag.replace("_", "-")
                raise PlanError("usage", f"--export doesn't take --{name}")
        if not has_selection(args):
            raise PlanError(
                "usage", "--export takes exactly one of --ids, --search, or --from-pick"
            )


def _resolve(args, db):
    """The fields, baseline and validated changes for ``--plan``."""
    data = _load(args.plan)
    selected = has_selection(args)
    sealed = isinstance(data, dict) and bool(data.keys() & _PLAN_KEYS)
    if sealed:
        if selected or args.fields is not None:
            raise PlanError(
                "usage",
                "an exported plan names its own books and fields; leave out "
                "--ids, --search and --fields",
            )
        fields, original, books = _read_plan(data)
        _check_current(db, original, fields)
    else:
        if not selected:
            raise PlanError(
                "usage",
                "a plan without 'original' needs --ids or --search to name its books",
            )
        if getattr(args, "apply", False) and args.expect is None:
            raise PlanError(
                "usage",
                "a plan without 'original' can't show that the library is "
                "unchanged; --apply needs --expect with the dry run's plan id",
            )
        try:
            fields = parse_fields(args.fields)
        except ValueError as e:
            raise PlanError("unknown_field", str(e)) from None
        ids = selected_ids(args, db)
        original = _snapshot(db, ids, fields)
        books = _rows_from_map(data) if isinstance(data, dict) else data
    entries = _entries(books, "books")
    extra = sorted(entries.keys() - original.keys())
    if extra:
        raise PlanError(
            "extra_ids", f"not in the target set: book(s) {_listed(extra)}", books=extra
        )
    missing = sorted(original.keys() - entries.keys())
    if missing:
        raise PlanError(
            "missing_ids",
            f"missing from the plan: book(s) {_listed(missing)}",
            books=missing,
        )
    for bid, row in entries.items():
        unknown = sorted(row.keys() - {"id", *fields})
        if unknown:
            raise PlanError(
                "unknown_field",
                f"book {bid}: unknown or non-editable field(s): {', '.join(unknown)}",
                books=[bid],
            )
    try:
        changes, _notes = _validate(books, original, fields)
    except (ValueError, OverflowError) as e:
        raise PlanError("invalid_value", str(e)) from None
    _check_values(changes)
    return fields, original, changes


def _preview(db_path, actions) -> dict:
    from cquarry_cli.preview import preview_pass, run_action

    def work(handle):
        return [
            run_action(handle, label, action) | {"book_id": bid}
            for bid, _fields, label, action in actions
        ]

    with _relayed() as caught:
        rc, rows, payload = preview_pass(db_path, work, context_label="run edit --plan")
    if rc:
        raise _refusal("refused", caught, rc)
    failed = [row for row in rows if row["status"] not in ("applied", "already-so")]
    if failed:
        raise PlanError(
            "invalid_value",
            "; ".join(f"{row['verb']}: {row['detail']}" for row in failed[:8]),
            books=sorted({row["book_id"] for row in failed}),
        )
    return payload


def _apply(args, db_path, original, changes, fields, kept, actions) -> dict:
    """Commit the batch; returns each (book, field)'s status."""
    from cquarry.db import CalibreDB

    from cquarry_cli import writeops

    statuses: dict[tuple[int, str], str] = {}
    stale: list[PlanError] = []

    def baseline(_wdb):
        # The batch holds the write lock, so this read can't go stale.
        with CalibreDB(db_path) as db:
            try:
                _check_current(db, original, fields)
                now = _kept_indexes(db, changes, fields)
                moved = [bid for bid in kept if now[bid] != kept[bid]]
                if moved:
                    raise PlanError(
                        "stale",
                        "the series number changed while this was running: "
                        f"book(s) {_listed(moved)}",
                        rc=1,
                        books=moved,
                    )
            except PlanError as e:
                stale.append(e)
                raise ValueError(str(e)) from None
        return 0, "already-so"

    def recorded(bid, covers, action):
        def run(wdb):
            rc, status = action(wdb)
            statuses.update({(bid, field): status or "applied" for field in covers})
            return rc, status

        return run

    with _relayed() as caught:
        rc = _preflight(db_path, args, backup=True)
    if rc:
        raise _refusal("refused", caught, rc)
    batch = [("check the plan's baseline", baseline)]
    batch += [(label, recorded(b, f, action)) for b, f, label, action in actions]
    with _relayed() as caught:
        rc = writeops.run_write_batch(db_path, batch, quiet=True)
    if rc:
        error = _refusal("stale" if stale else "write_failed", caught, rc)
        error.books = stale[0].books if stale else []
        raise error
    return statuses


def _run_plan(args, db_path) -> dict:
    from cquarry.db import CalibreDB

    apply = bool(getattr(args, "apply", False))
    if apply:
        with _relayed() as caught:
            rc = _preflight(db_path, args, backup=False)
        if rc:
            raise _refusal("refused", caught, rc)
    with CalibreDB(db_path) as db:
        fields, original, changes = _resolve(args, db)
        titles = {bid: db.get_book(bid).get("title") for bid, _f, _v in changes}
        kept = _kept_indexes(db, changes, fields)
    rows = [
        {
            "book_id": bid,
            "title": titles[bid],
            "field": field,
            "before": original[bid].get(field),
            "after": new,
        }
        for bid, field, new in changes
    ]
    actions = build_actions(
        changes,
        {
            bid: row | ({"series_index": kept[bid]} if bid in kept else {})
            for bid, row in original.items()
        },
    )
    preview = (
        _preview(db_path, actions)
        if actions
        else {"books": {}, "file_ops": [], "cascade_book_ids": []}
    )
    # Shown beside the change that causes them, never on their own.
    cascade = [i for i in preview["cascade_book_ids"] if i not in titles]
    plan_id = _plan_id(rows, preview)
    if args.expect is not None and args.expect != plan_id:
        raise PlanError(
            "plan_id_mismatch",
            f"the library or the plan changed since plan {args.expect} "
            f"(now {plan_id}); review the dry run again",
            rc=1,
        )
    status = "planned" if rows else "unchanged"
    if apply and rows:
        done = _apply(args, db_path, original, changes, fields, kept, actions)
        for row in rows:
            row["status"] = done[row["book_id"], row["field"]]
        status = "applied"
    return {
        "verb": "edit",
        "mode": "apply" if apply else "dry-run",
        "status": status,
        "plan_id": plan_id,
        "fields": fields,
        "target_books": len(original),
        "changed_books": len(titles),
        "changes": rows,
        "cascade_book_ids": cascade,
        "preview": {
            "books": preview["books"],
            "file_ops": preview["file_ops"],
        },
        "error": None,
    }


def _print_report(report: dict) -> None:
    rows = report["changes"]
    if not rows:
        print("No changes: the plan matches the library. Nothing written.")
        return
    applied = report["status"] == "applied"
    print(
        f"{'applied' if applied else 'plan'}: {len(rows)} change(s) in "
        f"{report['changed_books']} of {report['target_books']} book(s)"
    )
    original: dict[int, dict] = {}
    for row in rows:
        original.setdefault(row["book_id"], {"title": row["title"]})
        original[row["book_id"]][row["field"]] = row["before"]
    heading = None
    for line in _diff_lines(
        [(r["book_id"], r["field"], r["after"]) for r in rows], original
    ):
        if line.startswith("  book "):
            if line == heading:
                continue
            heading = line
        print(line)
    if report["cascade_book_ids"]:
        print(
            "  Also re-spells a shared name on book(s) "
            f"{_listed(report['cascade_book_ids'])}, which this plan doesn't edit."
        )
    print(f"  plan id: {report['plan_id']}")
    if not applied:
        print(
            "Dry run: nothing executed. --apply with --backup-dir "
            "(outside the library, Calibre closed) runs it."
        )


def dispatch_edit_plan(args) -> int:
    """The headless half of ``run edit``."""
    from cquarry.db import CalibreDB
    from cquarry.search import ParseException

    from cquarry_cli.cli import find_db
    from cquarry_cli.output import OutputRefusedError

    as_json = verb_format(args) == "json"
    try:
        _usage(args)
        try:
            db_path = find_db(getattr(args, "db", None))
            if args.export is not None:
                with CalibreDB(db_path) as db:
                    return _export(args, db, parse_fields(args.fields))
            report = _run_plan(args, db_path)
        except FileNotFoundError as e:
            raise PlanError(
                "no_library", str(e) or "no calibre library found"
            ) from None
        except ParseException as e:
            raise PlanError(
                "usage", f"could not parse the search expression: {e}", rc=1
            ) from None
        except OutputRefusedError as e:
            raise PlanError("usage", str(e)) from None
        except ValueError as e:
            raise PlanError("usage", str(e)) from None
    except PlanError as e:
        if not getattr(e, "printed", False):
            print(f"ERROR: run edit: {e}; nothing written.", file=sys.stderr)
        if as_json and args.export != "-":
            emit_verb_json(
                {
                    "verb": "edit",
                    "mode": "apply" if getattr(args, "apply", False) else "dry-run",
                    "status": "error",
                    "error": {"code": e.code, "message": str(e), "books": e.books},
                }
            )
        return e.rc
    if as_json:
        emit_verb_json(report)
    elif not getattr(args, "quiet", False):
        _print_report(report)
    return 0
