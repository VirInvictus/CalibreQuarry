"""The ``--search`` and ``--ids`` rules the run verbs share (#433)."""

from __future__ import annotations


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
