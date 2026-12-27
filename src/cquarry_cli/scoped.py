"""Typed reads of a fixed set of books (#399).

``RestrictedView`` narrows reports; it still carries the whole database, so it
must never be handed to anything that isn't trusted with the library. This is
the other thing: an object that only answers the operations in ``OPERATIONS``,
for books that its owner chose when opening it.

Rules that hold everywhere here:

* The scope can only shrink. When the library changes, the selection is made
  again and only books that were in it before stay.
* Nothing returned names a path, a database ID or a book outside the scope.
* Every answer is an outcome with a status; errors never carry details of the
  library.

It protects against wrong requests, not against code in the same process.
"""

from __future__ import annotations

import os
import secrets
import stat
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from cquarry.db import CalibreDB
from cquarry.helpers import SENTINEL_DATE_PREFIXES, strip_html

from cquarry_cli.contract import check

OUTCOME = "cquarry-outcome/1"
MAX_PAGE = 100
MAX_TEXT = 4000
MAX_ITEMS = 100

_TEXT = {"type": ["string", "null"], "maxLength": MAX_TEXT}
_LIST = {
    "type": "array",
    "items": {"type": "string", "maxLength": MAX_TEXT},
    "maxItems": MAX_ITEMS,
}
#: The fields a scope can show, and what each one looks like.
FIELDS: dict[str, dict] = {
    "title": _TEXT,
    "authors": _LIST,
    "series": _TEXT,
    "series_index": {"type": ["number", "null"]},
    "tags": _LIST,
    "publisher": _TEXT,
    "pubdate": _TEXT,
    "languages": _LIST,
    "formats": _LIST,
    "rating": {"type": ["number", "null"], "description": "Stars, 0.5 to 5"},
    "timestamp": _TEXT,
    "identifiers": {"type": "object"},
    "comments": _TEXT,
}
#: Shown unless the owner of the scope chooses the fields.
DEFAULT_FIELDS = (
    "title",
    "authors",
    "series",
    "series_index",
    "tags",
    "publisher",
    "pubdate",
    "languages",
    "formats",
)
_SORTS = ("title", "authors", "series", "pubdate", "timestamp")
_HANDLE = {"type": "string", "minLength": 1, "maxLength": 64}
_CHOSEN = {
    "type": "array",
    "items": {"type": "string", "enum": list(FIELDS)},
    "minItems": 1,
    "uniqueItems": True,
    "description": "Fields to return; without it, every field of the scope",
}
_BOOK = {
    "type": "object",
    "properties": {
        "handle": _HANDLE,
        "fields": {
            "type": "object",
            "properties": FIELDS,
            "additionalProperties": False,
        },
        "cut": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Fields that were too long and are incomplete",
        },
    },
    "required": ["handle", "fields", "cut"],
    "additionalProperties": False,
}

#: The whole surface. ``run`` dispatches from this table, and the published
#: descriptions are this table.
OPERATIONS: dict[str, dict] = {
    "scope.describe": {
        "summary": "Say how many books are in the scope and what can be read",
        "input": {"type": "object", "properties": {}, "additionalProperties": False},
        "output": {
            "type": "object",
            "properties": {
                "books": {"type": "integer", "minimum": 0},
                "left_scope": {
                    "type": "integer",
                    "minimum": 0,
                    "description": "Books that were removed, or no longer match",
                },
                "fields": {
                    "type": "array",
                    "items": {"type": "string", "enum": list(FIELDS)},
                },
                "page_limit": {"type": "integer"},
            },
            "required": ["books", "left_scope", "fields", "page_limit"],
            "additionalProperties": False,
        },
        "statuses": ["clean", "partial", "refused", "stale", "failed"],
    },
    "books.list": {
        "summary": "List books in the scope, optionally those whose field contains a text",
        "input": {
            "type": "object",
            "properties": {
                "fields": _CHOSEN,
                "match": {
                    "type": "object",
                    "properties": {
                        "field": {"type": "string", "enum": list(FIELDS)},
                        "contains": {
                            "type": "string",
                            "minLength": 1,
                            "maxLength": 200,
                        },
                    },
                    "required": ["field", "contains"],
                    "additionalProperties": False,
                },
                "sort": {
                    "type": "string",
                    "enum": list(_SORTS),
                    "description": "By default the first of these in the scope",
                },
                "descending": {"type": "boolean", "default": False},
                "offset": {"type": "integer", "minimum": 0, "default": 0},
                "limit": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": MAX_PAGE,
                    "default": 20,
                },
            },
            "additionalProperties": False,
        },
        "output": {
            "type": "object",
            "properties": {
                "books": {"type": "array", "items": _BOOK, "maxItems": MAX_PAGE},
                "matching": {"type": "integer", "minimum": 0},
                "next_offset": {"type": ["integer", "null"]},
            },
            "required": ["books", "matching", "next_offset"],
            "additionalProperties": False,
        },
        "statuses": ["clean", "partial", "not-found", "refused", "stale", "failed"],
    },
    "books.get": {
        "summary": "Read one book by the handle that a list returned",
        "input": {
            "type": "object",
            "properties": {"handle": _HANDLE, "fields": _CHOSEN},
            "required": ["handle"],
            "additionalProperties": False,
        },
        "output": _BOOK,
        "statuses": ["clean", "not-found", "refused", "stale", "failed"],
    },
}


class ScopeError(ValueError):
    """The scope can't be opened. For its owner, so it says why."""


class _Stop(Exception):
    """An operation that ends without data."""

    def __init__(self, status: str, problem: str) -> None:
        super().__init__(problem)
        self.status = status


def _signature(path: Path) -> tuple:
    """Changes whenever the database, or its write-ahead log, does."""
    found = []
    for name in (path, path.with_name(path.name + "-wal")):
        try:
            info = os.lstat(name)
        except FileNotFoundError:
            found.append(None)
        else:
            found.append((info.st_dev, info.st_ino, info.st_mtime_ns, info.st_size))
    return tuple(found)


class ScopedLibrary:
    """Books chosen by the library's owner, readable through :meth:`run`.

    Choose them with exactly one of ``uuids``, ``ids``, ``search`` (a Calibre
    search) or ``virtual_library``. ``fields`` are the fields that can be read;
    descriptions, ratings, identifiers and the date added need to be named.
    """

    __slots__ = (
        "__books",
        "__db",
        "__fields",
        "__first",
        "__handles",
        "__library",
        "__path",
        "__rows",
        "__seen",
        "__select",
        "__tokens",
    )

    def __init__(
        self,
        library: str | os.PathLike,
        *,
        uuids: Iterable[str] | None = None,
        ids: Iterable[int] | None = None,
        search: str | None = None,
        virtual_library: str | None = None,
        fields: Iterable[str] = DEFAULT_FIELDS,
    ) -> None:
        self.__db = None
        given = {
            "uuids": uuids,
            "ids": ids,
            "search": search,
            "virtual_library": virtual_library,
        }
        chosen = [(kind, value) for kind, value in given.items() if value is not None]
        if len(chosen) != 1:
            raise ScopeError(f"choose the books with exactly one of {', '.join(given)}")
        self.__select = self.__checked(*chosen[0])
        self.__fields = tuple(dict.fromkeys(fields))
        if not self.__fields or set(self.__fields) - FIELDS.keys():
            raise ScopeError(f"fields must be some of {', '.join(FIELDS)}")
        if not str(library).strip():
            raise ScopeError("name the library folder")
        try:
            self.__path = Path(library).resolve(strict=True) / "metadata.db"
            self.__open()
            self.__library = self.__db.get_library_uuid()
            self.__books = self.__resolve()
        except ScopeError:
            self.close()
            raise
        except Exception as exc:
            self.close()
            raise ScopeError(f"the scope can't be opened: {exc}") from exc
        kind, value = self.__select
        missing = len(value) - len(self.__books) if kind in ("uuids", "ids") else 0
        if not self.__library or missing or not self.__books:
            self.close()
            raise ScopeError(
                "the library has no identity"
                if not self.__library
                else f"{missing} of the chosen books aren't in this library"
                if missing
                else "no book was chosen"
            )
        self.__first = len(self.__books)
        self.__handles: dict[str, tuple[int, str]] = {}
        self.__tokens: dict[tuple[int, str], str] = {}

    @staticmethod
    def __checked(kind: str, value: Any) -> tuple[str, Any]:
        if kind in ("search", "virtual_library"):
            if not isinstance(value, str) or not value.strip():
                raise ScopeError(f"{kind} is blank")
            return kind, value
        wanted = str if kind == "uuids" else int
        items = frozenset([value] if isinstance(value, str) else value)
        if not items or any(
            not isinstance(item, wanted) or isinstance(item, bool) or not item
            for item in items
        ):
            raise ScopeError(f"{kind} must list at least one book")
        return kind, items

    def __enter__(self) -> ScopedLibrary:
        return self

    def __exit__(self, *_exc) -> None:
        self.close()

    def __repr__(self) -> str:
        return "<ScopedLibrary>"

    def close(self) -> None:
        if self.__db is not None:
            self.__db.close()
            self.__db = None

    # --- the selection ----------------------------------------------------------------

    def __open(self) -> None:
        if not stat.S_ISREG(os.lstat(self.__path).st_mode):
            raise ScopeError("metadata.db must be a file in the library folder")
        self.__seen = _signature(self.__path)
        self.__db = CalibreDB(str(self.__path))

    def __resolve(self) -> dict[int, str]:
        """The selected books in the library as it is now."""
        kind, value = self.__select
        self.__rows = {row["id"]: row for row in self.__db.get_all_books()}
        books = {n: row["uuid"] for n, row in self.__rows.items()}
        if kind == "uuids":
            return {n: uuid for n, uuid in books.items() if uuid in value}
        if kind == "ids":
            found = value
        elif kind == "search":
            found = self.__db.search(value)
        else:
            found = self.__db.resolve_vl(value)
        return {n: uuid for n, uuid in books.items() if n in found and uuid}

    def __refresh(self) -> None:
        """Check at every access that the scope still holds."""
        if self.__db is None:
            raise _Stop("refused", "the scope is closed")
        if (
            _signature(self.__path) == self.__seen
            and not self.__db.external_changes_detected()
        ):
            return
        before, self.__books = self.__books, {}
        self.close()
        try:
            self.__open()
            if self.__db.get_library_uuid() != self.__library:
                raise ValueError
            now = self.__resolve()
        except Exception:
            # Closed for good: the next call must not find an old selection.
            self.close()
            raise _Stop(
                "stale", "the library changed and must be opened again"
            ) from None
        self.__books = {n: uuid for n, uuid in before.items() if now.get(n) == uuid}

    # --- operations -------------------------------------------------------------------

    def run(self, operation: str, request: Any = None, *, version: int = 1) -> dict:
        """Check ``request`` against the operation's schema, then answer it."""
        known = next((name for name in OPERATIONS if name == operation), None)
        answer = {"schema": OUTCOME, "operation": known, "version": 1}
        try:
            if known is None or version != 1 or isinstance(version, bool):
                raise _Stop("refused", "this operation or version doesn't exist")
            request = {} if request is None else request
            if problems := check(OPERATIONS[known]["input"], request):
                return answer | {
                    "status": "refused",
                    "data": None,
                    "problems": problems,
                }
            self.__refresh()
            status, data = {
                "scope.describe": self.__describe,
                "books.list": self.__list,
                "books.get": self.__get,
            }[known](request)
        except _Stop as stop:
            return answer | {
                "status": stop.status,
                "data": None,
                "problems": [str(stop)],
            }
        except Exception as exc:
            problem = f"the library couldn't be read ({type(exc).__name__})"
            return answer | {"status": "failed", "data": None, "problems": [problem]}
        return answer | {"status": status, "data": data, "problems": []}

    def __describe(self, _request: dict) -> tuple[str, dict]:
        left = self.__first - len(self.__books)
        return "partial" if left else "clean", {
            "books": len(self.__books),
            "left_scope": left,
            "fields": list(self.__fields),
            "page_limit": MAX_PAGE,
        }

    def __chosen(self, request: dict) -> tuple[str, ...]:
        names = request.get("fields", self.__fields)
        self.__allow(names)
        return tuple(names)

    def __allow(self, names: Iterable[str]) -> None:
        if set(names) - set(self.__fields):
            raise _Stop("refused", "a field isn't part of this scope")

    def __list(self, request: dict) -> tuple[str, dict]:
        names = self.__chosen(request)
        sort = request.get("sort")
        if sort is None:
            sort = next((name for name in _SORTS if name in self.__fields), None)
        else:
            self.__allow([sort])
        ids = set(self.__books)
        if match := request.get("match"):
            self.__allow([match["field"]])
            wanted = match["contains"].casefold()
            ids = {n for n in ids if wanted in _words(self.__value(n, match["field"]))}
        start = request.get("offset", 0)
        end = start + request.get("limit", 20)
        key = {"title": "sort", "authors": "author_sort"}.get(sort, sort)
        sign = "-" if request.get("descending") else "+"
        order = [sign + key, "+id"] if key else [sign + "id"]
        rows = self.__db.list_books(
            ids=ids, sort=order, offset=start, limit=end - start
        )
        data = {
            "books": [self.__book(row["id"], names) for row in rows],
            "matching": len(ids),
            "next_offset": end if end < len(ids) else None,
        }
        if self.__first > len(self.__books):
            return "partial", data
        return "clean" if ids else "not-found", data

    def __get(self, request: dict) -> tuple[str, dict]:
        names = self.__chosen(request)
        found = self.__handles.get(request["handle"])
        if found is None:
            raise _Stop("not-found", "no book has this handle in this session")
        book_id, uuid = found
        if self.__books.get(book_id) != uuid:
            raise _Stop("stale", "this book changed or left the scope")
        return "clean", self.__book(book_id, names)

    def __book(self, book_id: int, names: Iterable[str]) -> dict:
        identity = (book_id, self.__books[book_id])
        handle = self.__tokens.get(identity)
        if handle is None:
            handle = self.__tokens[identity] = f"book_{secrets.token_urlsafe(18)}"
            self.__handles[handle] = identity
        fields, cut = {}, []
        for name in names:
            value = self.__value(book_id, name)
            fields[name] = _cut(value)
            if fields[name] != value:
                cut.append(name)
        return {"handle": handle, "fields": fields, "cut": cut}

    def __value(self, book_id: int, name: str) -> Any:
        if name == "comments":
            row = self.__db.get_book(book_id, include_comments=True)
            if row is None or row["uuid"] != self.__books[book_id]:
                raise _Stop("stale", "this book changed or left the scope")
            return strip_html(row["comments"]) if row["comments"] else None
        value = self.__rows[book_id][name]
        if name == "identifiers":
            return dict(value or {})
        if name == "series_index" and not self.__rows[book_id]["series"]:
            return None  # Calibre stores 1.0 for a book without a series
        if FIELDS[name] is _LIST:
            return [str(item) for item in value or ()]
        if name == "rating":
            return value / 2 if value else None
        if name in ("pubdate", "timestamp"):
            value = str(value or "")
            return None if value.startswith(SENTINEL_DATE_PREFIXES) else value or None
        return value


def _words(value: Any) -> str:
    """A field as text to search in."""
    if isinstance(value, dict):
        value = [f"{key}:{text}" for key, text in value.items()]
    if isinstance(value, list):
        return "\n".join(value).casefold()
    return str("" if value is None else value).casefold()


def _cut(value: Any) -> Any:
    if isinstance(value, str):
        return value[:MAX_TEXT]
    if isinstance(value, list):
        return [item[:MAX_TEXT] for item in value[:MAX_ITEMS]]
    if isinstance(value, dict):
        return {
            str(key)[:MAX_TEXT]: str(text)[:MAX_TEXT]
            for key, text in list(value.items())[:MAX_ITEMS]
        }
    return value
