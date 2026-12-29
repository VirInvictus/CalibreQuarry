"""The ``--search`` and ``--ids`` rules the run verbs share (#433)."""

from __future__ import annotations

import sys


def selector_problem(search: str | None, ids: str | None) -> str | None:
    """Why the selectors can't be used as given, or None.

    A blank search matches every book in the engine, so a script with an empty
    variable would work on the whole library."""
    if search is not None and ids is not None:
        return "--search EXPR and --ids are exclusive"
    if search is not None and not search.strip():
        return "--search is blank; use --search true to name every book"
    if ids is not None and not ids.replace(",", " ").strip():
        return "--ids names no book"
    return None


def parse_ids(raw: str, flag: str = "--ids", what: str = "book") -> list[int]:
    """The numbers in a comma-separated list, once each, in the given order.

    ``-`` reads them from standard input, where ``--pick`` and ``--ids-only``
    put one on each line (#454). It can be read once."""
    ids = []
    if raw.strip() == "-":
        try:
            raw = sys.stdin.read()
        except UnicodeDecodeError:
            raise ValueError(f"{flag} -: standard input isn't text") from None
        raw = ",".join(raw.split())
        flag = f"{flag} - (standard input)"
    for part in raw.split(","):
        part = part.strip()
        if not part:
            continue
        try:
            ids.append(int(part))
        except ValueError:
            raise ValueError(
                f"invalid {what} id {part!r}; {flag} takes whole numbers "
                "separated by commas"
            ) from None
    if not ids:
        raise ValueError(f"{flag} names no {what}")
    return list(dict.fromkeys(ids))


def parse_book_id(raw: str, flag: str) -> int:
    """The one book id a flag names, or a ValueError that names the flag."""
    try:
        book_id = int(raw)
    except ValueError:
        book_id = 0
    if book_id < 1:
        raise ValueError(f"{flag} takes one book id (1 or higher), got {raw!r}")
    return book_id


def pick_targets(db) -> list[int]:
    """The books chosen in the picker, sorted; none when Esc cancels it.

    Raises ValueError where the picker can't open."""
    from cquarry_cli.picker import PickerError, choose_ids

    try:
        return sorted(choose_ids(db))
    except PickerError as e:
        raise ValueError(f"--from-pick {e}") from None


def resolve_selection(db, search: str | None, ids: str | None) -> list[int]:
    """The selected book ids, sorted; none when neither selector is given.

    Raises ValueError for a selector that can't be used and ParseException
    for a search that doesn't parse."""
    problem = selector_problem(search, ids)
    if problem:
        raise ValueError(problem)
    if search is not None:
        from cquarry_cli.restrict import evaluate_search

        return sorted(evaluate_search(db, search))
    if ids is None:
        return []
    chosen = sorted(parse_ids(ids))
    known = db.all_ids()
    unknown = [str(i) for i in chosen if i not in known]
    if unknown:
        raise ValueError(
            f"unknown book id{'s' if len(unknown) > 1 else ''} "
            f"{', '.join(unknown[:8])}{', ...' if len(unknown) > 8 else ''} "
            "(missing from the library)"
        )
    return chosen


def resolve_targets(db, args) -> list[int]:
    """:func:`resolve_selection` over parsed flags, for the verbs that treat a
    search that doesn't parse as a usage error."""
    from cquarry.search import ParseException

    try:
        return resolve_selection(
            db, getattr(args, "search", None), getattr(args, "ids", None)
        )
    except ParseException as e:
        raise ValueError(f"could not parse the search expression: {e}") from None
