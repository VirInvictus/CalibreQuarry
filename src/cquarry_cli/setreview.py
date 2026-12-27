"""``--select``: leave single books out of a batch edit before it is saved (#448).

The questions come from a preview on the engine's in-memory copy, so each one
shows what the edit would do to that book. Nothing is written here."""

from __future__ import annotations

import sys
from collections.abc import Callable, Iterable

from cquarry_cli.preview import change_lines, file_op_line, preview_pass


def _say(text: str = "") -> None:
    # Standard output stays free for the report.
    print(text, file=sys.stderr)


def ask(question: str, answers: str, default: str = "") -> str:
    """One letter of ``answers``. The end of input counts as the last one,
    which has to be the answer that changes nothing."""
    while True:
        print(question, end="", file=sys.stderr, flush=True)
        line = sys.stdin.readline()
        if not line:
            _say()
            return answers[-1]
        letter = line.strip().lower()[:1] or default
        if letter and letter in answers:
            return letter


def _listed(ids: Iterable[int]) -> str:
    ids = sorted(ids)
    return ", ".join(map(str, ids[:8])) + (
        f" and {len(ids) - 8} more" if len(ids) > 8 else ""
    )


def _plan(db_path: str, work: Callable, ids: list[int]):
    """``(exit code, {book: changes}, {book: file operations})``."""
    rc, rows, payload = preview_pass(
        db_path, lambda handle: work(handle, ids), context_label="--select"
    )
    failed = [r for r in rows if r["status"] in ("failed", "unsupported")]
    for row in failed:
        _say(f"ERROR: book {row['id']}, {row['verb']}: {row['detail']}")
    if rc or failed:
        return rc or 1, {}, {}
    ops: dict[int, list[str]] = {}
    changes = {int(bid): fields for bid, fields in payload["books"].items() if fields}
    for op in payload["file_ops"]:
        bid = op["book_id"]
        # The path line already says that the folder and its files are renamed.
        if op["action"] in ("move_book", "rename_format") and "path" in changes.get(
            bid, {}
        ):
            continue
        ops.setdefault(bid, []).append(file_op_line(op))
    for bid in ops:
        changes.setdefault(bid, {})
    return 0, changes, ops


def _show(bid: int, titles: dict[int, str], changes: dict, ops: dict) -> None:
    title = "".join(c if c.isprintable() else " " for c in titles.get(bid) or "")
    _say(f"book {bid} ({title}):")
    for line in change_lines(changes.get(bid, {})):
        _say(f"  {line}")
    for line in ops.get(bid, ()):
        _say(f"  file: {line}")


def choose_books(
    db_path: str, ids: list[int], titles: dict[int, str], work: Callable
) -> tuple[int, list[int]]:
    """Ask about every book the edit changes; ``(exit code, books to edit)``.

    ``work(handle, ids)`` runs the edit on a preview handle. Books the edit
    leaves as they are stay in, since nothing happens to them."""
    rc, changes, ops = _plan(db_path, work, ids)
    if rc:
        return rc, []
    asked = [bid for bid in ids if bid in changes]
    if not asked:
        return 0, ids
    others = changes.keys() - set(ids)
    if others:
        _say(
            f"This also re-spells a shared name on book(s) {_listed(others)}, "
            "which you didn't choose."
        )
    kept: set[int] = set()
    for number, bid in enumerate(asked, 1):
        _say(f"\n[{number} of {len(asked)}]")
        _show(bid, titles, changes, ops)
        answer = ask("Change this book? [y]es, [n]o, [a]ll the rest, [q]uit: ", "ynaq")
        if answer == "q":
            return 0, []
        if answer == "a":
            kept.update(asked[number - 1 :])
            break
        if answer == "y":
            kept.add(bid)
    if not kept:
        return 0, []
    left_out = set(asked) - kept
    chosen = [bid for bid in ids if bid not in left_out]

    # The answers took time, and leaving a book out can change what happens to
    # the others, so what is about to be written is worked out again.
    rc, now, now_ops = _plan(db_path, work, chosen)
    if rc:
        return rc, []
    if anyway := left_out & now.keys():
        _say(
            f"ERROR: book(s) {_listed(anyway)} would change anyway: they share a "
            "name with a book you kept, and this edit re-spells it for all of "
            "them. Nothing was written."
        )
        return 1, []
    moved = [
        bid
        for bid in sorted(now.keys() | kept)
        if (now.get(bid), now_ops.get(bid)) != (changes.get(bid), ops.get(bid))
    ]
    if moved:
        _say("\nThe edit now does something else to these books:")
        for bid in moved:
            _show(bid, titles, now, now_ops)
        if ask("Go ahead? [y]es, [n]o: ", "yn") == "n":
            return 0, []
    return 0, chosen
