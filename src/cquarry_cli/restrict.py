"""The --restrict scoping view (Phase 19 A.2).

A read-only CalibreDB subclass whose universe is the set of book ids
matching a --restrict search expression (a virtual library reaches it
the same way, as ``--restrict 'vl:Name'``). The view scopes only the
inputs the read surface consumes; every predicate and stat is still
derived by cquarry over the restricted universe: the analytics
functions and the integrity predicates call ``get_all_books()`` through
the view, the series rollup recomputes from the scoped rows, and wing
resolution intersects. Re-deriving any of those here would fork
cquarry's logic; scoping the inputs does not.

The three aggregation methods that are SQL inside cquarry (entity counts,
format stats, tag counts) are recounted from the scoped book rows and
merged with the real rows' secondary columns where those exist, so
``--entities``, ``--format-stats``, and ``--tags`` show restricted counts
instead of global ones.
"""

import argparse

from cquarry.db import CalibreDB
from cquarry_cli.dests import WRITE_FLAG_DESTS


# The write-verb dests (single-book verbs, set-mode target sources, and
# every --batch-* verb): the refusal gate reads the shared aggregate from
# dests.py, the one source every parallel dest list is cut from.
_WRITE_FLAG_DESTS = WRITE_FLAG_DESTS


def restrict_refusal(args: argparse.Namespace) -> str | None:
    """Why --restrict cannot compose with this invocation, or None if it can."""
    for dest in _WRITE_FLAG_DESTS:
        if getattr(args, dest, None):
            return (
                "scopes read modes only; write targets are chosen by "
                "--ids/--from-search, not by restriction"
            )
    if getattr(args, "book", None) is not None or getattr(args, "untagged", False):
        return (
            "does not scope --book: an explicit id list is not a set to "
            "narrow (a scoped untagged sweep would also hide ids)"
        )
    if getattr(args, "show_card", None) is not None:
        return "does not scope --show-card: it names one explicit book"
    if getattr(args, "book_id", None) is not None:
        return "does not scope --id: it names one explicit book"
    if (
        getattr(args, "notes", None) is not None
        or getattr(args, "notes_show", None) is not None
        or getattr(args, "notes_search", None) is not None
    ):
        return (
            "does not scope --notes/--notes-show/--notes-search: entity "
            "notes hang off fields, not books"
        )
    if getattr(args, "relations", False):
        return (
            "does not scope --relations: the relationship catalogue covers "
            "the whole library"
        )
    if getattr(args, "vl_export", False):
        return "does not scope --vl-export: definitions belong to the whole library"
    return None


def stored_size(row: dict) -> int | float | None:
    """A format row's stored size, or None when it isn't a number: a damaged
    database can hold text there, and ``get_formats()`` passes it on (#572)."""
    size = row.get("size_bytes")
    return size if isinstance(size, (int, float)) else None


def evaluate_search(db: CalibreDB, expression: str) -> set[int]:
    """Validate before reading book rows and honor the active view.

    Under a restriction the user query composes with the compiled
    restriction at the AST level (`restriction & query`, #335): the
    combined query carries accurate metadata (locations, vl and
    saved-search refs, lazy-field use) where candidate piping evaluated
    the user query alone and narrowed only its answer set."""
    query = db.compile_search(expression)
    if isinstance(db, RestrictedView) and db.restrict_query is not None:
        return (db.restrict_query & query).evaluate()
    candidates = db.restrict_ids if isinstance(db, RestrictedView) else None
    return query.evaluate(candidates)


class RestrictedView(CalibreDB):
    """A CalibreDB read view limited to a fixed set of book ids.

    Built from an already-open CalibreDB (whose ``__dict__`` is shared,
    so the connection, cache, and helpers carry over). Every method not
    overridden here behaves exactly as the real database's, but sees the
    restricted universe through the overridden collection methods.
    """

    def __init__(self, db: CalibreDB, ids: set[int], query=None):
        self.__dict__.update(db.__dict__)
        self._ids = frozenset(ids)
        self._origin = db
        # #335: the compiled restriction, when the caller has one, lets
        # evaluate_search compose `restriction & query` at the AST level
        # (accurate combined metadata); candidate piping stays the
        # fallback for callers that only carry the id set.
        self._restrict_query = query

    @property
    def restrict_ids(self) -> frozenset[int]:
        return self._ids

    @property
    def restrict_query(self):
        return self._restrict_query

    @property
    def origin(self) -> CalibreDB:
        """The unrestricted database behind the view.

        For the few checks that are library-shape rather than book-set
        shaped (the tree audit's orphan classes): a directory is orphan
        or not with respect to the whole library, whatever the active
        restriction is.
        """
        return self._origin

    # The origin opens the full-text and notes files and closes them with
    # itself. Opened here, nothing would.

    def _fts_connect(self):
        return self._origin._fts_connect()

    def _notes_connect(self):
        return self._origin._notes_connect()

    # --- the collection methods every mode and predicate consumes ---

    def get_all_books(self) -> list[dict]:
        return [b for b in CalibreDB.get_all_books(self) if b["id"] in self._ids]

    def list_books(
        self,
        *,
        ids=None,
        sort: str | list[str] = "sort",
        descending: bool = False,
        offset: int = 0,
        limit: int | None = None,
    ) -> list[dict]:
        scoped = (
            sorted(self._ids) if ids is None else [i for i in ids if i in self._ids]
        )
        return CalibreDB.list_books(
            self,
            ids=scoped,
            sort=sort,
            descending=descending,
            offset=offset,
            limit=limit,
        )

    def count_books(self) -> int:
        return len(self.get_all_books())

    def all_ids(self) -> set[int]:
        return set(self._ids)

    def search(self, query: str) -> set[int]:
        return CalibreDB.search(self, query) & self._ids

    def resolve_vl(self, vl_name: str) -> set[int]:
        return CalibreDB.resolve_vl(self, vl_name) & self._ids

    def get_all_tags(self) -> list[str]:
        # Distinct tags across the restricted books (the real method reads
        # the tags table globally; the scoped universe is the book rows).
        tags = {t for b in self.get_all_books() for t in (b["tags"] or [])}
        return sorted(tags)

    def get_tag_counts(self) -> list[tuple[str, int]]:
        # Same derivation as get_all_tags, with counts: a global link-row
        # COUNT becomes per-book counting over the scoped rows, so
        # --restrict ... --tags obeys the universe instead of printing the
        # library-wide counts (the last read mode outside the view; spec
        # 3.4). Tags no scoped book carries do not appear, matching the
        # get_entities recount.
        counts: dict[str, int] = {}
        for b in self.get_all_books():
            for tag in b["tags"] or []:
                counts[tag] = counts.get(tag, 0) + 1
        return sorted(counts.items())

    def get_dirtied_books(self) -> list[int]:
        return [i for i in CalibreDB.get_dirtied_books(self) if i in self._ids]

    def get_annotations_dirtied_books(self) -> list[int]:
        return [
            i for i in CalibreDB.get_annotations_dirtied_books(self) if i in self._ids
        ]

    def get_conversion_profiles(self, book_id: int | None = None) -> list[dict]:
        if book_id is not None and book_id not in self._ids:
            return []
        return [
            row
            for row in CalibreDB.get_conversion_profiles(self, book_id)
            if row["book"] in self._ids
        ]

    def get_last_read_positions(
        self,
        book_id: int | None = None,
        *,
        fmt: str | None = None,
        user: str | None = None,
        order_by: str | None = None,
        limit: int | None = None,
    ) -> list[dict]:
        if book_id is not None and book_id not in self._ids:
            return []
        rows = [
            row
            for row in CalibreDB.get_last_read_positions(
                self,
                book_id,
                fmt=fmt,
                user=user,
                order_by=order_by,
                limit=limit if book_id is not None else None,
            )
            if row["book"] in self._ids
        ]
        if book_id is None and limit is not None and limit >= 0:
            return rows[:limit]
        return rows

    def get_annotations(
        self,
        book_id: int | None = None,
        *,
        sort_by_cfi: bool = False,
        book_ids=None,
    ) -> list[dict]:
        if book_id is not None and book_id not in self._ids:
            return []
        return [
            row
            for row in CalibreDB.get_annotations(
                self, book_id, sort_by_cfi=sort_by_cfi, book_ids=book_ids
            )
            if row["book"] in self._ids
        ]

    def get_annotations_filtered(
        self,
        *,
        book_id: int | None = None,
        user_type: str | None = None,
        user: str | None = None,
        kind: str | None = None,
        style: dict[str, str] | None = None,
        include_removed: bool = False,
        limit: int | None = None,
        book_ids=None,
    ) -> list[dict]:
        if book_id is not None and book_id not in self._ids:
            return []
        rows = [
            row
            for row in CalibreDB.get_annotations_filtered(
                self,
                book_id=book_id,
                user_type=user_type,
                user=user,
                kind=kind,
                style=style,
                include_removed=include_removed,
                limit=None,
                book_ids=book_ids,
            )
            if row["book"] in self._ids
        ]
        return rows[:limit] if limit is not None else rows

    def search_annotations(
        self,
        query: str,
        *,
        book_id: int | None = None,
        stemmed: bool = True,
        limit: int | None = None,
        book_ids=None,
        user_type: str | None = None,
        user: str | None = None,
        annotation_type: str | None = None,
        ignore_removed: bool = True,
        include_snippets: bool = False,
        highlight_start: str = "",
        highlight_end: str = "",
        snippet_size: int = 32,
    ) -> list[dict]:
        if book_id is not None and book_id not in self._ids:
            return []
        scoped = self._ids if book_ids is None else self._ids.intersection(book_ids)
        return [
            row
            for row in CalibreDB.search_annotations(
                self,
                query,
                book_id=book_id,
                stemmed=stemmed,
                limit=limit,
                book_ids=list(scoped),
                user_type=user_type,
                user=user,
                annotation_type=annotation_type,
                ignore_removed=ignore_removed,
                include_snippets=include_snippets,
                highlight_start=highlight_start,
                highlight_end=highlight_end,
                snippet_size=snippet_size,
            )
            if row["book"] in self._ids
        ]

    def search_annotations_count(
        self,
        query: str,
        *,
        book_id: int | None = None,
        stemmed: bool = True,
        book_ids=None,
        user_type: str | None = None,
        user: str | None = None,
        annotation_type: str | None = None,
        ignore_removed: bool = True,
    ) -> int:
        """The scoped COUNT half of the row search above (#283): the
        engine's ``annotation_search_count`` gained the scope keywords in
        2.18 (upstream #212) and shares the row search's filter
        construction, so this answers the same request without fetching
        rows. An empty scope (a scoped ``book_ids`` missing the view)
        counts nothing, like the row search."""
        if book_id is not None and book_id not in self._ids:
            return 0
        scoped = self._ids if book_ids is None else self._ids.intersection(book_ids)
        return CalibreDB.annotation_search_count(
            self,
            query,
            book_id=book_id,
            stemmed=stemmed,
            book_ids=list(scoped),
            user_type=user_type,
            user=user,
            annotation_type=annotation_type,
            ignore_removed=ignore_removed,
        )

    def get_text_extractions(self, book_id: int | None = None) -> list[dict]:
        if book_id is not None and book_id not in self._ids:
            return []
        return [
            row
            for row in CalibreDB.get_text_extractions(self, book_id)
            if row["book"] in self._ids
        ]

    def load_custom_column(self, col_name: str) -> dict[int, object]:
        return {
            book: value
            for book, value in CalibreDB.load_custom_column(self, col_name).items()
            if book in self._ids
        }

    def search_book_text(
        self,
        query: str,
        *,
        fmt: str | None = None,
        ids: set[int] | None = None,
        snippets: bool = False,
        match_start: str = "",
        match_end: str = "",
        snippet_size: int = 64,
    ) -> dict[int, set[str]] | dict[int, dict[str, str]]:
        scoped_ids = self._ids if ids is None else self._ids.intersection(ids)
        return super().search_book_text(
            query,
            fmt=fmt,
            ids=scoped_ids,
            snippets=snippets,
            match_start=match_start,
            match_end=match_end,
            snippet_size=snippet_size,
        )

    # --- the per-book getters: outside the universe nothing exists ---

    def get_book(self, book_id: int, include_comments: bool = False):
        if book_id not in self._ids:
            return None
        return CalibreDB.get_book(self, book_id, include_comments)

    def get_book_dossier(self, book_id: int, *, include_comments: bool = False):
        if book_id not in self._ids:
            return None
        return CalibreDB.get_book_dossier(
            self, book_id, include_comments=include_comments
        )

    # --- the SQL-level aggregations, recounted over the scoped rows ---

    def get_entities(self, kind: str) -> list[dict]:
        # Counts recomputed from the scoped book rows (each book counts
        # once per linked entity, matching the real link-row semantics);
        # sort/link and entity ids merge back from the real rows by name.
        recount: dict[str, int] = {}
        for b in self.get_all_books():
            if kind == "authors":
                names = b["authors"] or []
            elif kind == "series":
                names = [b["series"]] if b["series"] else []
            elif kind == "publishers":
                names = [b["publisher"]] if b["publisher"] else []
            elif kind == "tags":
                names = b["tags"] or []
            elif kind == "languages":
                names = b["languages"] or []
            elif kind == "ratings":
                # get_all_books rows carry the RAW 0-10 int (never stars),
                # which is exactly the text the real rows name
                # (CAST(rating AS TEXT)): str() merges by name. The star
                # float is the trap -- a recount keyed on
                # int(round(stars*2)) would double every value; pinned by
                # test_restrict.
                names = [str(b["rating"])] if b["rating"] is not None else []
            else:
                # Unknown kinds raise through the real method, unchanged.
                return CalibreDB.get_entities(self, kind)
            for name in names:
                recount[name] = recount.get(name, 0) + 1
        # Merge with the real rows by name so sort/link and the entity id
        # survive; an entity absent from the real rows (link-table drift)
        # still reports its scoped count with empty secondary columns.
        by_name = {real["name"]: real for real in CalibreDB.get_entities(self, kind)}
        rows = []
        for name, count in recount.items():
            real = by_name.get(name) or {}
            rows.append(
                {
                    "id": real.get("id"),
                    "name": name,
                    "sort": real.get("sort", ""),
                    "link": real.get("link", ""),
                    "count": count,
                }
            )
        rows.sort(key=lambda r: r["name"] or "")
        return rows

    def get_format_stats(self) -> dict[str, dict[str, int]]:
        # Per-format counts and bytes over the scoped books, via the
        # per-book format rows (which carry size_bytes).
        stats: dict[str, dict[str, int]] = {}
        for b in self.get_all_books():
            for fmt, meta in CalibreDB.get_formats(self, b["id"]).items():
                slot = stats.setdefault(fmt.upper(), {"count": 0, "bytes": 0})
                slot["count"] += 1
                slot["bytes"] += stored_size(meta) or 0
        return dict(sorted(stats.items()))
