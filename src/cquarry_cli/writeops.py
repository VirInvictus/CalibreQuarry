"""Shared write-verb plumbing for CalibreQuarry.

Every mutating CLI flag and every TUI write action funnels through
:func:`run_write`, which owns the ``cquarry.write.WritableCalibreDB``
lifecycle: trigger UDF registration, atomic transactions, and the mapping of
lock/validation errors to clean exit codes (1) instead of tracebacks.
Argument-level problems are rejected by the dispatcher before the database
is ever opened (exit 2).

Several verbs in one invocation (e.g. ``--set-title ... --set-pubdate ...``)
run through :func:`run_write_batch`: one ``WritableCalibreDB``, one
``cquarry.batch()`` transaction, so a multi-field curation pass commits
exactly once and any failure rolls the whole pass back. Action builders
return ``(exit_code, status)`` where status is ``"applied"`` or
``"already-so"`` (cquarry's ``changed`` returns), so the batch summary
reports real outcomes instead of a blanket ok; verbs whose library call
cannot distinguish use ``"applied"``.

The write path is reached on purpose only from ``cli.py`` and ``tui.py``;
read modes never import this module (nor ``cquarry.write``).
"""

import functools
import math
import string
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from cquarry_cli import guards
from cquarry_cli.dests import SINGLE_BOOK_DESTS
from cquarry_cli.targets import parse_number


def parse_book_id(raw) -> int | None:
    """Coerce a CLI/TUI book id to int, or print an error and return None."""
    try:
        return parse_number(raw)
    except ValueError:
        print(
            f"ERROR: BOOK_ID must be an integer of 1 or higher, got {raw!r}",
            file=sys.stderr,
        )
        return None


class _ArgError(ValueError):
    """Argument-level problem: printed by dispatch_write, exit code 2.

    An empty message means the error was already printed (parse_book_id).
    Subclasses ValueError so callers like plugin gates map argument
    refusals cleanly without catching private exception types.
    """


#: The library NON-NEGOTIABLES columns: reading_status, status, and
#: date_read are never written by tools, at any door. This tuple is the
#: single source shared by set mode's entrance check, the single-book
#: column verbs, and the TUI (cquarry 1.17 deferred the same policy
#: upstream, so the frontend owns it).
FORBIDDEN_COLUMNS = ("reading_status", "status", "date_read")


def is_forbidden_column(label: str) -> bool:
    return str(label).strip().lstrip("#").strip().casefold() in FORBIDDEN_COLUMNS


def _refuse_forbidden_column(label) -> None:
    if is_forbidden_column(label):
        raise _ArgError(
            f"#{str(label).lstrip('#')} is banned for column writes "
            "(library NON-NEGOTIABLES: reading_status, status, and "
            "date_read are never written by tools)."
        )


def run_write(db_path: str, action) -> int:
    """Execute ``action(wdb)`` inside a WritableCalibreDB.

    Every write verb funnels through here so trigger UDFs get registered,
    transactions stay atomic, and lock/validation errors map to clean exit
    codes instead of tracebacks.
    """
    import sqlite3 as _sqlite3

    from cquarry.write import WritableCalibreDB

    rc, _ = guards.preflight_write_rails(None, context_label="writing to the library")
    if rc:
        return rc

    try:
        with WritableCalibreDB(db_path) as wdb:
            # The same batch semantics the batched paths have: an
            # interrupt or failure mid-action can never commit a torn
            # edit (the sweep's P1; cquarry 1.15's __exit__ is the other
            # half of the same fix).
            with wdb.batch():
                rc, _status = action(wdb)
            return rc
    except ValueError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    except guards.RecoveryPendingError as e:
        print(f"ERROR: {guards.format_recovery_error(e)}", file=sys.stderr)
        return 1
    except _sqlite3.OperationalError as e:
        print(guards.format_lock_error(e), file=sys.stderr)
        return 1
    except OSError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1


def run_write_batch(
    db_path: str, actions, *, quiet: bool = False, check_calibre: bool = True
) -> int:
    """Execute several verbs in ONE WritableCalibreDB inside one batch().

    All-or-nothing: a failure anywhere rolls back every action in the pass
    (cquarry >= 1.7 batch semantics), so a multi-field curation pass commits
    exactly once instead of once per verb. Each action runs quiet; the
    post-commit summary lists per-verb status (applied vs already-so) so a
    verb that found the row already in the wanted state is visible instead
    of hiding behind a blanket ok.
    """
    import sqlite3 as _sqlite3

    from cquarry.write import WritableCalibreDB

    rc, _ = guards.preflight_write_rails(
        None, check_calibre=check_calibre, context_label="writing to the library"
    )
    if rc:
        return rc

    try:
        results: list[tuple[str, str]] = []
        with WritableCalibreDB(db_path) as wdb:
            with wdb.batch():
                for label, action in actions:
                    rc, status = action(wdb)
                    if rc:
                        raise ValueError(f"{label} failed with exit code {rc}")
                    results.append((label, status or "applied"))
        if not quiet:
            for label, status in results:
                print(f"{status}: {label}")
            applied = sum(1 for _label, status in results if status == "applied")
            already = len(results) - applied
            print(
                f"Committed as one transaction: {applied} applied, "
                f"{already} already-so (queued for OPF regeneration "
                "where applicable)."
            )
        return 0
    except ValueError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        print(
            "Nothing was written: the whole batch rolled back.",
            file=sys.stderr,
        )
        return 1
    except guards.RecoveryPendingError as e:
        print(f"ERROR: {guards.format_recovery_error(e)}", file=sys.stderr)
        return 1
    except _sqlite3.OperationalError as e:
        print(guards.format_lock_error(e), file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


# ---------------------------------------------------------------------------
# Notes sidecar writes (issue #113 seam 3, cquarry >= 2.15.0). The
# .calnotes/notes.db lifecycle is NOT a WritableCalibreDB action: the engine
# tiers every write through Calibre's own interpreter (a shipped
# ``calibre-debug -e`` runner, because the notes_fts triggers tokenize with
# Calibre's compiled C tokenizer) behind a whole-tree snapshot. A
# NotesWriteOp therefore can never ride run_write/run_write_batch; the
# execution path is WriteGate.apply_notes, the notes sibling of apply().
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class NotesWriteOp:
    """A directive-built notes write op (the gate's plan face for the
    notes sidecar). Carries the directive set; the engine's
    ``NotesWriter.plan_notes`` turns it into the real plan at run time,
    against the live sidecar, exactly like the metadata actions close
    over the live WritableCalibreDB."""

    normalize_colnames: bool = False
    nfc_normalize_docs: bool = False
    set_notes: tuple[dict, ...] = ()
    repoints: tuple[dict, ...] = ()
    gc_resources: bool = False


def notes_write_op(
    *,
    normalize_colnames: bool = False,
    nfc_normalize_docs: bool = False,
    set_notes=None,
    repoints=None,
    gc_resources: bool = False,
) -> NotesWriteOp:
    """Build a NotesWriteOp behind the notes door.

    The door refuses (ValueError, the single-book write shape): an op
    with nothing in it, and an explicit ``set_notes``/``repoints``
    directive naming one of FORBIDDEN_COLUMNS. The NON-NEGOTIABLES refuse
    by label at every write door; a note under such a colname documents
    what one of that column's values means, it does not set the value,
    but the door stays closed anyway and the whole-sidecar maintenance
    passes (NFC rewrites, colname renames, resource GC) never target a
    column, so they pass.
    """
    raw_sets = tuple(set_notes or ())
    raw_repoints = tuple(repoints or ())
    # The door validates the RAW directives before the defensive copies:
    # a non-dict from a plugin's JSON config refuses with the door's
    # typed message, never dict()'s opaque one.
    for directive in (*raw_sets, *raw_repoints):
        if type(directive) is not dict:
            raise ValueError(
                "a notes directive must be a dict of 'colname'/'item'/"
                f"'doc' (repoints: 'from_item'/'to_item') fields, got "
                f"{type(directive).__name__}: {directive!r}"
            )
        if is_forbidden_column(directive.get("colname")):
            _refuse_forbidden_column(directive.get("colname"))
    if not (
        normalize_colnames
        or nfc_normalize_docs
        or raw_sets
        or raw_repoints
        or gc_resources
    ):
        raise ValueError(
            "an empty notes op refuses at the door: pass at least one "
            "directive or maintenance pass"
        )
    set_notes = tuple(dict(d) for d in raw_sets)
    repoints = tuple(dict(d) for d in raw_repoints)
    return NotesWriteOp(
        normalize_colnames=normalize_colnames,
        nfc_normalize_docs=nfc_normalize_docs,
        set_notes=set_notes,
        repoints=repoints,
        gc_resources=gc_resources,
    )


def preview_notes_write(db_path: str, op: NotesWriteOp) -> list[dict]:
    """The notes dry run: the engine's per-op preview rows, nothing
    written or dispatched, no rails (a read). Engine ``NotesPlanError``
    (no sidecar, a non-canon colname, an orphaned repoint target)
    propagates as the typed ValueError the caller renders."""
    from cquarry.db import CalibreDB
    from cquarry.writenotes import NotesWriter

    reader = CalibreDB(db_path)
    try:
        writer = NotesWriter(reader)
        plan = writer.plan_notes(
            normalize_colnames=op.normalize_colnames,
            nfc_normalize_docs=op.nfc_normalize_docs,
            set_notes=list(op.set_notes) or None,
            repoints=list(op.repoints) or None,
            gc_resources=op.gc_resources,
        )
        return writer.dry_run(plan)
    finally:
        reader.close()


def run_notes_write(
    db_path: str, op: NotesWriteOp, *, backup_dir, quiet: bool = False
) -> int:
    """Apply a NotesWriteOp behind the notes rails.

    Rails in the standard order: the out-of-tree backup directory is
    validated first (the engine's timestamped .calnotes snapshot, the
    transaction boundary for this surface, lands there; inside the
    library or unwritable is a usage problem, exit 2), then the
    closed-Calibre guard (exit 1; a probe failure is exit 1 too,
    fail-closed). The engine's typed errors map to exit 1 with their
    cause; a verification mismatch reports the retained snapshot and its
    restore path instead of pretending the pass failed cleanly (the
    writes landed, so auto-restoring could destroy newer Calibre-side
    data -- the engine's own rule).
    """
    import sqlite3 as _sqlite3

    from cquarry.db import CalibreDB
    from cquarry.writenotes import (
        CalibreUnavailable,
        NotesDispatchError,
        NotesPlanError,
        NotesSnapshotError,
        NotesVerifyError,
        NotesWriter,
    )

    # The engine takes its own snapshot, so no database backup is made here.
    rc, _backup = guards.preflight_write_rails(
        db_path,
        backup_dir=backup_dir,
        require_backup=True,
        make_backup_now=False,
        context_label="the notes apply pass",
        missing_backup_message=(
            "ERROR: --backup-dir is blank; an out-of-tree directory is required."
        ),
    )
    if rc:
        return rc

    reader = None
    try:
        reader = CalibreDB(db_path)
        snapshots = Path(backup_dir).expanduser().resolve()
        writer = NotesWriter(reader, snapshot_dir=str(snapshots))
        plan = writer.plan_notes(
            normalize_colnames=op.normalize_colnames,
            nfc_normalize_docs=op.nfc_normalize_docs,
            set_notes=list(op.set_notes) or None,
            repoints=list(op.repoints) or None,
            gc_resources=op.gc_resources,
        )
        result = writer.apply(plan)
    except NotesPlanError as e:
        # Plan-time refusals raise HERE, not in apply(): a missing
        # sidecar, a non-canon colname, an unknown entity item, an
        # orphaned repoint source, a malformed directive.
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    except CalibreUnavailable as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    except NotesSnapshotError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    except NotesDispatchError as e:
        # The engine auto-restored (or recorded that it could not);
        # the message carries the retained-copy path either way.
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    except NotesVerifyError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    except _sqlite3.OperationalError as e:
        print(guards.format_lock_error(e), file=sys.stderr)
        return 1
    except OSError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    finally:
        if reader is not None:
            reader.close()

    if not quiet:
        if result.snapshot_dir is None:
            # The engine's honest no-op: the plan found nothing to write
            # (maintenance passes over a clean sidecar), so no snapshot
            # was taken and nothing was dispatched.
            print("Notes sidecar already in the wanted state: nothing to write.")
        else:
            for row in result.results:
                print(
                    f"  notes op {row.get('index')}: {row.get('kind')} "
                    f"-> {row.get('status')}"
                )
            print(
                "Notes sidecar written and verified; "
                f"snapshot at {result.snapshot_dir}."
            )
    return 0


# ---------------------------------------------------------------------------
# One action builder per verb. Each returns the mutation as a callable taking
# the WritableCalibreDB, so the same verb runs alone (run_write) or batched
# with others (run_write_batch). The op_* wrappers below open their own
# connection for single-verb callers (the TUI); dispatch_write reaches the
# builders directly.
# ---------------------------------------------------------------------------


def action_set_title(book_id, title, *, quiet=False):
    def _do(wdb):
        # update_title reports no changed flag; honest status unavailable.
        wdb.update_title(book_id, title)
        if not quiet:
            print(
                f"Renamed book {book_id} to {title!r} "
                "(queued for OPF regeneration on Calibre's next startup)."
            )
        return 0, "applied"

    return _do


def action_update_path(book_id, *, quiet=False):
    def _do(wdb):
        changed = wdb.update_path(book_id)
        if changed and not quiet:
            print(f"Repaired library path for book {book_id}.")
        return 0, "applied" if changed else "already-so"

    return _do


def action_set_authors(book_id, names, *, quiet=False):
    def _do(wdb):
        changed = wdb.set_authors(book_id, names)
        if not quiet:
            print(
                f"Set authors of book {book_id} to {' & '.join(names)} "
                "(queued for OPF regeneration)."
            )
        return 0, "applied" if changed else "already-so"

    return _do


def action_set_rating(book_id, stars, *, quiet=False):
    def _do(wdb):
        # 0 remaps to a true clear (set_rating(book_id, None): deletes the
        # link, prunes the orphan). Writing a 0-rating row reads as unrated
        # in every view while polluting the ratings table, so since 3.29.0
        # zero means clear, matching Calibre's own 0-stars semantics.
        cleared = stars == 0
        changed = wdb.set_rating(book_id, None if cleared else stars)
        if not quiet:
            if cleared:
                state = "Cleared" if changed else "Already clear:"
                print(f"{state} rating of book {book_id}.")
            else:
                print(f"Rated book {book_id} at {stars:g} stars.")
        return 0, "applied" if changed else "already-so"

    return _do


def action_set_pubdate(book_id, value, *, quiet=False):
    def _do(wdb):
        changed = wdb.set_pubdate(book_id, value)
        if not quiet:
            state = "Set" if changed else "Already set:"
            print(f"{state} pubdate of book {book_id} to {value!r}.")
        return 0, "applied" if changed else "already-so"

    return _do


def action_set_comments(book_id, text, *, quiet=False):
    def _do(wdb):
        changed = wdb.set_comments(book_id, text)
        if not quiet:
            print(f"Comments updated on book {book_id}.")
        return 0, "applied" if changed else "already-so"

    return _do


def action_clear_comments(book_id, *, quiet=False):
    return action_set_comments(book_id, None, quiet=quiet)


def action_set_column(book_id, label, value, *, quiet=False):
    _refuse_forbidden_column(label)

    def _do(wdb):
        # set_custom_column refuses non-editable/composite columns
        # and validates enumerations itself.
        changed = wdb.set_custom_column(book_id, label, value)
        if not quiet:
            print(f"Set #{label.lstrip('#')} = {value!r} on book {book_id}.")
        return 0, "applied" if changed else "already-so"

    return _do


def action_clear_column(book_id, label, *, quiet=False):
    _refuse_forbidden_column(label)

    def _do(wdb):
        changed = wdb.set_custom_column(book_id, label, None)
        if not quiet:
            print(f"Cleared #{label.lstrip('#')} on book {book_id}.")
        return 0, "applied" if changed else "already-so"

    return _do


def action_add_tag(book_id, tags, *, quiet=False):
    clean = [
        t.strip()
        for t in (tags if isinstance(tags, list) else [tags])
        if t and t.strip()
    ]

    def _do(wdb):
        added = sum(1 for t in clean if wdb.add_tag(book_id, t))
        if not quiet:
            tail = (
                ""
                if added == len(clean)
                else f" ({len(clean) - added} already present)"
            )
            print(f"Added {added} tag(s) to book {book_id}{tail}.")
        return 0, "applied" if added else "already-so"

    return _do


def action_remove_tag(book_id, tags, *, quiet=False):
    clean = [
        t.strip()
        for t in (tags if isinstance(tags, list) else [tags])
        if t and t.strip()
    ]

    def _do(wdb):
        removed = [t for t in clean if wdb.remove_tag(book_id, t)]
        if not quiet:
            msg = f"Removed {len(removed)} tag(s) from book {book_id}."
            missing = [t for t in clean if t not in removed]
            if missing:
                msg += f" Not present: {', '.join(missing)}."
            print(msg)
        return 0, "applied" if removed else "already-so"

    return _do


def action_rename_tag(book_id, old, new, *, quiet=False):
    """Swap one tag for another on a book that carries it."""

    def _do(wdb):
        renamed = wdb.remove_tag(book_id, old)
        if renamed:
            wdb.add_tag(book_id, new)
        if not quiet:
            state = "Renamed" if renamed else "Not present:"
            print(f"{state} tag {old!r} on book {book_id}.")
        return 0, "applied" if renamed else "already-so"

    return _do


def action_set_identifier(book_id, id_type, value, *, quiet=False):
    value = (value or "").strip()

    def _do(wdb):
        changed = wdb.set_identifier(book_id, id_type, value or None)
        if not quiet:
            if value:
                print(f"Set identifier {id_type}={value!r} on book {book_id}.")
            else:
                state = "cleared" if changed else "already absent"
                print(f"Identifier {id_type!r} on book {book_id} {state}.")
        return 0, "applied" if changed else "already-so"

    return _do


def action_clear_identifier(book_id, id_type, *, quiet=False):
    def _do(wdb):
        changed = wdb.clear_identifier(book_id, id_type)
        if not quiet:
            state = "cleared" if changed else "already absent"
            print(f"Identifier {id_type!r} on book {book_id} {state}.")
        return 0, "applied" if changed else "already-so"

    return _do


def action_set_series(book_id, name, index=None, *, quiet=False):
    def _do(wdb):
        changed = wdb.set_series(book_id, name, index)
        if not quiet:
            idx = f" #{index:g}" if index is not None else ""
            print(f"Set series of book {book_id} to {name!r}{idx}.")
        return 0, "applied" if changed else "already-so"

    return _do


def action_set_custom_series(book_id, label, name, index, *, quiet=False):
    _refuse_forbidden_column(label)

    def _do(wdb):
        changed_name = wdb.set_custom_column(book_id, label, name)
        changed_index = wdb.set_custom_series_index(book_id, label, index)
        return 0, "applied" if changed_name or changed_index else "already-so"

    return _do


def action_set_tags(book_id, tags, *, quiet=False):
    def _do(wdb):
        # Full-replace (issue #186 slice C): the complement of the
        # append/remove pair, exactly what the caller lists. Empty list
        # clears, so the caller's explicit emptiness is honored.
        changed = wdb.set_tags(book_id, tags)
        if not quiet:
            print(
                f"Set tags of book {book_id} to: {', '.join(tags) if tags else '(none)'}"
            )
        return 0, "applied" if changed else "already-so"

    return _do


def action_set_timestamp(book_id, value, *, quiet=False):
    def _do(wdb):
        changed = wdb.set_timestamp(book_id, value)
        if not quiet:
            state = "Set" if changed else "Already set:"
            print(f"{state} timestamp of book {book_id} to {value!r}.")
        return 0, "applied" if changed else "already-so"

    return _do


def action_set_series_index(book_id, index, *, quiet=False):
    def _do(wdb):
        changed = wdb.set_series_index(book_id, index)
        if not quiet:
            state = "Set" if changed else "Already set:"
            print(f"{state} series index of book {book_id} to {index:g}.")
        return 0, "applied" if changed else "already-so"

    return _do


def action_set_custom_series_index(book_id, label, index, *, quiet=False):
    _refuse_forbidden_column(label)

    def _do(wdb):
        changed = wdb.set_custom_series_index(book_id, label, index)
        if not quiet:
            state = "Set" if changed else "Already set:"
            shown = f"{index:g}" if index is not None else "1.0 (clear)"
            print(f"{state} #{label.lstrip('#')} index of book {book_id} to {shown}.")
        return 0, "applied" if changed else "already-so"

    return _do


def action_set_cover_image(book_id, source, *, quiet=False):
    def _do(wdb):
        # The real-image writer (issue #186 slice C): the file's bytes
        # become cover.jpg per the engine's naming law; has_cover follows.
        changed = wdb.set_cover(book_id, source)
        if not quiet:
            print(f"Installed cover of book {book_id} from {source}.")
        return 0, "applied" if changed else "already-so"

    return _do


def action_remove_cover(book_id, *, quiet=False):
    def _do(wdb):
        changed = wdb.remove_cover(book_id)
        if not quiet:
            state = "Removed" if changed else "Already clear:"
            print(f"{state} cover of book {book_id}.")
        return 0, "applied" if changed else "already-so"

    return _do


def action_create_series_book(
    title, authors, series, index, *, label=None, pubdate=None, quiet=False
):
    if label is not None:
        _refuse_forbidden_column(label)
    authors = list(authors)

    def _do(wdb):
        book_id = wdb.add_book(title, authors, pubdate=pubdate, apply_defaults=False)
        if label is None:
            wdb.set_series(book_id, series, index)
        else:
            wdb.set_custom_column(book_id, label, series)
            wdb.set_custom_series_index(book_id, label, index)
        return 0, "applied"

    return _do


def action_create_book(
    title,
    authors,
    *,
    pubdate=None,
    tags=None,
    identifiers=None,
    columns=None,
    quiet=False,
):
    """One empty book, and the metadata it starts with, in one action."""
    if not str(title or "").strip():
        raise ValueError("a new book needs a title")
    if isinstance(authors, (str, bytes)):
        raise TypeError("authors must be a list of names, not a string")
    if isinstance(tags, (str, bytes)):
        raise TypeError("tags must be a list of names, not a string")
    authors, tags = list(authors), list(tags or ())
    identifiers, columns = dict(identifiers or {}), dict(columns or {})
    for label in columns:
        _refuse_forbidden_column(label)

    def _do(wdb):
        book_id = wdb.add_book(
            title,
            authors,
            pubdate=pubdate,
            tags=tags or None,
            identifiers=identifiers or None,
            apply_defaults=False,
        )
        for label, value in columns.items():
            wdb.set_custom_column(book_id, label, value)
        if not quiet:
            print(f"Created book {book_id}: {title}.")
        return 0, "applied"

    return _do


def action_clear_series(book_id, *, quiet=False):
    def _do(wdb):
        changed = wdb.set_series(book_id, None)
        if not quiet:
            print(f"Removed book {book_id} from its series.")
        return 0, "applied" if changed else "already-so"

    return _do


def action_set_publisher(book_id, name, *, quiet=False):
    def _do(wdb):
        changed = wdb.set_publisher(book_id, name)
        if not quiet:
            print(f"Set publisher of book {book_id} to {name!r}.")
        return 0, "applied" if changed else "already-so"

    return _do


def action_clear_publisher(book_id, *, quiet=False):
    def _do(wdb):
        changed = wdb.set_publisher(book_id, None)
        if not quiet:
            print(f"Cleared publisher of book {book_id}.")
        return 0, "applied" if changed else "already-so"

    return _do


def action_set_languages(book_id, codes, *, quiet=False):
    def _do(wdb):
        # set_languages canonicalizes names/codes ("English" -> "eng"),
        # splits a bare comma-string, and replaces the whole list.
        changed = wdb.set_languages(book_id, codes)
        if not quiet:
            print(f"Set languages of book {book_id} to: {codes}")
        return 0, "applied" if changed else "already-so"

    return _do


def action_clear_languages(book_id, *, quiet=False):
    def _do(wdb):
        changed = wdb.set_languages(book_id, None)
        if not quiet:
            print(f"Cleared languages of book {book_id}.")
        return 0, "applied" if changed else "already-so"

    return _do


def action_clear_tags(book_id, *, quiet=False):
    def _do(wdb):
        # cquarry >= 1.13: detaches every tag, prunes orphans, honest count.
        removed = wdb.clear_tags(book_id)
        if not quiet:
            print(f"Removed {removed} tag(s) from book {book_id}.")
        return 0, "applied" if removed else "already-so"

    return _do


def action_clear_rating(book_id, *, quiet=False):
    def _do(wdb):
        # cquarry >= 1.13 alias for set_rating(book_id, None): deletes the
        # link and prunes the orphan instead of writing a phantom 0 row.
        changed = wdb.clear_rating(book_id)
        if not quiet:
            state = "Cleared" if changed else "Already clear:"
            print(f"{state} rating of book {book_id}.")
        return 0, "applied" if changed else "already-so"

    return _do


def action_add_column_value(book_id, label, value, *, quiet=False):
    _refuse_forbidden_column(label)

    def _do(wdb):
        # cquarry >= 1.13: append to an is_multiple Pattern-A column,
        # deduped against the UNIQUE(book, value) link table.
        added = wdb.add_custom_column_values(book_id, label, [value])
        if not quiet:
            state = "Added" if added else "Already present:"
            print(f"{state} {value!r} on #{label.lstrip('#')} of book {book_id}.")
        return 0, "applied" if added else "already-so"

    return _do


def action_add_format(book_id, fmt, name, size, *, quiet=False):
    def _do(wdb):
        # add_format reports no changed flag; honest status unavailable.
        wdb.add_format(book_id, fmt, name, size)
        if not quiet:
            print(
                f"Registered format {fmt.upper()} on book {book_id} "
                f"({name}.{fmt.lower()}, {size} bytes)."
            )
        return 0, "applied"

    return _do


def action_remove_format(book_id, fmt, *, delete_files=None, quiet=False):
    def _do(wdb):
        # delete_files rides the engine's post-commit queue: None drops the
        # row only (the file stays, the historical shape), "trash" moves
        # the file into .caltrash, "permanent" unlinks it with no
        # recovery. The plugin gate refuses "permanent"; the CLI flag is
        # the operator's own consent.
        changed = wdb.remove_format(book_id, fmt, delete_files=delete_files)
        if not quiet:
            tail = {
                "trash": " (file moved to .caltrash)",
                "permanent": " (file permanently deleted)",
            }.get(delete_files, "")
            state = "Removed" if changed else "Format"
            verb = "removed from" if changed else "not present on"
            print(f"{state} {fmt.upper()} {verb} book {book_id}{tail}.")
        return 0, "applied" if changed else "already-so"

    return _do


def action_add_format_file(book_id, fmt, source, *, replace=True, quiet=False):
    def _do(wdb):
        # add_format_file installs the real file atomically (copy into the
        # book's folder, truthful data row, pages/FTS queued); with
        # replace=True an existing format is replaced in place. The
        # engine raises ValueError on a refused case (missing book,
        # replace=False over an existing format).
        changed = wdb.add_format_file(book_id, fmt, source, replace=replace)
        if not quiet:
            print(f"Installed {fmt.upper()} on book {book_id} from {source}.")
        return 0, "applied" if changed else "already-so"

    return _do


def action_replace_format(
    book_id, fmt, source, *, expected_digest=None, preserve_original=False, quiet=False
):
    def _do(wdb):
        wdb.replace_format_file(
            book_id,
            fmt,
            source,
            expected_digest=expected_digest,
            preserve_original=preserve_original,
        )
        return 0, "applied"

    return _do


def action_set_pages(
    book_id, pages, *, algorithm=0, format="", format_size=0, quiet=False
):
    def _do(wdb):
        changed = wdb.set_pages(
            book_id,
            pages,
            algorithm=algorithm,
            format=format,
            format_size=format_size,
        )
        return 0, "applied" if changed else "already-so"

    return _do


def action_refresh_format_size(book_id, fmt, name, size, *, quiet=False):
    def _do(wdb):
        # set_format is the row half of a repaired-file swap: the plugin
        # stats the real file through its read gate and passes name and
        # size; the identical-row path still queues the FTS/pages
        # follow-ups (cquarry >= 1.29.8), which is the point of a refresh.
        changed = wdb.set_format(book_id, fmt, name, size)
        if not quiet:
            state = "Refreshed" if changed else "Already current:"
            print(
                f"{state} stored size of {fmt.upper()} on book {book_id} "
                f"({name}.{fmt.lower()}, {size} bytes)."
            )
        return 0, "applied" if changed else "already-so"

    return _do


def action_set_cover(book_id, has_cover, *, quiet=False):
    def _do(wdb):
        changed = wdb.set_has_cover(book_id, has_cover)
        if not quiet:
            print(f"Cover flag for book {book_id} set to {bool(has_cover)}.")
        return 0, "applied" if changed else "already-so"

    return _do


#: The entity kinds a rename can address (cquarry's own scope: ratings
#: have no name, languages are out of scope). Since issue #186 slice E a
#: ``#label`` custom column is also a valid kind (the engine's
#: custom-item editor); the NON-NEGOTIABLES labels are refused here.
RENAME_ENTITY_KINDS = ("authors", "series", "publishers", "tags")

#: What splits a new name into several. Only used to refuse a name with no
#: parts; the engine does the splitting, and it knows each column's separator.
_ENTITY_SEPARATORS = {"authors": "&", "tags": ","}


def _entity_kind_door(kind: str) -> str:
    """Validate an entity KIND: a builtin or a ``#label`` custom column.
    Returns the kind verbatim; raises _ArgError (exit 2) otherwise."""
    if kind.startswith("#"):
        _refuse_forbidden_column(kind)
        if not str(kind).lstrip("#").strip():
            raise _ArgError(
                "--rename-entity/--remove-entity: an empty #label is refused."
            )
        return kind
    if kind not in RENAME_ENTITY_KINDS:
        raise _ArgError(
            f"unknown entity kind {kind!r} (known: "
            f"{', '.join(RENAME_ENTITY_KINDS)}, or a #label custom column)"
        )
    return kind


def action_rename_entity(
    kind,
    old,
    new,
    *,
    restrict_to_book_ids=None,
    split_multi=True,
    use_series_preference=False,
    quiet=False,
):
    """Rename an entity. ``split_multi`` always reaches the engine: its own
    default changed in cquarry 3.19.0 (#579)."""
    kind = _entity_kind_door(kind)
    separator = _ENTITY_SEPARATORS.get(kind, "") if split_multi else ""
    if not str(new or "").strip(separator + string.whitespace):
        raise _ArgError("--rename-entity requires a non-empty new name.")

    scoped = restrict_to_book_ids is not None
    options = {"split_multi": bool(split_multi)}
    if scoped:
        options["restrict_to_book_ids"] = list(restrict_to_book_ids)
    if use_series_preference:
        options["use_series_preference"] = True

    def _do(wdb):
        moved = wdb.rename_entity(kind, old, new, **options)
        if not quiet:
            if moved:
                tail = f"{moved} book(s) affected"
            else:
                tail = (
                    "no selected book changed"
                    if scoped
                    else "no book carried it (spelling already current)"
                )
            print(f"Renamed {kind} {old!r} -> {new!r}: {tail}.")
        # A merge (new already existed) moves books too, so the count is
        # the honest changed signal; 0 means the rename was a no-op.
        return 0, "applied" if moved else "already-so"

    return _do


def action_remove_entity(kind, name, *, restrict_to_book_ids=None, quiet=False):
    kind = _entity_kind_door(kind)
    remove_scope = (
        {}
        if restrict_to_book_ids is None
        else {"restrict_to_book_ids": list(restrict_to_book_ids)}
    )
    if not str(name or "").strip():
        raise _ArgError("--remove-entity requires a non-empty name.")

    def _do(wdb):
        affected = wdb.remove_entity_everywhere(kind, name, **remove_scope)
        if not quiet:
            tail = (
                f"{affected} book(s) affected"
                if affected
                else "not present in this library"
            )
            print(f"Removed {kind} {name!r} everywhere: {tail}.")
        return 0, "applied" if affected else "already-so"

    return _do


def action_set_author_sort(book_id, value, *, quiet=False):
    def _do(wdb):
        changed = wdb.set_author_sort(book_id, value)
        if not quiet:
            print(f"Author sort of book {book_id} set to {value!r}.")
        return 0, "applied" if changed else "already-so"

    return _do


def action_set_title_sort(book_id, value, *, quiet=False):
    def _do(wdb):
        changed = wdb.set_title_sort(book_id, value)
        if not quiet:
            print(f"Title sort of book {book_id} set to {value!r}.")
        return 0, "applied" if changed else "already-so"

    return _do


def _remove_book_dry_run(db_path: str, book_id: int) -> int:
    """The dry run is a READ: it describes the removal through cquarry's
    read-only CalibreDB and never opens the read-write handle (the sweep
    caught the dry run holding the write lock to print; the L2.6 pass
    also retired the raw sqlite3 reads here, the write tier's last)."""
    from cquarry.db import CalibreDB

    db = CalibreDB(db_path)
    try:
        book = db.get_book(book_id)
        title = book["title"] if book else "<unknown>"
        fmts = list(db.get_formats(book_id))
    finally:
        db.close()
    print(
        f"DRY RUN: would permanently remove book {book_id} "
        f"({title!r}, formats: {', '.join(fmts) or 'none'})."
    )
    print("Re-run with --confirm-remove to delete.")
    return 0


def action_set_author_sort_name(name, sort, *, update_books=True, quiet=False):
    """The ENTITY-level sort writer (issue #186 slice E): the author
    row's sort key, recomputing every linked book's ``author_sort`` when
    ``update_books``. The affected count is the honest changed signal."""

    def _do(wdb):
        affected = wdb.set_author_sort_name(name, sort, update_books=update_books)
        if not quiet:
            state = "Set" if affected else "Already set:"
            print(
                f"{state} author sort of {name!r} to {sort!r} "
                f"({affected} book(s) recomputed)."
            )
        return 0, "applied" if affected else "already-so"

    return _do


def action_set_link_map(kind, mapping, *, quiet=False):
    """Write one entity-kind's link map (issue #186 slice E): the
    ``mapping`` is ``{value: link-or-None}``; the affected count is the
    number of links written."""
    # #305: link maps address custom columns too, so the NON-NEGOTIABLES
    # refusal holds at this door like every other column write.
    _refuse_forbidden_column(kind)

    def _do(wdb):
        affected = wdb.set_link_map(kind, mapping)
        if not quiet:
            print(f"Set {len(mapping)} link(s) for {kind}: {affected} written.")
        return 0, "applied" if affected else "already-so"

    return _do


def action_remove_book(book_id, *, delete_files=None, quiet=False):
    if delete_files not in (None, "trash", "permanent"):
        raise _ArgError(
            f"delete_files must be None, 'trash', or 'permanent', got {delete_files!r}"
        )

    def _do_remove(wdb):
        # remove_book reports no changed flag; honest status unavailable.
        wdb.remove_book(book_id, delete_files=delete_files)
        if not quiet:
            print(f"Book {book_id} removed.")
        return 0, "applied"

    return _do_remove


def action_merge_books(dest_id, src_ids, *, uncarried="refuse", quiet=False):
    """Move other books' formats, extra files, highlights and bookmarks into
    ``dest_id``, then move those books to the trash (#580).

    Always ``metadata=False``: the engine's metadata rules also fill custom
    columns, the protected reading-state ones included."""
    src_ids = list(src_ids)

    def _do(wdb):
        report = wdb.merge_books(dest_id, src_ids, metadata=False, uncarried=uncarried)
        if not quiet:
            merged = ", ".join(str(book_id) for book_id in report["removed"])
            print(f"Merged book(s) {merged} into book {dest_id}.")
        return 0, "applied"

    return _do


def preview_merge_books(db_path, dest_id, src_ids, *, uncarried="refuse") -> dict:
    """The engine's report for :func:`action_merge_books`, written nowhere."""
    from cquarry_cli.backups import planning_writer

    with planning_writer(db_path) as wdb:
        return wdb.merge_books(
            dest_id, src_ids, metadata=False, uncarried=uncarried, dry_run=True
        )


# ---------------------------------------------------------------------------
# op_* executors: open their own WritableCalibreDB and run one verb. The TUI
# calls these directly; the CLI reaches the same mutations through
# dispatch_write()'s action builders.
# ---------------------------------------------------------------------------


def _refusals_exit_2(op):
    """The TUI calls the ops directly; an argument-level refusal prints and
    returns 2 instead of a traceback through the pager."""

    @functools.wraps(op)
    def wrapped(*args, **kwargs):
        try:
            return op(*args, **kwargs)
        except _ArgError as e:
            print(f"ERROR: {e}", file=sys.stderr)
            return 2

    return wrapped


def op_set_title(db_path, book_id, title, *, quiet=False) -> int:
    return run_write(db_path, action_set_title(book_id, title, quiet=quiet))


def op_set_authors(db_path, book_id, names, *, quiet=False) -> int:
    return run_write(db_path, action_set_authors(book_id, names, quiet=quiet))


def op_set_rating(db_path, book_id, stars, *, quiet=False) -> int:
    return run_write(db_path, action_set_rating(book_id, stars, quiet=quiet))


def op_set_pubdate(db_path, book_id, value, *, quiet=False) -> int:
    return run_write(db_path, action_set_pubdate(book_id, value, quiet=quiet))


def op_clear_pubdate(db_path, book_id, *, quiet=False) -> int:
    return run_write(db_path, action_set_pubdate(book_id, None, quiet=quiet))


def op_set_comments(db_path, book_id, text, *, quiet=False) -> int:
    return run_write(db_path, action_set_comments(book_id, text, quiet=quiet))


def op_clear_comments(db_path, book_id, *, quiet=False) -> int:
    return run_write(db_path, action_clear_comments(book_id, quiet=quiet))


def op_set_column(db_path, book_id, label, value, *, quiet=False) -> int:
    try:
        action = action_set_column(book_id, label, value, quiet=quiet)
    except _ArgError as e:
        # The TUI calls these directly; an argument-level refusal prints
        # and exits 2 instead of a traceback through the menu.
        print(f"ERROR: {e}", file=sys.stderr)
        return 2
    return run_write(db_path, action)


def op_clear_column(db_path, book_id, label, *, quiet=False) -> int:
    try:
        action = action_clear_column(book_id, label, quiet=quiet)
    except _ArgError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2
    return run_write(db_path, action)


def op_add_tag(db_path, book_id, tags, *, quiet=False) -> int:
    return run_write(db_path, action_add_tag(book_id, tags, quiet=quiet))


def op_remove_tag(db_path, book_id, tags, *, quiet=False) -> int:
    return run_write(db_path, action_remove_tag(book_id, tags, quiet=quiet))


def op_set_identifier(db_path, book_id, id_type, value, *, quiet=False) -> int:
    return run_write(
        db_path, action_set_identifier(book_id, id_type, value, quiet=quiet)
    )


def op_clear_identifier(db_path, book_id, id_type, *, quiet=False) -> int:
    # cquarry >= 1.9 has the explicit helper (same observable behavior as the
    # old set_identifier-with-empty-value route, minus the indirection).
    return run_write(db_path, action_clear_identifier(book_id, id_type, quiet=quiet))


def op_set_series(db_path, book_id, name, index=None, *, quiet=False) -> int:
    return run_write(db_path, action_set_series(book_id, name, index, quiet=quiet))


def op_clear_series(db_path, book_id, *, quiet=False) -> int:
    return run_write(db_path, action_clear_series(book_id, quiet=quiet))


def op_set_publisher(db_path, book_id, name, *, quiet=False) -> int:
    return run_write(db_path, action_set_publisher(book_id, name, quiet=quiet))


def op_clear_publisher(db_path, book_id, *, quiet=False) -> int:
    return run_write(db_path, action_clear_publisher(book_id, quiet=quiet))


def op_set_languages(db_path, book_id, codes, *, quiet=False) -> int:
    return run_write(db_path, action_set_languages(book_id, codes, quiet=quiet))


def op_clear_languages(db_path, book_id, *, quiet=False) -> int:
    return run_write(db_path, action_clear_languages(book_id, quiet=quiet))


def op_add_format(db_path, book_id, fmt, name, size, *, quiet=False) -> int:
    return run_write(db_path, action_add_format(book_id, fmt, name, size, quiet=quiet))


def op_remove_format(db_path, book_id, fmt, *, quiet=False) -> int:
    return run_write(db_path, action_remove_format(book_id, fmt, quiet=quiet))


def op_set_cover(db_path, book_id, has_cover, *, quiet=False) -> int:
    return run_write(db_path, action_set_cover(book_id, has_cover, quiet=quiet))


def op_rename_entity(db_path, kind, old, new, *, quiet=False) -> int:
    try:
        action = action_rename_entity(kind, old, new, quiet=quiet)
    except _ArgError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2
    return run_write(db_path, action)


def op_set_tags(db_path, book_id, tags, *, quiet=False) -> int:
    return run_write(db_path, action_set_tags(book_id, tags, quiet=quiet))


def op_set_timestamp(db_path, book_id, value, *, quiet=False) -> int:
    return run_write(db_path, action_set_timestamp(book_id, value, quiet=quiet))


@_refusals_exit_2
def op_set_series_index(db_path, book_id, index, *, quiet=False) -> int:
    if not isinstance(index, float) or not math.isfinite(index):
        raise _ArgError(f"series index must be a finite float, got {index!r}")
    return run_write(db_path, action_set_series_index(book_id, index, quiet=quiet))


@_refusals_exit_2
def op_set_custom_series_index(db_path, book_id, label, index, *, quiet=False) -> int:
    _refuse_forbidden_column(label)
    if not isinstance(index, float) or not math.isfinite(index):
        raise _ArgError(f"series index must be a finite float, got {index!r}")
    return run_write(
        db_path, action_set_custom_series_index(book_id, label, index, quiet=quiet)
    )


@_refusals_exit_2
def op_add_format_file(
    db_path, book_id, fmt, source, *, replace=False, quiet=False
) -> int:
    if not Path(source).is_file():
        raise _ArgError(f"{source!r} is not a readable file.")
    return run_write(
        db_path,
        action_add_format_file(book_id, fmt, source, replace=replace, quiet=quiet),
    )


def op_set_author_sort_name(db_path, name, sort, *, quiet=False) -> int:
    return run_write(db_path, action_set_author_sort_name(name, sort, quiet=quiet))


def parse_link_pairs(pairs_raw: str) -> dict:
    """The VALUE=LINK pair grammar --set-link-map and the TUI share."""
    mapping = {}
    for pair in pairs_raw.split(","):
        if "=" not in pair:
            raise _ArgError(
                f"{pair!r} needs a VALUE=LINK shape (LINK empty clears, "
                "e.g. 'Website=' )."
            )
        value, link = pair.split("=", 1)
        if not value.strip():
            raise _ArgError(f"blank VALUE in {pair!r}.")
        mapping[value.strip()] = link.strip() or None
    return mapping


@_refusals_exit_2
def op_set_link_map(db_path, kind, pairs_raw, *, quiet=False) -> int:
    return run_write(
        db_path, action_set_link_map(kind, parse_link_pairs(pairs_raw), quiet=quiet)
    )


def op_remove_entity(db_path, kind, name, *, quiet=False) -> int:
    try:
        action = action_remove_entity(kind, name, quiet=quiet)
    except _ArgError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2
    return run_write(db_path, action)


def op_set_author_sort(db_path, book_id, value, *, quiet=False) -> int:
    return run_write(db_path, action_set_author_sort(book_id, value, quiet=quiet))


def op_set_title_sort(db_path, book_id, value, *, quiet=False) -> int:
    return run_write(db_path, action_set_title_sort(book_id, value, quiet=quiet))


def op_remove_book(db_path, book_id, *, confirm=False, quiet=False) -> int:
    if not confirm:
        return _remove_book_dry_run(db_path, book_id)
    return run_write(db_path, action_remove_book(book_id, quiet=quiet))


# ---------------------------------------------------------------------------
# CLI dispatcher: collects every write verb present in the argparse namespace
# (in verb-priority order), then runs them. One verb behaves exactly as before
# (its own transaction, full messages). Several verbs run as one batched
# transaction via run_write_batch. Returns the process exit code, or None when
# no write verb was requested (the caller falls through to the read modes).
# ---------------------------------------------------------------------------


def _require_id(raw) -> int:
    book_id = parse_book_id(raw)
    if book_id is None:
        raise _ArgError()
    return book_id


def _collect_set_title(args, quiet):
    if not getattr(args, "set_title", None):
        return []
    book_id = _require_id(args.set_title[0])
    return [
        (
            f"set title of book {book_id}",
            action_set_title(book_id, args.set_title[1], quiet=quiet),
        )
    ]


def _collect_set_authors(args, quiet):
    if not getattr(args, "set_authors", None):
        return []
    book_id = _require_id(args.set_authors[0])
    names = parse_author_names(args.set_authors[1], "--set-authors")
    return [
        (
            f"set authors of book {book_id}",
            action_set_authors(book_id, names, quiet=quiet),
        )
    ]


def parse_author_names(raw: str, flag: str) -> list[str]:
    names = [name.strip() for name in raw.split(";") if name.strip()]
    if not names:
        raise _ArgError(f"{flag} requires at least one author.")
    return names


def _split_flag_list(raw: str, flag: str) -> list[str]:
    """A comma-separated list value; blanks (including an empty string)
    are refused arguments (the set-mode rule: clearing has its own
    explicit door)."""
    values = [v.strip() for v in raw.split(",")]
    if not values or any(not v for v in values):
        raise _ArgError(f"{flag}: blank entries are refused (got {raw!r}).")
    return values


def parse_cover_state(raw) -> bool:
    """Coerce a yes/no cover flag, or raise _ArgError."""
    text = raw.strip().lower()
    if text in ("y", "yes", "true", "1"):
        return True
    if text in ("n", "no", "false", "0"):
        return False
    raise _ArgError(f"cover state must be yes/no (got {raw!r}).")


def _collect_set_rating(args, quiet):
    if not getattr(args, "set_rating", None):
        return []
    book_id = _require_id(args.set_rating[0])
    try:
        stars = float(args.set_rating[1])
    except ValueError:
        raise _ArgError(
            f"STARS must be a number 0-5, got {args.set_rating[1]!r}"
        ) from None
    if not 0 <= stars <= 5:
        raise _ArgError("STARS must be within 0-5.")
    label = (
        f"clear rating of book {book_id}"
        if stars == 0
        else f"rate book {book_id} {stars:g} stars"
    )
    return [
        (
            label,
            action_set_rating(book_id, stars, quiet=quiet),
        )
    ]


def _collect_set_pubdate(args, quiet):
    if not getattr(args, "set_pubdate", None):
        return []
    book_id = _require_id(args.set_pubdate[0])
    return [
        (
            f"set pubdate of book {book_id}",
            action_set_pubdate(book_id, args.set_pubdate[1], quiet=quiet),
        )
    ]


def _collect_clear_pubdate(args, quiet):
    if getattr(args, "clear_pubdate", None) is None:
        return []
    book_id = _require_id(args.clear_pubdate)
    return [
        (
            f"clear pubdate of book {book_id}",
            action_set_pubdate(book_id, None, quiet=quiet),
        )
    ]


def _collect_set_comments(args, quiet):
    if not getattr(args, "set_comments", None):
        return []
    book_id = _require_id(args.set_comments[0])
    return [
        (
            f"set comments on book {book_id}",
            action_set_comments(book_id, args.set_comments[1], quiet=quiet),
        )
    ]


def _collect_clear_comments(args, quiet):
    if getattr(args, "clear_comments", None) is None:
        return []
    book_id = _require_id(args.clear_comments)
    return [
        (
            f"clear comments on book {book_id}",
            action_clear_comments(book_id, quiet=quiet),
        )
    ]


def _collect_set_column(args, quiet):
    if not getattr(args, "set_column", None):
        return []
    book_id = _require_id(args.set_column[0])
    label, value = args.set_column[1], args.set_column[2]
    return [
        (
            f"set #{label} on book {book_id}",
            action_set_column(book_id, label, value, quiet=quiet),
        )
    ]


def _collect_clear_column(args, quiet):
    if not getattr(args, "clear_column", None):
        return []
    book_id = _require_id(args.clear_column[0])
    label = args.clear_column[1]
    return [
        (
            f"clear #{label} on book {book_id}",
            action_clear_column(book_id, label, quiet=quiet),
        )
    ]


def _require_tag(raw: str, flag: str) -> None:
    if not raw.strip():
        raise _ArgError(f"{flag}: a blank tag is refused (got {raw!r}).")


def _collect_add_tag(args, quiet):
    if not getattr(args, "add_tag", None):
        return []
    out = []
    for pair in args.add_tag:
        book_id = _require_id(pair[0])
        _require_tag(pair[1], "--add-tag")
        out.append(
            (
                f"add tag {pair[1]!r} to book {book_id}",
                action_add_tag(book_id, [pair[1]], quiet=quiet),
            )
        )
    return out


def _collect_remove_tag(args, quiet):
    if not getattr(args, "remove_tag", None):
        return []
    out = []
    for pair in args.remove_tag:
        book_id = _require_id(pair[0])
        _require_tag(pair[1], "--remove-tag")
        out.append(
            (
                f"remove tag {pair[1]!r} from book {book_id}",
                action_remove_tag(book_id, [pair[1]], quiet=quiet),
            )
        )
    return out


def _collect_set_identifier(args, quiet):
    if not getattr(args, "set_identifier", None):
        return []
    book_id = _require_id(args.set_identifier[0])
    id_type, value = args.set_identifier[1], args.set_identifier[2]
    return [
        (
            f"set identifier {id_type} on book {book_id}",
            action_set_identifier(book_id, id_type, value, quiet=quiet),
        )
    ]


def _collect_clear_identifier(args, quiet):
    if not getattr(args, "clear_identifier", None):
        return []
    book_id = _require_id(args.clear_identifier[0])
    id_type = args.clear_identifier[1]
    return [
        (
            f"clear identifier {id_type} on book {book_id}",
            action_set_identifier(book_id, id_type, "", quiet=quiet),
        )
    ]


def _collect_set_series(args, quiet):
    if not getattr(args, "set_series", None):
        return []
    book_id = _require_id(args.set_series[0])
    index = getattr(args, "series_index", None)
    return [
        (
            f"set series of book {book_id}",
            action_set_series(book_id, args.set_series[1], index, quiet=quiet),
        )
    ]


def _collect_set_tags(args, quiet):
    if not getattr(args, "set_tags", None):
        return []
    book_id = _require_id(args.set_tags[0])
    tags = _split_flag_list(args.set_tags[1], "--set-tags")
    return [
        (
            f"set tags of book {book_id}",
            action_set_tags(book_id, tags, quiet=quiet),
        )
    ]


def _collect_set_timestamp(args, quiet):
    if not getattr(args, "set_timestamp", None):
        return []
    book_id = _require_id(args.set_timestamp[0])
    return [
        (
            f"set timestamp of book {book_id}",
            action_set_timestamp(book_id, args.set_timestamp[1], quiet=quiet),
        )
    ]


def _collect_set_series_index(args, quiet):
    if not getattr(args, "set_series_index", None):
        return []
    book_id = _require_id(args.set_series_index[0])
    try:
        index = float(args.set_series_index[1])
    except ValueError:
        raise _ArgError(
            f"--set-series-index: index must be a number, got "
            f"{args.set_series_index[1]!r}"
        ) from None
    if not math.isfinite(index):
        # The engine's own guard refuses a non-finite index after write
        # preflight (#275); the door refuses it here, where it is still
        # a usage error.
        raise _ArgError(
            f"--set-series-index: index must be a finite number, got "
            f"{args.set_series_index[1]!r}"
        ) from None
    return [
        (
            f"set series index of book {book_id}",
            action_set_series_index(book_id, index, quiet=quiet),
        )
    ]


def _collect_set_custom_series_index(args, quiet):
    if not getattr(args, "set_custom_series_index", None):
        return []
    book_id = _require_id(args.set_custom_series_index[0])
    label = args.set_custom_series_index[1]
    _refuse_forbidden_column(label)
    try:
        index = float(args.set_custom_series_index[2])
    except ValueError:
        raise _ArgError(
            f"--set-custom-series-index: index must be a number, got "
            f"{args.set_custom_series_index[2]!r}"
        ) from None
    if not math.isfinite(index):
        raise _ArgError(
            f"--set-custom-series-index: index must be a finite number, got "
            f"{args.set_custom_series_index[2]!r}"
        ) from None
    return [
        (
            f"set #{label.lstrip('#')} index of book {book_id}",
            action_set_custom_series_index(book_id, label, index, quiet=quiet),
        )
    ]


def _collect_clear_series(args, quiet):
    if getattr(args, "clear_series", None) is None:
        return []
    book_id = _require_id(args.clear_series)
    return [
        (
            f"clear series of book {book_id}",
            action_clear_series(book_id, quiet=quiet),
        )
    ]


def _collect_set_publisher(args, quiet):
    if not getattr(args, "set_publisher", None):
        return []
    book_id = _require_id(args.set_publisher[0])
    return [
        (
            f"set publisher of book {book_id}",
            action_set_publisher(book_id, args.set_publisher[1], quiet=quiet),
        )
    ]


def _collect_clear_publisher(args, quiet):
    if getattr(args, "clear_publisher", None) is None:
        return []
    book_id = _require_id(args.clear_publisher)
    return [
        (
            f"clear publisher of book {book_id}",
            action_clear_publisher(book_id, quiet=quiet),
        )
    ]


def _collect_set_languages(args, quiet):
    if not getattr(args, "set_languages", None):
        return []
    book_id = _require_id(args.set_languages[0])
    return [
        (
            f"set languages of book {book_id}",
            action_set_languages(book_id, args.set_languages[1], quiet=quiet),
        )
    ]


def _collect_clear_languages(args, quiet):
    if getattr(args, "clear_languages", None) is None:
        return []
    book_id = _require_id(args.clear_languages)
    return [
        (
            f"clear languages of book {book_id}",
            action_clear_languages(book_id, quiet=quiet),
        )
    ]


def _collect_add_format(args, quiet):
    if not getattr(args, "add_format", None):
        return []
    book_id = _require_id(args.add_format[0])
    fmt, name = args.add_format[1], args.add_format[2]
    try:
        size = int(args.add_format[3])
    except ValueError:
        raise _ArgError(
            f"SIZE must be an integer byte count, got {args.add_format[3]!r}"
        ) from None
    return [
        (
            f"register {fmt.upper()} on book {book_id}",
            action_add_format(book_id, fmt, name, size, quiet=quiet),
        )
    ]


def _collect_add_format_file(args, quiet):
    if not getattr(args, "add_format_file", None):
        return []
    book_id = _require_id(args.add_format_file[0])
    fmt, source = args.add_format_file[1], args.add_format_file[2]
    if not Path(source).is_file():
        raise _ArgError(f"--add-format-file: {source!r} is not a readable file.")
    replace = bool(getattr(args, "replace_format", False))
    return [
        (
            f"install {fmt.upper()} file on book {book_id}",
            action_add_format_file(book_id, fmt, source, replace=replace, quiet=quiet),
        )
    ]


def _collect_remove_format(args, quiet):
    if not getattr(args, "remove_format", None):
        return []
    book_id = _require_id(args.remove_format[0])
    fmt = args.remove_format[1]
    # The disposition modifiers (issue #186 slice B): the default stays
    # the historical row-drop, the file untouched.
    if getattr(args, "format_permanent", False):
        delete_files = "permanent"
    elif getattr(args, "format_trash", False):
        delete_files = "trash"
    else:
        delete_files = None
    return [
        (
            f"remove {fmt.upper()} from book {book_id}",
            action_remove_format(book_id, fmt, delete_files=delete_files, quiet=quiet),
        )
    ]


def _collect_set_cover(args, quiet):
    if not getattr(args, "set_cover", None):
        return []
    book_id = _require_id(args.set_cover[0])
    has_cover = parse_cover_state(args.set_cover[1])
    return [
        (
            f"set cover flag of book {book_id}",
            action_set_cover(book_id, has_cover, quiet=quiet),
        )
    ]


def _collect_remove_book(args, quiet):
    if getattr(args, "remove_book", None) is None:
        return []
    book_id = _require_id(args.remove_book)
    confirm = bool(getattr(args, "confirm_remove", False))
    if not confirm:
        # None action: the dispatcher runs the read-only dry run instead
        # of opening the write handle.
        return [("remove book (dry run)", None)]
    return [
        (
            f"remove book {book_id}",
            action_remove_book(book_id, quiet=quiet),
        )
    ]


def resolve_entity_scope(args, db_path: str) -> None:
    """Resolve the rename/remove-entity scope ONCE against the library
    (read-only, before any writer opens): ``--entity-ids`` validates its
    ids against the catalogue (unknown ids abort, the setwrite
    precedent) and ``--entity-search`` compiles read-only (the
    ``--from-search`` precedent). Stashes the id list on args for the
    collectors; the cli.py door refuses the flags without their verb."""
    raw_ids = getattr(args, "entity_ids", None)
    search = getattr(args, "entity_search", None)
    if raw_ids is None and search is None:
        return
    if search is not None and not search.strip():
        raise _ArgError("--entity-search requires a nonblank search expression.")
    from cquarry.db import CalibreDB

    if raw_ids is not None:
        tokens = raw_ids.replace(",", " ").split()
        if not tokens:
            raise _ArgError("--entity-ids requires at least one book id.")
        ids = []
        for token in tokens:
            parsed = parse_book_id(token)
            if parsed is None:
                raise _ArgError("")  # parse_book_id printed the cause
            ids.append(parsed)
        with CalibreDB(db_path) as db:
            known = set(db.all_ids())
        unknown = [i for i in ids if i not in known]
        if unknown:
            raise _ArgError(
                "--entity-ids: unknown book id(s): "
                + ", ".join(str(i) for i in unknown)
            )
        args._entity_scope = ids
        return
    with CalibreDB(db_path) as db:
        try:
            args._entity_scope = sorted(db.compile_search(search).evaluate())
        except Exception as e:
            raise _ArgError(f"--entity-search: {e}") from None


def _entity_scope(args) -> list[int] | None:
    """The stashed scope (resolve_entity_scope ran in dispatch_write)."""
    return getattr(args, "_entity_scope", None)


def _collect_rename_entity(args, quiet):
    if not getattr(args, "rename_entity", None):
        return []
    kind, old, new = args.rename_entity
    scope = _entity_scope(args)
    return [
        (
            f"rename {kind} {old!r} -> {new!r}",
            action_rename_entity(
                kind,
                old,
                new,
                restrict_to_book_ids=scope,
                split_multi=not getattr(args, "entity_literal", False),
                use_series_preference=bool(
                    getattr(args, "entity_series_preference", False)
                ),
                quiet=quiet,
            ),
        )
    ]


def _collect_remove_entity(args, quiet):
    pairs = getattr(args, "remove_entity", None) or []
    if not pairs:
        return []
    scope = _entity_scope(args)
    collected = []
    for kind, name in pairs:
        collected.append(
            (
                f"remove {kind} {name!r} everywhere",
                action_remove_entity(
                    kind, name, restrict_to_book_ids=scope, quiet=quiet
                ),
            )
        )
    return collected


def _collect_set_author_sort_name(args, quiet):
    if not getattr(args, "set_author_sort_name", None):
        return []
    name, sort = args.set_author_sort_name
    return [
        (
            f"set author sort of {name!r}",
            action_set_author_sort_name(name, sort, quiet=quiet),
        )
    ]


def _collect_set_link_map(args, quiet):
    if not getattr(args, "set_link_map", None):
        return []
    kind, pairs_raw = args.set_link_map
    # #305: refuse protected labels at the argument door, before any
    # WritableCalibreDB opens (matching _entity_kind_door).
    _refuse_forbidden_column(kind)
    mapping = parse_link_pairs(pairs_raw)
    return [
        (
            f"set {kind} link map",
            action_set_link_map(kind, mapping, quiet=quiet),
        )
    ]


def _collect_set_author_sort(args, quiet):
    if not getattr(args, "set_author_sort", None):
        return []
    book_id = _require_id(args.set_author_sort[0])
    return [
        (
            f"set author sort of book {book_id}",
            action_set_author_sort(book_id, args.set_author_sort[1], quiet=quiet),
        )
    ]


def _collect_set_title_sort(args, quiet):
    if not getattr(args, "set_title_sort", None):
        return []
    book_id = _require_id(args.set_title_sort[0])
    return [
        (
            f"set title sort of book {book_id}",
            action_set_title_sort(book_id, args.set_title_sort[1], quiet=quiet),
        )
    ]


_COLLECTORS: list[Callable] = [
    _collect_set_title,
    _collect_set_authors,
    _collect_set_rating,
    _collect_set_pubdate,
    _collect_clear_pubdate,
    _collect_set_comments,
    _collect_clear_comments,
    _collect_set_column,
    _collect_clear_column,
    _collect_add_tag,
    _collect_remove_tag,
    _collect_set_identifier,
    _collect_clear_identifier,
    _collect_set_series,
    _collect_set_tags,
    _collect_set_timestamp,
    _collect_set_series_index,
    _collect_set_custom_series_index,
    _collect_clear_series,
    _collect_set_publisher,
    _collect_clear_publisher,
    _collect_set_languages,
    _collect_clear_languages,
    _collect_add_format,
    _collect_add_format_file,
    _collect_remove_format,
    _collect_set_cover,
    _collect_remove_book,
    _collect_rename_entity,
    _collect_remove_entity,
    _collect_set_author_sort,
    _collect_set_title_sort,
    _collect_set_author_sort_name,
    _collect_set_link_map,
]


# The single-book verb dests live in dests.py (the one shared source for
# every parallel dest list); re-exported here because setwrite's
# combination guard and the tests read them as writeops.SINGLE_BOOK_DESTS.


def dispatch_write(args, db_path: str) -> int | None:
    try:
        if getattr(args, "rename_entity", None) or getattr(args, "remove_entity", None):
            # The scope resolves once, read-only, before any action is
            # built (issue #186 slice E).
            resolve_entity_scope(args, db_path)

        # The multi-verb decision must be known before actions are built (it
        # silences their per-verb prints in favour of a post-commit summary).
        # Repeated --add-tag/--remove-tag flags count individually: three tag
        # adds are three mutations and deserve the same single transaction.
        verb_count = sum(1 for dest in SINGLE_BOOK_DESTS if getattr(args, dest, None))
        verb_count += max(0, len(getattr(args, "add_tag", None) or []) - 1)
        verb_count += max(0, len(getattr(args, "remove_tag", None) or []) - 1)
        quiet = bool(getattr(args, "quiet", False)) or verb_count > 1

        collected = []
        for collect in _COLLECTORS:
            collected.extend(collect(args, quiet))
    except _ArgError as e:
        if str(e):
            print(f"ERROR: {e}", file=sys.stderr)
        return 2

    if not collected:
        return None
    if len(collected) == 1:
        _label, action = collected[0]
        if action is None and _label == "remove book (dry run)":
            return _remove_book_dry_run(db_path, parse_book_id(args.remove_book))
        return run_write(db_path, action)
    if any(label.startswith("remove book") for label, _ in collected):
        print(
            "ERROR: --remove-book cannot be combined with other write verbs.",
            file=sys.stderr,
        )
        return 2
    return run_write_batch(db_path, collected, quiet=getattr(args, "quiet", False))


def write_from_opf(args) -> int:
    """Import one reviewed OPF through the library's native writer."""
    from pathlib import Path

    import sqlite3 as _sqlite3

    from cquarry.db import CalibreDB
    from cquarry.helpers import find_db, safe_data_relpath
    from cquarry.opf import parse_opf
    from cquarry.write import WritableCalibreDB

    raw_id, raw_path = args.set_from_opf
    try:
        book_id = _require_id(raw_id)
        path = Path(raw_path).expanduser().resolve(strict=True)
        content = path.read_bytes()
        metadata = parse_opf(content)
        for label in (*metadata["custom_columns"], *metadata["link_maps"]):
            _refuse_forbidden_column(label)
        cover = None
        if href := metadata["cover_href"]:
            parts = safe_data_relpath(href, strict=True)
            if parts is None:
                raise ValueError("Invalid OPF cover path")
            cover = path.parent.joinpath(*parts).resolve()
            if not cover.is_relative_to(path.parent):
                raise ValueError("OPF cover path must stay beside the source OPF")
            cover = cover if cover.is_file() else None
    except (_ArgError, OSError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    db_path = find_db(args.db)
    with CalibreDB(db_path) as db:
        if book_id not in db.all_ids():
            print(f"ERROR: unknown book ID {book_id}.", file=sys.stderr)
            return 2
    # The identity cross-check (#283): parse_opf exposes the sidecar's
    # Calibre book id, the signal the engine's recovery scan matches
    # folders by. A stamped id from another book is surfaced in the plan
    # and at apply, never refused: transplanting a reviewed OPF into a
    # different book is supported flow (the uuid round-trip contract).
    stamped = metadata.get("calibre_book_id")
    stamped_id = None
    if stamped is not None:
        try:
            stamped_id = int(str(stamped).strip())
        except ValueError:
            stamped_id = None
    transplant_note = None
    if stamped_id is not None and stamped_id != book_id:
        transplant_note = (
            f"NOTE: the OPF is stamped for book {stamped_id}, not the "
            f"target book {book_id}; the target keeps its own identity."
        )
    if not args.apply:
        print(
            f"OPF import plan: {path} -> book #{book_id}. Use --apply with --backup-dir."
        )
        if transplant_note:
            # The advisory channel, like apply's note: a stdout-only
            # consumer then sees the disagreement at both phases.
            print(transplant_note, file=sys.stderr)
        return 0
    rc, _ = guards.preflight_write_rails(
        db_path, backup_dir=args.backup_dir, require_backup=True
    )
    if rc:
        return rc
    try:
        with WritableCalibreDB(db_path) as writer:
            changed = writer.set_metadata_from_opf(book_id, content, cover=cover)
    except _sqlite3.OperationalError as exc:
        print(guards.format_lock_error(exc), file=sys.stderr)
        return 1
    except (OSError, ValueError) as exc:
        print(f"ERROR: OPF import failed: {exc}", file=sys.stderr)
        return 1
    if not args.quiet:
        if transplant_note:
            print(transplant_note, file=sys.stderr)
        print(
            f"{'Imported OPF into' if changed else 'No OPF changes for'} book #{book_id}."
        )
    return 0
