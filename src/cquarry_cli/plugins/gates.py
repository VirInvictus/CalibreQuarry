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

from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from cquarry_cli import writeops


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
        in a finally, so a run or a probe never leaks the CalibreDB."""
        if self._db is not None:
            self._db.close()
            self._db = None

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

        return load_json(self.config_path(), {})

    def save_config(self, data: dict) -> None:
        from cquarry_cli.plugins.store import save_json

        save_json(self.config_path(), data)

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


class _NetworkLog:
    """The declared-network log: every fetch a plugin makes lands here."""

    def __init__(self, context: PluginContext) -> None:
        self._context = context

    def fetch(self, url: str, *, method: str = "GET") -> str:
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

        with urllib.request.urlopen(url, timeout=60) as resp:  # noqa: S310 (declared plugin fetch)
            return resp.read().decode("utf-8", errors="replace")


class PlanGate:
    """The planning face: every plan_* factory returns the (label, action)
    pair run_write_batch consumes, and NOTHING here executes. The class
    exists so ``context.plan`` can hand out the full factory set without
    exposing an execution path (issue #81): planning is label
    construction; apply lives only on the WriteGate.

    Each factory maps to the CLI's own action factory, so a plugin plan is
    byte-for-byte the same seam a human verb writes through."""

    def plan_identifier(
        self, book_id: int, id_type: str, value: str
    ) -> tuple[str, object]:
        """The (label, action) pair run_write_batch consumes; the gate
        owns the label because the batch results print it."""
        action = writeops.action_set_identifier(book_id, id_type, value)
        return f"set identifier {id_type}={value} on book {book_id}", action

    def plan_add_format(
        self, book_id: int, fmt: str, name: str, size: int
    ) -> tuple[str, object]:
        """Register a format row (the FILE is the plugin's responsibility:
        copy it into the keeper's directory before the batch runs)."""
        action = writeops.action_add_format(book_id, fmt, name, size)
        return f"add format {fmt} ({name}) on book {book_id}", action

    def plan_remove_format(self, book_id: int, fmt: str) -> tuple[str, object]:
        action = writeops.action_remove_format(book_id, fmt)
        return f"remove format {fmt} from book {book_id}", action

    def plan_rename_entity(self, kind: str, old: str, new: str) -> tuple[str, object]:
        action = writeops.action_rename_entity(kind, old, new)
        return f"rename {kind} {old!r} -> {new!r}", action

    def plan_set_authors(self, book_id: int, names: list[str]) -> tuple[str, object]:
        action = writeops.action_set_authors(book_id, names)
        return f"set authors on book {book_id} to {names}", action

    def plan_add_tags(self, book_id: int, tags: list[str]) -> tuple[str, object]:
        action = writeops.action_add_tag(book_id, tags)
        return f"add tags {tags} to book {book_id}", action

    def plan_set_languages(self, book_id: int, codes: list[str]) -> tuple[str, object]:
        action = writeops.action_set_languages(book_id, codes)
        return f"set languages on book {book_id} to {codes}", action

    def plan_set_rating(self, book_id: int, stars: int) -> tuple[str, object]:
        action = writeops.action_set_rating(book_id, stars)
        return f"set rating on book {book_id} to {stars}", action

    def plan_set_pubdate(self, book_id: int, value: str) -> tuple[str, object]:
        action = writeops.action_set_pubdate(book_id, value)
        return f"set pubdate on book {book_id} to {value!r}", action

    def plan_set_publisher(self, book_id: int, name: str) -> tuple[str, object]:
        action = writeops.action_set_publisher(book_id, name)
        return f"set publisher on book {book_id} to {name!r}", action

    def plan_set_comments(self, book_id: int, value: str) -> tuple[str, object]:
        action = writeops.action_set_comments(book_id, value)
        return f"set comments on book {book_id}", action

    def plan_set_author_sort(self, book_id: int, value: str) -> tuple[str, object]:
        """(issue #102 part 4: quality_check's fix verb needs the sort
        setters; the actions already existed for the CLI verbs.)"""
        action = writeops.action_set_author_sort(book_id, value)
        return f"set author_sort on book {book_id}", action

    def plan_set_title_sort(self, book_id: int, value: str) -> tuple[str, object]:
        action = writeops.action_set_title_sort(book_id, value)
        return f"set title_sort on book {book_id}", action

    def plan_refresh_format_size(
        self, book_id: int, fmt: str, name: str, size: int
    ) -> tuple[str, object]:
        """Re-register a format row from the file's on-disk truth
        (upstream's stored-size repair): the plugin stats the real file
        through its read gate and passes name and size; set_format keeps
        data truthful and queues the FTS/pages follow-ups even on an
        identical row (cquarry >= 1.29.8). The FILE is the plugin's
        responsibility, exactly like plan_add_format."""
        action = writeops.action_refresh_format_size(book_id, fmt, name, size)
        return (
            f"refresh stored size of {fmt} on book {book_id} ({name}, {size} bytes)",
            action,
        )

    def plan_remove_book(self, book_id: int) -> tuple[str, object]:
        """Remove a book row. The gate forces the confirm flag: the layers
        above it (the plugin approval, the dry-run default, the apply
        refusal on a re-gated payload) ARE the confirmation, so no plugin
        code ever passes one by hand."""
        action = writeops.action_remove_book(book_id, confirm=True)
        return f"remove book {book_id}", action


class WriteGate(PlanGate):
    """The plan face plus the one execution path: apply() runs the pass
    behind the standing rails -- the closed-Calibre guard, the mandatory
    out-of-tree backup, one batch per pass via run_write_batch (issue #81:
    the rails were documented in this file and never enforced)."""

    def apply(
        self, db_path: str, actions: list, *, backup_dir, quiet: bool = False
    ) -> int:
        from cquarry_cli.backups import make_backup

        if not backup_dir:
            # Argument validation before the probe, the setwrite order.
            raise PermissionError(
                "an apply pass requires a backup directory: the mandatory "
                "out-of-tree backup rail (pass --backup-dir; the context "
                "carries it)"
            )
        # The setwrite door's own probe; the #103 consolidation lane owns
        # deduplicating the copies across the write doors.
        from cquarry_cli.setwrite import _calibre_running

        if _calibre_running():
            raise PermissionError("Calibre is running; close it before an apply pass")
        make_backup(db_path, str(backup_dir))
        return writeops.run_write_batch(db_path, actions, quiet=quiet)


_PLAN_GATE = PlanGate()
_WRITE_GATE = WriteGate()
