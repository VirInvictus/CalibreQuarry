"""How a changed value is shown: only what changed, marked on a terminal."""

from __future__ import annotations

from difflib import SequenceMatcher

from cquarry_cli.style import C_ERR, C_OK, color

_LONG = 60
_CONTEXT = 20
#: Past this size a character-by-character comparison costs too much.
_MATCH_LIMIT = 400


def _shared_ends(old: str, new: str) -> tuple[int, int]:
    """How many characters the two texts share at the start and at the end."""
    room = min(len(old), len(new))
    start = 0
    while start < room and old[start] == new[start]:
        start += 1
    end = 0
    while end < room - start and old[-1 - end] == new[-1 - end]:
        end += 1
    return start, end


def _marked(text: str, spans: list[tuple[int, int]], role: str) -> str:
    """``repr(text)`` with the changed parts colored; the escapes keep a value
    from acting on the terminal."""
    quote = '"' if "'" in text and '"' not in text else "'"

    def shown(part: str) -> str:
        return "".join(
            f"\\{c}" if c == quote else c if c in "'\"" else repr(c)[1:-1] for c in part
        )

    out, last = [], 0
    for start, stop in spans:
        out += [shown(text[last:start]), color(shown(text[start:stop]), role)]
        last = stop
    return quote + "".join([*out, shown(text[last:])]) + quote


def _text_change(old: str, new: str) -> str:
    start, end = _shared_ends(old, new)
    old_stop, new_stop = len(old) - end, len(new) - end
    removed, added = [(start, old_stop)], [(start, new_stop)]
    if max(old_stop - start, new_stop - start) <= _MATCH_LIMIT:
        matcher = SequenceMatcher(
            None, old[start:old_stop], new[start:new_stop], autojunk=False
        )
        # Scattered single letters in common say nothing about the edit.
        if matcher.ratio() >= 0.5:
            codes = [c for c in matcher.get_opcodes() if c[0] != "equal"]
            removed = [(start + a, start + b) for _, a, b, _, _ in codes]
            added = [(start + a, start + b) for _, _, _, a, b in codes]
    sides = []
    for text, stop, spans, role in (
        (old, old_stop, removed, C_ERR),
        (new, new_stop, added, C_OK),
    ):
        first, last = 0, len(text)
        if max(len(old), len(new)) > _LONG:
            first = max(0, start - _CONTEXT)
            last = min(len(text), max(stop + _CONTEXT, first + _LONG))
            if last - first > 3 * _LONG:
                last = first + 3 * _LONG
        shown = [
            (max(a, first) - first, min(b, last) - first)
            for a, b in spans
            if a < b and a < last
        ]
        body = _marked(text[first:last], shown, role)
        sides.append(
            f"{'...' if first else ''}{body}{'...' if last < len(text) else ''}"
        )
    return " -> ".join(sides)


def items_change(added, removed) -> str:
    return ", ".join(
        [color(f"+ {item!r}", C_OK) for item in added]
        + [color(f"- {item!r}", C_ERR) for item in removed]
    )


def change(old, new) -> str:
    """One changed value as text. Lists show what came and went; an order that
    changed shows both orders."""
    if isinstance(old, (list, tuple)) and isinstance(new, (list, tuple)):
        added = [item for item in new if item not in old]
        removed = [item for item in old if item not in new]
        kept = [item for item in old if item in new]
        if (added or removed) and kept == [item for item in new if item in old]:
            return items_change(added, removed)
        return f"{list(old)!r} -> {list(new)!r}"
    if isinstance(old, str) and isinstance(new, str) and old and new:
        return _text_change(old, new)
    return " -> ".join(_short(value) for value in (old, new))


def _short(value) -> str:
    text = repr(value)
    return text if len(text) <= 3 * _LONG else text[: 3 * _LONG - 3] + "..."
