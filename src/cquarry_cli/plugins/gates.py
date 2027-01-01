"""The capability gates: what a loaded plugin may touch.

``read`` passes the host read API: the opened read-only CalibreDB, the
library root, and a book-id to format-paths resolver. ``plan`` passes the
PlanGate: the plan_* factories build (label, action) pairs and are legal
in dry runs, but the planning gate carries NO execution. ``write`` passes
ONLY the WriteGate: the sanctioned cquarry.write seams behind the standing
rails (dry-run default, the mandatory out-of-tree backup, the closed-Calibre
guard, FORBIDDEN_COLUMNS refused by label), via the same ``writeops``
actions the CLI's own verbs ride -- the seams are the only write path,
enforced host-side, so an honest or dishonest plugin cannot skip them.
``network`` is declared-and-logged: every fetch a plugin makes through the
gate lands in the run log, and only http/https URLs pass.

This is a procedural trust boundary, not a security sandbox: Python plugins
load in-process. The gates make accidents hard and records complete.
"""

from __future__ import annotations

import hashlib
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from cquarry_cli import guards, httpfetch, writeops
from cquarry_cli.plugins.manifest import require_engine


@dataclass
class PluginContext:
    """What register() and every plugin verb receive."""

    plugin_name: str
    capabilities: tuple[str, ...]
    db_path: str | None = None
    dry_run: bool = True
    backup_dir: str | None = None
    log_lines: list[str] = field(default_factory=list)
    _db: object = None

    @property
    def can_read(self) -> bool:
        return "read" in self.capabilities

    @property
    def can_write(self) -> bool:
        return not self.dry_run and "write" in self.capabilities

    def log(self, message: str) -> None:
        self.log_lines.append(message)

    def close(self) -> None:
        """Release the read handle (idempotent). The run verbs call this
        in a finally (or via ``with PluginContext(...)``), so a run or a
        probe never leaks the CalibreDB."""
        if self._db is not None:
            self._db.close()
            self._db = None

    def __enter__(self) -> "PluginContext":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    # -- the read gate -------------------------------------------------

    @property
    def db(self):
        """The opened read-only CalibreDB; raises without the read capability."""
        if not self.can_read:
            raise PermissionError(
                f"{self.plugin_name}: the 'read' capability is not granted"
            )
        if self._db is None:
            from cquarry.db import CalibreDB

            if self.db_path is None:
                raise RuntimeError("no library bound to this context")
            self._db = CalibreDB(self.db_path)
        return self._db

    @property
    def library_dir(self) -> Path:
        """The library root: the DB's parent directory (spec §6's read
        surface: the database, the library root, the format-path index)."""
        if self.db_path is None:
            raise RuntimeError("no library bound to this context")
        return Path(self.db_path).resolve().parent

    def format_paths(self, book_id: int) -> dict[str, Path]:
        """Book id -> {fmt: path}; the layout paths from the engine's index.

        Paths follow Calibre's storage layout from the original DB location
        (the engine's own ``get_formats`` semantics; unverified against disk).
        """
        return {
            fmt: Path(detail["path"])
            for fmt, detail in self.db.get_formats(book_id).items()
            if detail.get("path")
        }

    # -- the config seam -------------------------------------------------

    def config_path(self) -> Path:
        """This plugin's persistent config file (per-plugin dir, created now)."""
        from cquarry_cli.plugins.store import plugin_config_dir

        directory = plugin_config_dir(self.plugin_name)
        directory.mkdir(parents=True, exist_ok=True)
        return directory / "config.json"

    def load_config(self) -> dict:
        from cquarry_cli.plugins.store import load_json

        data = load_json(self.config_path(), {})
        return data if isinstance(data, dict) else {}

    def save_config(self, data: dict) -> None:
        from cquarry_cli.plugins.store import save_json

        save_json(self.config_path(), data)

    def cache_dir(self) -> Path:
        """Per-plugin persistent cache directory (created on demand)."""
        from cquarry_cli.plugins.store import plugin_cache_dir

        directory = plugin_cache_dir(self.plugin_name)
        directory.mkdir(parents=True, exist_ok=True)
        return directory

    def library_key(self) -> str:
        """Stable identity key for the bound library (UUID first, path hash fallback)."""
        if self.db_path is None:
            raise RuntimeError("no library bound to this context")
        if self.can_read:
            uuid = self.db.get_library_uuid()
            if uuid:
                return str(uuid)
        digest = hashlib.sha256(str(self.library_dir).encode("utf-8")).hexdigest()[:16]
        return f"path-{digest}"

    def open_output(self, path: str | Path | None):
        """Open an output stream through the host's database-protecting guard."""
        from cquarry_cli.output import open_output

        target = str(path) if path is not None else None
        return open_output(target, self.db_path)

    # -- host-owned terminal UX hooks (api_version >= 4) ----------------

    def progress(self, total: int, desc: str = "", *, quiet: bool = False):
        """Session-aware progress bar backed by the host's vir-tui integration."""
        from cquarry_cli.style import progress_bar

        return progress_bar(total, desc, quiet=quiet)

    def page(self, title: str, content: str) -> None:
        """Display multi-line output via vir-tui's pager when interactive, else stdout."""
        import vir_tui

        if vir_tui.tui_active() or (sys.stdout.isatty() and sys.stdin.isatty()):
            vir_tui.tui_page(title, content)
        else:
            print(content)

    # -- the plan seam ---------------------------------------------------

    @property
    def plan(self) -> "PlanGate":
        """The gate's PLANNING face: building (label, action) pairs is
        read-only label construction, allowed in dry runs too -- the probe
        and dry-run reports need the full plan. The returned gate carries
        NO execution: apply exists only on .write, which demands the write
        capability and a non-dry context (issue #81: planning and executing
        are different gates)."""
        return _PLAN_GATE

    # -- the write gate -------------------------------------------------

    @property
    def write(self) -> "WriteGate":
        if not self.can_write:
            if "write" not in self.capabilities:
                raise PermissionError(
                    f"{self.plugin_name}: the 'write' capability is not granted"
                )
            raise PermissionError(
                f"{self.plugin_name}: writes are dry-run; the verb must run with --apply"
            )
        return _WRITE_GATE

    # -- the network seam -----------------------------------------------

    @property
    def network(self) -> "_NetworkLog":
        """The declared-network fetch seam (spec §6: network is declared
        and logged); the capability check fires at fetch time."""
        return _NetworkLog(self)


#: The default size limit of one ``context.network.fetch`` response.
MAX_FETCH_BYTES = 10 * 1024 * 1024


class _NetworkLog:
    """The declared-network log: every fetch a plugin makes lands here."""

    def __init__(self, context: PluginContext) -> None:
        self._context = context

    def fetch(
        self, url: str, *, method: str = "GET", max_bytes: int = MAX_FETCH_BYTES
    ) -> str:
        """Fetch a text response, refusing one over ``max_bytes``."""
        if max_bytes <= 0:
            raise ValueError("max_bytes must be positive")
        return self._fetch(url, method=method, timeout=60, max_bytes=max_bytes).decode(
            "utf-8", errors="replace"
        )

    def fetch_bytes(self, url: str, *, timeout: float, max_bytes: int) -> bytes:
        """Fetch a bounded raw response for formats with their own encoding."""
        if timeout <= 0 or max_bytes <= 0:
            raise ValueError("timeout and max_bytes must be positive")
        return self._fetch(url, method="GET", timeout=timeout, max_bytes=max_bytes)

    def _fetch(self, url: str, *, method: str, timeout: float, max_bytes: int) -> bytes:
        scheme = urlsplit(url).scheme.lower()
        if scheme not in ("http", "https"):
            raise PermissionError(
                f"{self._context.plugin_name}: only http/https fetches are "
                f"allowed through the network gate (got {scheme or 'no'} scheme)"
            )
        if "network" not in self._context.capabilities:
            raise PermissionError(
                f"{self._context.plugin_name}: the 'network' capability is not declared"
            )
        stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
        line = f"[network] {stamp} {method} {url}"
        self._context.log(line)
        import urllib.request

        request = url if method == "GET" else urllib.request.Request(url, method=method)
        # The plugin chose this first URL, internal or not (#535): only a
        # chain that starts at an internal literal may stay internal
        # through redirects. Judged from the URL's own spelling: the
        # gate adds no DNS lookup a plugin fetch did not already need.
        internal_origin = httpfetch.internal_literal(urlsplit(url).hostname)
        with httpfetch.open_http(
            request, timeout=timeout, internal_origin=internal_origin
        ) as resp:
            data = resp.read(max_bytes + 1)
            if len(data) > max_bytes:
                raise ValueError(f"response exceeded {max_bytes} bytes")
            return data


class PlanGate:
    """The planning face: every plan_* factory returns the (label, action)
    pair run_write_batch consumes, and NOTHING here executes. The class
    exists so ``context.plan`` can hand out the full factory set without
    exposing an execution path (issue #81): planning is label
    construction; apply lives only on the WriteGate.

    Each factory maps to the CLI's own action factory, so a plugin plan is
    byte-for-byte the same seam a human verb writes through. The one
    exception is plan_notes (issue #113 seam 3): the notes sidecar's
    lifecycle cannot ride the metadata.db batch, so that factory returns
    the writeops.NotesWriteOp for WriteGate.apply_notes instead."""

    def plan_identifier(
        self, book_id: int, id_type: str, value: str, *, quiet: bool = False
    ) -> tuple[str, object]:
        """The (label, action) pair run_write_batch consumes; the gate
        owns the label because the batch results print it."""
        action = writeops.action_set_identifier(book_id, id_type, value, quiet=quiet)
        return f"set identifier {id_type}={value} on book {book_id}", action

    def plan_add_format(
        self, book_id: int, fmt: str, name: str, size: int, *, quiet: bool = False
    ) -> tuple[str, object]:
        """Register a format row (the FILE is the plugin's responsibility:
        copy it into the keeper's directory before the batch runs)."""
        action = writeops.action_add_format(book_id, fmt, name, size, quiet=quiet)
        return f"add format {fmt} ({name}) on book {book_id}", action

    def plan_replace_format(
        self,
        book_id: int,
        fmt: str,
        source: str | Path,
        *,
        expected_digest: str | None = None,
        preserve_original: bool = False,
        quiet: bool = False,
    ) -> tuple[str, object]:
        action = writeops.action_replace_format(
            book_id,
            fmt,
            source,
            expected_digest=expected_digest,
            preserve_original=preserve_original,
            quiet=quiet,
        )
        return f"replace {fmt.upper()} on book {book_id}", action

    def plan_set_pages(
        self,
        book_id: int,
        pages: int,
        *,
        algorithm: int = 0,
        format: str = "",
        format_size: int = 0,
        quiet: bool = False,
    ) -> tuple[str, object]:
        action = writeops.action_set_pages(
            book_id,
            pages,
            algorithm=algorithm,
            format=format,
            format_size=format_size,
            quiet=quiet,
        )
        return f"set page count of book {book_id} to {pages}", action

    def plan_add_format_file(
        self,
        book_id: int,
        fmt: str,
        source: str | Path,
        *,
        replace: bool = True,
        quiet: bool = False,
    ) -> tuple[str, object]:
        """Install (or with ``replace=True`` replace) a real format file
        from the plugin's own read-gated source path; the engine copies
        atomically and queues the pages/FTS follow-ups. The plugin supplies
        the source inside the library root or its own workspace."""
        action = writeops.action_add_format_file(
            book_id, fmt, source, replace=replace, quiet=quiet
        )
        return f"install {fmt.upper()} file on book {book_id}", action

    def plan_remove_format(
        self,
        book_id: int,
        fmt: str,
        *,
        delete_files: str | None = None,
        quiet: bool = False,
    ) -> tuple[str, object]:
        """Remove a format row (optionally moving the file to ``.caltrash``
        with ``delete_files="trash"``). Permanent deletion is refused at
        the plugin gate, exactly like ``plan_remove_book``: removed files
        stay recoverable."""
        if delete_files not in (None, "trash"):
            raise ValueError(
                "plan_remove_format delete_files must be None or 'trash', "
                f"got {delete_files!r}"
            )
        action = writeops.action_remove_format(
            book_id, fmt, delete_files=delete_files, quiet=quiet
        )
        tail = " (file -> trash)" if delete_files == "trash" else ""
        return f"remove format {fmt} from book {book_id}{tail}", action

    def plan_rename_entity(
        self,
        kind: str,
        old: str,
        new: str,
        *,
        restrict_to_book_ids: list[int] | None = None,
        split_multi: bool = False,
        quiet: bool = False,
    ) -> tuple[str, object]:
        """Plan a whole-library or selected-book entity rename.

        ``new`` is stored as one literal name unless ``split_multi`` is set
        (#579). ``--rename-entity`` splits by default; plugins written before
        cquarry 3.19.0 rely on the literal name."""
        label = f"rename {kind} {old!r} -> {new!r}"
        if restrict_to_book_ids is not None:
            require_engine("scoped entity rename", ">=2.0.0")
            label += " on selected books"
        action = writeops.action_rename_entity(
            kind,
            old,
            new,
            restrict_to_book_ids=restrict_to_book_ids,
            split_multi=split_multi,
            quiet=quiet,
        )
        return label, action

    def plan_remove_entity(
        self,
        kind: str,
        name: str,
        *,
        restrict_to_book_ids: list[int] | None = None,
        quiet: bool = False,
    ) -> tuple[str, object]:
        """Remove an entity (optionally within a book scope, issue #186
        slice E; a #label custom column is a valid kind)."""
        action = writeops.action_remove_entity(
            kind, name, restrict_to_book_ids=restrict_to_book_ids, quiet=quiet
        )
        label = f"remove {kind} {name!r} everywhere"
        if restrict_to_book_ids is not None:
            label += " on selected books"
        return label, action

    def plan_set_authors(
        self, book_id: int, names: list[str], *, quiet: bool = False
    ) -> tuple[str, object]:
        action = writeops.action_set_authors(book_id, names, quiet=quiet)
        return f"set authors on book {book_id} to {names}", action

    def plan_add_tags(
        self, book_id: int, tags: list[str], *, quiet: bool = False
    ) -> tuple[str, object]:
        action = writeops.action_add_tag(book_id, tags, quiet=quiet)
        return f"add tags {tags} to book {book_id}", action

    def plan_set_languages(
        self, book_id: int, codes: list[str], *, quiet: bool = False
    ) -> tuple[str, object]:
        action = writeops.action_set_languages(book_id, codes, quiet=quiet)
        return f"set languages on book {book_id} to {codes}", action

    def plan_set_rating(
        self, book_id: int, stars: int, *, quiet: bool = False
    ) -> tuple[str, object]:
        action = writeops.action_set_rating(book_id, stars, quiet=quiet)
        return f"set rating on book {book_id} to {stars}", action

    def plan_set_pubdate(
        self, book_id: int, value: str, *, quiet: bool = False
    ) -> tuple[str, object]:
        action = writeops.action_set_pubdate(book_id, value, quiet=quiet)
        return f"set pubdate on book {book_id} to {value!r}", action

    def plan_set_publisher(
        self, book_id: int, name: str, *, quiet: bool = False
    ) -> tuple[str, object]:
        action = writeops.action_set_publisher(book_id, name, quiet=quiet)
        return f"set publisher on book {book_id} to {name!r}", action

    def plan_set_comments(
        self, book_id: int, value: str, *, quiet: bool = False
    ) -> tuple[str, object]:
        action = writeops.action_set_comments(book_id, value, quiet=quiet)
        return f"set comments on book {book_id}", action

    def plan_set_author_sort(
        self, book_id: int, value: str, *, quiet: bool = False
    ) -> tuple[str, object]:
        """(issue #102 part 4: quality_check's fix verb needs the sort
        setters; the actions already existed for the CLI verbs.)"""
        action = writeops.action_set_author_sort(book_id, value, quiet=quiet)
        return f"set author_sort on book {book_id}", action

    def plan_set_title_sort(
        self, book_id: int, value: str, *, quiet: bool = False
    ) -> tuple[str, object]:
        action = writeops.action_set_title_sort(book_id, value, quiet=quiet)
        return f"set title_sort on book {book_id}", action

    def plan_refresh_format_size(
        self, book_id: int, fmt: str, name: str, size: int, *, quiet: bool = False
    ) -> tuple[str, object]:
        """Re-register a format row from the file's on-disk truth
        (upstream's stored-size repair): the plugin stats the real file
        through its read gate and passes name and size; set_format keeps
        data truthful and queues the FTS/pages follow-ups even on an
        identical row (cquarry >= 1.29.8). The FILE is the plugin's
        responsibility, exactly like plan_add_format."""
        action = writeops.action_refresh_format_size(
            book_id, fmt, name, size, quiet=quiet
        )
        return (
            f"refresh stored size of {fmt} on book {book_id} ({name}, {size} bytes)",
            action,
        )

    def plan_set_title(
        self, book_id: int, title: str, *, quiet: bool = False
    ) -> tuple[str, object]:
        action = writeops.action_set_title(book_id, title, quiet=quiet)
        return f"set title on book {book_id} to {title!r}", action

    def plan_update_path(
        self, book_id: int, *, quiet: bool = False
    ) -> tuple[str, object]:
        action = writeops.action_update_path(book_id, quiet=quiet)
        return f"repair library path for book {book_id}", action

    def plan_clear_pubdate(
        self, book_id: int, *, quiet: bool = False
    ) -> tuple[str, object]:
        action = writeops.action_set_pubdate(book_id, None, quiet=quiet)
        return f"clear pubdate on book {book_id}", action

    def plan_clear_comments(
        self, book_id: int, *, quiet: bool = False
    ) -> tuple[str, object]:
        action = writeops.action_clear_comments(book_id, quiet=quiet)
        return f"clear comments on book {book_id}", action

    def plan_remove_tags(
        self, book_id: int, tags: list[str], *, quiet: bool = False
    ) -> tuple[str, object]:
        action = writeops.action_remove_tag(book_id, tags, quiet=quiet)
        return f"remove tags {tags} from book {book_id}", action

    def plan_clear_tags(
        self, book_id: int, *, quiet: bool = False
    ) -> tuple[str, object]:
        action = writeops.action_clear_tags(book_id, quiet=quiet)
        return f"clear tags on book {book_id}", action

    def plan_clear_rating(
        self, book_id: int, *, quiet: bool = False
    ) -> tuple[str, object]:
        action = writeops.action_clear_rating(book_id, quiet=quiet)
        return f"clear rating on book {book_id}", action

    def plan_set_series(
        self,
        book_id: int,
        name: str,
        index: float | None = None,
        *,
        quiet: bool = False,
    ) -> tuple[str, object]:
        action = writeops.action_set_series(book_id, name, index, quiet=quiet)
        idx = f" #{index:g}" if index is not None else ""
        return f"set series on book {book_id} to {name!r}{idx}", action

    def plan_set_series_index(
        self, book_id: int, index: float, *, quiet: bool = False
    ) -> tuple[str, object]:
        """The bare index setter (issue #186 slice C): the book must
        already belong to a series; the engine raises otherwise."""
        action = writeops.action_set_series_index(book_id, index, quiet=quiet)
        return f"set series index of book {book_id} to {index:g}", action

    def plan_set_tags(
        self, book_id: int, tags: list[str], *, quiet: bool = False
    ) -> tuple[str, object]:
        """Full-replace (issue #186 slice C): the tag list as given; an
        empty list clears."""
        action = writeops.action_set_tags(book_id, tags, quiet=quiet)
        return f"set tags on book {book_id} to {tags}", action

    def plan_set_timestamp(
        self, book_id: int, value: str, *, quiet: bool = False
    ) -> tuple[str, object]:
        action = writeops.action_set_timestamp(book_id, value, quiet=quiet)
        return f"set timestamp on book {book_id} to {value!r}", action

    def plan_set_cover_image(
        self, book_id: int, source: str | Path, *, quiet: bool = False
    ) -> tuple[str, object]:
        """The real-image writer (issue #186 slice C): the file's bytes
        become ``cover.jpg`` (the engine's naming law) and ``has_cover``
        follows. The plugin supplies a source path inside the library
        root or its own workspace through its read gate."""
        action = writeops.action_set_cover_image(book_id, source, quiet=quiet)
        return f"set cover image of book {book_id} from {source}", action

    def plan_remove_cover(
        self, book_id: int, *, quiet: bool = False
    ) -> tuple[str, object]:
        action = writeops.action_remove_cover(book_id, quiet=quiet)
        return f"remove cover of book {book_id}", action

    def plan_set_custom_series(
        self, book_id: int, label: str, name: str, index: float, *, quiet: bool = False
    ) -> tuple[str, object]:
        action = writeops.action_set_custom_series(
            book_id, label, name, index, quiet=quiet
        )
        return (
            f"set #{label.lstrip('#')} on book {book_id} to {name!r} #{index:g}",
            action,
        )

    def plan_create_series_book(
        self,
        title: str,
        authors: list[str],
        series: str,
        index: float,
        *,
        label: str | None = None,
        pubdate: str | None = None,
        quiet: bool = False,
    ) -> tuple[str, object]:
        action = writeops.action_create_series_book(
            title,
            authors,
            series,
            index,
            label=label,
            pubdate=pubdate,
            quiet=quiet,
        )
        return f"create {title!r} in {series!r} #{index:g}", action

    def plan_create_book(
        self,
        title: str,
        authors: list[str],
        *,
        pubdate: str | None = None,
        tags: list[str] | None = None,
        identifiers: dict[str, str] | None = None,
        columns: dict[str, object] | None = None,
        quiet: bool = False,
    ) -> tuple[str, object]:
        """One empty book with no formats (#510). Its id doesn't exist until
        the write runs, so the metadata it starts with goes in here."""
        action = writeops.action_create_book(
            title,
            authors,
            pubdate=pubdate,
            tags=tags,
            identifiers=identifiers,
            columns=columns,
            quiet=quiet,
        )
        return f"create {title!r}", action

    def plan_clear_series(
        self, book_id: int, *, quiet: bool = False
    ) -> tuple[str, object]:
        action = writeops.action_clear_series(book_id, quiet=quiet)
        return f"clear series on book {book_id}", action

    def plan_clear_publisher(
        self, book_id: int, *, quiet: bool = False
    ) -> tuple[str, object]:
        action = writeops.action_clear_publisher(book_id, quiet=quiet)
        return f"clear publisher on book {book_id}", action

    def plan_clear_languages(
        self, book_id: int, *, quiet: bool = False
    ) -> tuple[str, object]:
        action = writeops.action_clear_languages(book_id, quiet=quiet)
        return f"clear languages on book {book_id}", action

    def plan_clear_identifier(
        self, book_id: int, id_type: str, *, quiet: bool = False
    ) -> tuple[str, object]:
        action = writeops.action_clear_identifier(book_id, id_type, quiet=quiet)
        return f"clear identifier {id_type} on book {book_id}", action

    def plan_set_column(
        self, book_id: int, label: str, value: object, *, quiet: bool = False
    ) -> tuple[str, object]:
        action = writeops.action_set_column(book_id, label, value, quiet=quiet)
        return f"set #{str(label).lstrip('#')} on book {book_id}", action

    def plan_clear_column(
        self, book_id: int, label: str, *, quiet: bool = False
    ) -> tuple[str, object]:
        action = writeops.action_clear_column(book_id, label, quiet=quiet)
        return f"clear #{str(label).lstrip('#')} on book {book_id}", action

    def plan_add_column_value(
        self, book_id: int, label: str, value: object, *, quiet: bool = False
    ) -> tuple[str, object]:
        action = writeops.action_add_column_value(book_id, label, value, quiet=quiet)
        return f"add value to #{str(label).lstrip('#')} on book {book_id}", action

    def plan_set_cover(
        self, book_id: int, has_cover: bool, *, quiet: bool = False
    ) -> tuple[str, object]:
        action = writeops.action_set_cover(book_id, has_cover, quiet=quiet)
        return f"set cover flag on book {book_id} to {bool(has_cover)}", action

    def plan_remove_book(
        self, book_id: int, *, delete_files: str | None = None, quiet: bool = False
    ) -> tuple[str, object]:
        """Remove a book row (optionally moving files to ``.caltrash`` with
        ``delete_files="trash"``). Permanent deletion is refused at the
        plugin gate so removed book directories stay recoverable."""
        if delete_files not in (None, "trash"):
            raise ValueError(
                f"plan_remove_book delete_files must be None or 'trash', got {delete_files!r}"
            )
        action = writeops.action_remove_book(
            book_id, delete_files=delete_files, quiet=quiet
        )
        tail = " (files -> trash)" if delete_files == "trash" else ""
        return f"remove book {book_id}{tail}", action

    def plan_merge_books(
        self,
        book_id: int,
        source_ids: list[int],
        *,
        uncarried: str = "refuse",
        quiet: bool = False,
    ) -> tuple[str, object]:
        """Move the formats, extra files, highlights and bookmarks of other
        books into ``book_id``, then those books to ``.caltrash`` (#580).

        No metadata is merged; plan it with the other factories and put those
        actions after this one. The pass fails, and nothing is written, when
        something can't be carried, such as highlights made in a different
        file. ``uncarried="drop"`` accepts that loss."""
        source_ids = list(source_ids)
        action = writeops.action_merge_books(
            book_id, source_ids, uncarried=uncarried, quiet=quiet
        )
        merged = ", ".join(f"#{source}" for source in source_ids)
        return f"merge {merged} into book {book_id} (files -> trash)", action

    def preview_merge_books(
        self,
        db_path: str,
        book_id: int,
        source_ids: list[int],
        *,
        uncarried: str = "refuse",
    ) -> dict:
        """What :meth:`plan_merge_books` would do, for a dry run: cquarry's
        ``merge_books()`` report. ``problems`` lists what would refuse it and
        ``warnings`` what ``uncarried="drop"`` would lose. It reads a private
        copy of the database, so Calibre may stay open."""
        return writeops.preview_merge_books(
            db_path, book_id, list(source_ids), uncarried=uncarried
        )

    def plan_notes(
        self,
        *,
        normalize_colnames: bool = False,
        nfc_normalize_docs: bool = False,
        set_notes=None,
        repoints=None,
        gc_resources: bool = False,
    ) -> writeops.NotesWriteOp:
        """The notes-sidecar plan face (issue #113 seam 3): colname
        normalization, NFC doc rewrites, ``set_notes`` directives
        (``{"colname", "item", "doc"}``; an empty doc deletes),
        ``repoints`` directives (``{"colname", "from_item", "to_item"}``),
        and the resource GC. Returns the writeops.NotesWriteOp, NOT a
        (label, action) pair: the notes lifecycle dispatches through
        Calibre's own interpreter outside WritableCalibreDB, so the op is
        legal ONLY in WriteGate.apply_notes / dry_run_notes -- apply()
        refuses it. The door (FORBIDDEN_COLUMNS by label on explicit
        directives, the empty-op refusal) lives in
        writeops.notes_write_op; the engine's plan mechanics need the
        cquarry >= 2.15.0 writenotes tier at run time."""
        return writeops.notes_write_op(
            normalize_colnames=normalize_colnames,
            nfc_normalize_docs=nfc_normalize_docs,
            set_notes=set_notes,
            repoints=repoints,
            gc_resources=gc_resources,
        )


class WriteGate(PlanGate):
    """The plan face plus the one execution path: apply() runs the
    metadata.db pass behind the standing rails -- the closed-Calibre
    guard, the mandatory out-of-tree backup, one batch per pass via
    run_write_batch (issue #81: the rails were documented in this file
    and never enforced). The notes sibling is apply_notes (issue #113
    seam 3): the same rails over the engine's .calnotes snapshot and
    calibre-debug dispatch, with dry_run_notes as the preview."""

    def apply(
        self, db_path: str, actions: list, *, backup_dir, quiet: bool = False
    ) -> int:
        from cquarry_cli.backups import make_backup, validate_backup_dir

        # A generator would be used up by the check below (#434).
        actions = list(actions)
        if any(
            isinstance(item, writeops.NotesWriteOp)
            or (
                isinstance(item, tuple)
                and len(item) == 2
                and isinstance(item[1], writeops.NotesWriteOp)
            )
            for item in actions
        ):
            # Loud over cryptic: calling the op as an action would raise
            # a bare TypeError deep in run_write_batch. #317: a bare
            # PlanGate.plan_notes(...) op (not a (label, op) pair) used
            # to die unpacking in this very check.
            raise ValueError(
                "a NotesWriteOp cannot ride the metadata.db batch (the "
                "notes lifecycle snapshots and dispatches outside "
                "WritableCalibreDB): use WriteGate.apply_notes"
            )
        if backup_dir is None:
            # Argument validation before the probe, the setwrite order.
            raise PermissionError(
                "an apply pass requires a backup directory: the mandatory "
                "out-of-tree backup rail (pass --backup-dir; the context "
                "carries it)"
            )
        validate_backup_dir(db_path, str(backup_dir))
        status = guards.calibre_running()
        if isinstance(status, guards.CalibreProbeFailure):
            raise PermissionError(
                f"could not check whether Calibre is closed ({status.detail})"
            )
        if status:
            raise PermissionError("Calibre is running; close it before an apply pass")
        make_backup(db_path, str(backup_dir))
        return writeops.run_write_batch(
            db_path, actions, quiet=quiet, check_calibre=False
        )

    def dry_run_notes(self, db_path: str, op) -> list[dict]:
        """The notes dry run (issue #113 seam 3): the engine's per-op
        preview rows for a plan_notes op; nothing written or dispatched,
        no rails (a read, like every read mode)."""
        return writeops.preview_notes_write(db_path, op)

    def apply_notes(self, db_path: str, op, *, backup_dir, quiet: bool = False) -> int:
        """The notes sibling of apply() (issue #113 seam 3): the same
        rails -- backup-dir argument validation before anything, the
        closed-Calibre guard, the out-of-tree snapshot as the backup --
        over the notes lifecycle instead of run_write_batch. The engine's
        timestamped .calnotes snapshot lands in ``backup_dir``; a
        verification mismatch exits 1 with that snapshot's restore path,
        never a pretend-clean failure."""
        if backup_dir is None:
            # Argument validation before the probe, the setwrite order.
            raise PermissionError(
                "a notes apply pass requires a backup directory: the mandatory "
                "out-of-tree snapshot rail (pass --backup-dir; the context "
                "carries it)"
            )
        if not str(backup_dir).strip():
            raise ValueError(
                "--backup-dir is blank; an out-of-tree directory is required."
            )
        return writeops.run_notes_write(db_path, op, backup_dir=backup_dir, quiet=quiet)


_PLAN_GATE = PlanGate()
_WRITE_GATE = WriteGate()
