"""The annotations FTS search, discovery, and collection-v1 assembly
(issue #188).

Everything here is read-only: the module never imports ``cquarry.write``
or ``writeops``. The FTS search rides the engine's ``search_annotations``
(the built-in unicode61/porter tokenizers make ``annotations_fts`` and
its stemmed sibling fully queryable outside Calibre, unlike the
full-text-search.db sidecar); discovery and the collection-v1 export
read the same annotation rows through the restricted view when
``--restrict`` is active. ``--search-annotations`` composes with
``--restrict`` through the view's book-id intersection; the raw FTS5
``rank`` orders matches best-first, so the text render keeps that order
instead of re-sorting by book.
"""

from __future__ import annotations

import json
import sys
from typing import Any

from cquarry.db import CalibreDB

from cquarry_cli.modes.common import emit_json
from cquarry_cli.output import open_output
from cquarry_cli.style import C_DIM, C_HEADER, color


class AnnotationRequestError(ValueError):
    """A usage refusal from :func:`resolve_annotation_request`; the
    caller prints ``e`` and exits with ``e.exit_code`` (2 usage, 1 a
    search-parse failure)."""

    def __init__(self, message: str, *, exit_code: int = 2):
        super().__init__(message)
        self.exit_code = exit_code


def parse_annotation_user(raw: str | None) -> tuple[str | None, str | None]:
    """Parse ``--user`` as ``user_type:user`` or bare ``user``."""
    if not raw:
        return None, None
    text = raw.strip()
    if ":" in text:
        utype, _, uname = text.partition(":")
        return utype.strip() or None, uname.strip() or None
    return None, text or None


def resolve_annotation_request(
    db: CalibreDB,
    *,
    user: str | None = None,
    user_type: str | None = None,
    search: str | None = None,
) -> tuple[str | None, str | None, set[int] | None, str | None]:
    """The one qualifier and conflict resolver for the annotation read
    doors (#277): parses ``--user``'s optional ``TYPE:`` prefix, refuses
    a ``--user-type`` disagreement, evaluates the ``--search`` book
    scope, and represents an ABSENT selection (``None``) versus an
    EMPTY one (``set()``) explicitly, so a zero-book scope can never
    masquerade as an unscoped read. Side-effect-free: the zero-scope
    notice comes back as a string for the caller to print. Returns
    ``(user_type, user, matching_ids, notice)`` with the type prefix
    already merged into ``user_type``."""
    parsed_type, user_name = parse_annotation_user(user)
    if user_type is not None and parsed_type is not None and user_type != parsed_type:
        raise AnnotationRequestError(
            f"--user-type {user_type} disagrees with the type prefix in "
            f"--user ({parsed_type}:{user_name})."
        )
    scope: set[int] | None = None
    notice: str | None = None
    if search is not None:
        from cquarry_cli.restrict import evaluate_search

        try:
            scope = evaluate_search(db, search)
        except Exception as e:
            raise AnnotationRequestError(
                f"Error parsing search query: {e}", exit_code=1
            ) from e
        if not scope:
            notice = (
                f"No books matched the query: '{search}'. Emitting the empty result."
            )
    return user_type or parsed_type, user_name, scope, notice


def _titles_for_books(db: CalibreDB, book_ids: set[int]) -> dict[int, dict]:
    """The title map for these books (#273): a focused read resolves one
    book through the engine's indexed ``get_book`` and never hydrates
    the catalogue; an empty selection does nothing at all. A broad
    result retains the batched catalogue read the issue allows ("retain
    the batched approach"): the engine's ``list_books`` projects by
    filtering that same catalogue read, so it saves nothing here."""
    if not book_ids:
        return {}
    if len(book_ids) == 1:
        book = db.get_book(next(iter(book_ids)))
        return {book["id"]: book} if book else {}
    return {b["id"]: b for b in db.get_all_books()}


def _annot_text(annot_data: Any) -> str:
    """The human-facing text of one annotation row (the export render's
    derivation, reused for search hits)."""
    if isinstance(annot_data, dict):
        return (
            annot_data.get("highlighted_text")
            or annot_data.get("text")
            or annot_data.get("title")
            or ""
        )
    if isinstance(annot_data, str):
        try:
            return _annot_text(json.loads(annot_data))
        except ValueError, TypeError:
            return ""
    return ""


def run_annotations_search(
    db: CalibreDB,
    query: str,
    output: str | None = None,
    *,
    fmt: str | None = None,
    book_id: int | None = None,
    user_type: str | None = None,
    user: str | None = None,
    annotation_type: str | None = None,
    stemmed: bool = True,
    snippets: bool = False,
    matching_ids: set[int] | None = None,
    quiet: bool = False,
) -> int:
    """``--search-annotations QUERY``: ranked FTS5 search over the
    library's annotation index. ``--restrict`` scopes through the view's
    ``search_annotations`` override; ``matching_ids`` (a ``--search``
    expression's book set) narrows further. Text output keeps the FTS
    rank order; JSON carries the raw rows."""
    if fmt is not None and fmt != "json":
        print(
            "ERROR: --search-annotations supports --format json only.",
            file=sys.stderr,
        )
        return 2
    if not query.strip():
        print("ERROR: --search-annotations needs a non-empty query.", file=sys.stderr)
        return 2
    scoped = sorted(matching_ids) if matching_ids is not None else None
    try:
        rows = db.search_annotations(
            query,
            book_id=book_id,
            book_ids=scoped,
            stemmed=stemmed,
            user_type=user_type,
            user=user,
            annotation_type=annotation_type,
            include_snippets=snippets,
        )
    except Exception as e:
        # FTS5 MATCH syntax errors surface as sqlite3.OperationalError;
        # a parse failure is a usage problem (exit 1, matching --search's
        # parse door), never a traceback.
        print(f"ERROR: annotation search failed: {e}", file=sys.stderr)
        return 1

    titles = _titles_for_books(db, {row["book"] for row in rows})
    if fmt == "json":
        payload: list[dict[str, Any]] = []
        for row in rows:
            data = row.get("annot_data")
            if isinstance(data, str):
                try:
                    data = json.loads(data)
                except ValueError, TypeError:
                    pass
            entry = {
                "annot_row_id": row["id"],
                "annot_id": row.get("annot_id"),
                "book_id": row["book"],
                "title": (titles.get(row["book"], {}) or {}).get("title", ""),
                "format": row.get("format"),
                "user_type": row.get("user_type"),
                "user": row.get("user"),
                "kind": row.get("annot_type"),
                "timestamp": row.get("timestamp"),
                "rank": row.get("rank"),
                "text": _annot_text(data),
            }
            if snippets and row.get("snippet"):
                entry["snippet"] = row["snippet"]
            payload.append(entry)
        emit_json(
            payload,
            output,
            db.db_path,
            quiet=quiet,
            status=f"Exported {len(payload)} annotation matches to: {{dest}}",
            indent=2,
            ensure_ascii=False,
        )
        return 0

    with open_output(output, db.db_path) as (stream, out_path):
        stream.write(f"Annotation Search: {query!r} ({len(rows)} matches)\n")
        last_book = object()
        for row in rows:
            if row["book"] != last_book:
                last_book = row["book"]
                title = (titles.get(row["book"], {}) or {}).get("title", "")
                stream.write(f"\n  #{row['book']} {title}\n")
            data = row.get("annot_data")
            if isinstance(data, str):
                try:
                    data = json.loads(data)
                except ValueError, TypeError:
                    data = None
            kind = row.get("annot_type") or "annotation"
            text = _annot_text(data)
            stamp = (str(row.get("timestamp") or ""))[:10]
            stream.write(f"    [{row['id']}] {kind} {stamp}: {text}\n".rstrip() + "\n")
            if snippets and row.get("snippet"):
                stream.write(f"        ...{row['snippet']}...\n")

    if not quiet:
        print(f"{len(rows)} annotation match(es).")
        if out_path:
            print(f"Full report: {color(out_path, C_HEADER)}")
        elif not rows:
            print(
                color(
                    "No matches: the annotations_fts index builds with "
                    "Calibre 6+; a library Calibre never indexed has no "
                    "rows to search.",
                    C_DIM,
                )
            )
    return 0


def run_annotations_discovery(
    db: CalibreDB,
    which: str,
    output: str | None = None,
    *,
    fmt: str | None = None,
    quiet: bool = False,
) -> int:
    """The ``--list-users``/``--list-types``/``--list-styles`` discovery
    dumps. Library-shape reads over the annotation table (like --trash,
    ``--restrict`` does not scope them); the JSON payloads carry exactly
    what ``calibredb annotations`` lists."""
    if fmt is not None and fmt != "json":
        print(
            f"ERROR: --list-{which} supports --format json only.",
            file=sys.stderr,
        )
        return 2
    if which == "users":
        rows = [
            {"user_type": utype, "user": name}
            for utype, name in db.get_annotation_users()
        ]
        header = "Annotation users"
    elif which == "types":
        rows = [{"type": t} for t in db.get_annotation_types()]
        header = "Annotation types"
    else:
        rows = list(db.get_annotation_styles())
        header = "Highlight styles"
    if fmt == "json":
        emit_json(
            rows,
            output,
            db.db_path,
            quiet=quiet,
            status=f"Exported {len(rows)} {which} entries to: {{dest}}",
            indent=2,
            ensure_ascii=False,
        )
        return 0
    with open_output(output, db.db_path) as (stream, _out_path):
        stream.write(f"{header} ({len(rows)}):\n")
        for row in rows:
            stream.write(f"  {json.dumps(row, ensure_ascii=False)}\n")
    if not quiet:
        print(f"{len(rows)} {which} entr{'y' if len(rows) == 1 else 'ies'}.")
    return 0


def _parse_annotation_style(raw: str | None) -> dict[str, str] | None:
    """Parse ``--style`` as ``key=val[,key=val]`` or bare highlight color name."""
    if not raw:
        return None
    text = raw.strip()
    if not text:
        return None
    if "=" not in text:
        return {"which": text}
    out: dict[str, str] = {}
    for token in text.split(","):
        token = token.strip()
        if not token:
            continue
        if "=" not in token:
            raise ValueError(
                f"invalid --style entry {token!r}; use key=value pairs or a bare color name"
            )
        k, _, v = token.partition("=")
        out[k.strip()] = v.strip()
    return out or None


def _render_filtered_annotations(payload: list[dict], *, as_markdown: bool) -> str:
    """Render filtered annotation rows as Markdown or plain text."""
    lines: list[str] = []
    for entry in payload:
        title = entry.get("title") or f"Book {entry['book_id']}"
        if as_markdown:
            lines.append(f"# {title} (ID {entry['book_id']})")
        else:
            lines.append(f"{title} (ID {entry['book_id']})")
            lines.append("=" * len(lines[-1]))
        lines.append("")
        for row in entry["annotations"]:
            kind = row.get("kind") or row.get("annot_type") or "annotation"
            ts = (str(row.get("timestamp") or ""))[:10]
            data = row.get("annot_data")
            if isinstance(data, dict):
                text = (
                    data.get("highlighted_text")
                    or data.get("text")
                    or data.get("title")
                    or ""
                )
                note = data.get("notes") or data.get("note") or ""
            else:
                text = (
                    row.get("text") or row.get("title") or (str(data) if data else "")
                )
                note = row.get("notes") or ""
            prefix = f"[{ts}] {kind}" if ts else kind
            if as_markdown:
                lines.append(f"- **{prefix}**: {text}".rstrip())
                if note:
                    lines.append(f"  > {note}")
            else:
                lines.append(f"  {prefix}: {text}".rstrip())
                if note:
                    lines.append(f"    Note: {note}")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def run_annotations_export(
    db: CalibreDB,
    book_id: int | None,
    output: str | None = None,
    *,
    user: str | None = None,
    kind: str | None = None,
    style: str | None = None,
    sort_by_cfi: bool = False,
    user_type: str | None = None,
    matching_ids: set[int] | None = None,
    collection: bool = False,
    discovery: str | None = None,
    fmt: str | None = None,
    quiet: bool = False,
) -> int:
    """Dump e-reader highlights/bookmarks/notes as JSON, Markdown, or plain text.

    Composes ``get_annotations_filtered()``, ``get_annotations(sort_by_cfi=...)``,
    and ``export_annotations_markdown()`` (#104). Default ``fmt`` remains JSON
    so existing callers stay byte-identical. Issue #188 adds the discovery
    dumps (``--list-users``/``-types``/``-styles``, library-shape), the
    collection-v1 JSON export (``--collection``, one explicit book: the
    schema describes a single source book), the explicit ``--user-type``
    filter, and ``--search`` book scoping through ``matching_ids``.
    """
    if discovery is not None:
        return run_annotations_discovery(db, discovery, output, fmt=fmt, quiet=quiet)

    out_fmt = fmt or "json"
    if out_fmt not in ("json", "md", "text"):
        print(
            f"ERROR: --export-annotations supports --format json/md/text only (got {out_fmt!r}).",
            file=sys.stderr,
        )
        return 2
    if collection and out_fmt != "json":
        print(
            "ERROR: --collection exports the calibre_annotation_collection v1 "
            "JSON schema; drop --format or use --format json.",
            file=sys.stderr,
        )
        return 2
    if collection and book_id is None:
        print(
            "ERROR: --collection describes ONE source book: give --id BOOK_ID.",
            file=sys.stderr,
        )
        return 2

    parsed_user_type, user_name = parse_annotation_user(user)
    if (
        user_type is not None
        and parsed_user_type is not None
        and user_type != parsed_user_type
    ):
        print(
            f"ERROR: --user-type {user_type} disagrees with the type prefix "
            f"in --user ({parsed_user_type}:{user_name}).",
            file=sys.stderr,
        )
        return 2
    effective_user_type = user_type or parsed_user_type
    try:
        style_dict = _parse_annotation_style(style)
    except ValueError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2

    scope_ids = sorted(matching_ids) if matching_ids is not None else None
    if collection and style_dict is not None:
        # The engine's collection exporter has no style dimension; a
        # silently-dropped --style would export more rows than asked.
        print(
            "ERROR: --collection does not compose with --style (the "
            "collection exporter has no style dimension).",
            file=sys.stderr,
        )
        return 2
    if collection:
        # The engine's exporter owns the fidelity: entries build from the
        # stored annot_data (the ISO timestamp the schema requires, never
        # the epoch column), tombstones never enter, and only live
        # bookmark/highlight rows do. The host adds the one policy the
        # exporter does not enforce: the schema's user vocabulary is
        # local/web (or absent), so other device user types skip exactly
        # the way the import validator would refuse them.
        #
        # The --search book scope intersects the explicit --id (#272):
        # an expression that excludes the named book selects nothing, so
        # the envelope carries an empty annotation list instead of the
        # excluded book's rows.
        collection_ids = [book_id] if scope_ids is None or book_id in scope_ids else []
        payload = db.export_annotations_collection(
            book_ids=collection_ids,
            user_type=effective_user_type,
            user=user_name,
            annotation_type=kind,
        )
        payload["annotations"] = [
            entry
            for entry in payload["annotations"]
            if entry.get("user_type") is None
            or entry.get("user_type") in ("local", "web")
        ]
        out_path = emit_json(
            payload,
            output,
            db.db_path,
            quiet=True,
            indent=2,
            ensure_ascii=True,
            default=str,
        )
        if not quiet:
            count = len(payload["annotations"])
            if out_path:
                print(f"Collection exported ({count} annotations) to: {out_path}")
            else:
                print(f"{count} annotations in the collection.", file=sys.stderr)
        return 0

    filtered = any(
        x is not None for x in (effective_user_type, user_name, kind, style_dict)
    )
    if filtered:
        annotations = db.get_annotations_filtered(
            book_id=book_id,
            user_type=effective_user_type,
            user=user_name,
            kind=kind,
            style=style_dict,
            book_ids=scope_ids,
        )
        if sort_by_cfi:
            # Align filtered rows with CFI reading order from get_annotations().
            cfi_rows = db.get_annotations(book_id, sort_by_cfi=True, book_ids=scope_ids)
            order = {
                (r.get("book"), r.get("annot_id")): idx
                for idx, r in enumerate(cfi_rows)
            }
            annotations.sort(
                key=lambda r: order.get((r.get("book"), r.get("annot_id")), len(order))
            )
    else:
        annotations = db.get_annotations(
            book_id, sort_by_cfi=sort_by_cfi, book_ids=scope_ids
        )

    if not annotations:
        scope = f"book {book_id}" if book_id is not None else "the library"
        if out_fmt == "json":
            emit_json([], output, db.db_path, quiet=quiet)
        elif output:
            with open_output(output, db.db_path):
                pass
        if not quiet:
            print(f"No annotations found for {scope}.", file=sys.stderr)
        return 0

    by_book: dict[int, dict] = {}
    titles = _titles_for_books(db, {row["book"] for row in annotations})
    for row in annotations:
        entry = by_book.setdefault(
            row["book"],
            {
                "book_id": row["book"],
                "title": (titles.get(row["book"], {}) or {}).get("title", ""),
                "annotations": [],
            },
        )
        entry["annotations"].append(row)

    payload = list(by_book.values())

    if out_fmt in ("md", "text"):
        as_markdown = out_fmt == "md"
        if kind is None and style_dict is None:
            chunks = []
            for entry in payload:
                rendered = db.export_annotations_markdown(
                    entry["book_id"],
                    as_markdown=as_markdown,
                    # The effective type, not the raw option (#272): a
                    # --user TYPE:NAME filter must reach the re-read, or
                    # the renderer re-includes rows the JSON excluded.
                    user_type=effective_user_type,
                    user=user_name,
                )
                if rendered.strip():
                    if len(payload) > 1:
                        heading = (
                            f"# {entry['title']}\n\n"
                            if as_markdown
                            else f"=== {entry['title']} ===\n\n"
                        )
                        chunks.append(heading + rendered.strip())
                    else:
                        chunks.append(rendered.strip())
            text = "\n\n".join(chunks) + "\n" if chunks else ""
        else:
            text = _render_filtered_annotations(payload, as_markdown=as_markdown)
        with open_output(output, db.db_path) as (stream, out_path):
            stream.write(text)
    else:
        out_path = emit_json(
            payload,
            output,
            db.db_path,
            quiet=True,
            indent=2,
            ensure_ascii=True,
            default=str,
        )

    total = sum(len(e["annotations"]) for e in payload)
    if not quiet:
        if out_path:
            print(
                f"Exported {total} annotations across {len(payload)} books to: {out_path}"
            )
        else:
            print(
                f"{total} annotations across {len(payload)} books.",
                file=sys.stderr,
            )
    return 0
