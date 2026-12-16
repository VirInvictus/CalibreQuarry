"""The plugin registry and the approvals ledger.

Two small inspectable JSON stores beside the engine's config
(``~/.config/cquarry/``): the registry (sources + installed plugins) and the
approvals ledger (the recorded approvals that gate write-capable plugins).
Not SQLite: dozens of rows, human-diffable. The base directory moves with
``CQUARRY_PLUGIN_HOME`` so the suite runs hermetic.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

REGISTRY_SCHEMA = 1
APPROVALS_SCHEMA = 1


class StoreError(ValueError):
    """An unreadable or malformed registry or approvals file."""


def plugin_home() -> Path:
    """The base directory for the registry, approvals, and clone cache."""
    override = os.environ.get("CQUARRY_PLUGIN_HOME")
    if override:
        return Path(override)
    from cquarry.config import CONFIG_FILE

    return Path(CONFIG_FILE).parent


def registry_path() -> Path:
    return plugin_home() / "plugins.json"


def approvals_path() -> Path:
    return plugin_home() / "plugin-approvals.json"


def cache_root() -> Path:
    return plugin_home() / "cache"


def plugin_config_dir(name: str) -> Path:
    """One config directory per plugin (its exemptions, options)."""
    return plugin_home() / "config" / name


def plugin_cache_dir(name: str) -> Path:
    """One persistent data-cache directory per plugin, separate from git source clones."""
    return plugin_home() / "plugin-cache" / name


def load_json(path: Path, default):
    """Load JSON or return the default; a corrupt file reads as the default
    with the path named on stderr (a torn config must not kill a verb)."""
    if not Path(path).exists():
        return default
    try:
        with Path(path).open(encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError) as e:
        print(f"NOTE: ignoring unreadable config {path}: {e}", file=sys.stderr)
        return default


def save_json(path: Path, data) -> None:
    _write_json(Path(path), data)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _read_json(path: Path, default: dict) -> dict:
    try:
        with path.open(encoding="utf-8") as fh:
            data = json.load(fh)
    except FileNotFoundError:
        return default
    except (OSError, ValueError) as e:
        raise StoreError(f"cannot read {path}: {e}") from e
    if not isinstance(data, dict):
        raise StoreError(f"{path}: expected a JSON object")
    schema = data.get("schema")
    if type(schema) is not int or schema != default["schema"]:
        raise StoreError(f"{path}: unsupported schema {schema!r}")
    return data


def _require_strings(path: Path, row: dict, label: str, keys: tuple[str, ...]) -> None:
    for key in keys:
        value = row.get(key)
        if not isinstance(value, str) or not value.strip():
            raise StoreError(f"{path}: {label} requires a non-empty {key!r}")


def _write_json(path: Path, data: dict) -> None:
    """Atomic replace: a torn registry or approvals file must never exist."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=f".{path.name}-",
            suffix=".tmp",
            delete=False,
        ) as fh:
            tmp = Path(fh.name)
            json.dump(data, fh, indent=2, sort_keys=True)
            fh.write("\n")
        os.replace(tmp, path)
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)


@dataclass
class Registry:
    sources: list[dict]
    plugins: dict[str, dict]

    @classmethod
    def load(cls) -> "Registry":
        path = registry_path()
        data = _read_json(
            path, {"schema": REGISTRY_SCHEMA, "sources": [], "plugins": {}}
        )
        sources, plugins = data.get("sources", []), data.get("plugins", {})
        if not isinstance(sources, list) or any(
            not isinstance(row, dict) for row in sources
        ):
            raise StoreError(f"{path}: sources must be a list of objects")
        if not isinstance(plugins, dict) or any(
            not isinstance(row, dict) for row in plugins.values()
        ):
            raise StoreError(f"{path}: plugins must map names to objects")
        for row in sources:
            _require_strings(path, row, "source", ("slug", "url", "kind", "path"))
            if row["kind"] not in ("git", "local"):
                raise StoreError(f"{path}: unsupported source kind {row['kind']!r}")
        for name, row in plugins.items():
            _require_strings(path, row, f"plugin {name!r}", ("source", "dir"))
        return cls(sources=sources, plugins=plugins)

    def save(self) -> None:
        _write_json(
            registry_path(),
            {
                "schema": REGISTRY_SCHEMA,
                "sources": self.sources,
                "plugins": self.plugins,
            },
        )

    def source(self, slug: str) -> dict | None:
        for entry in self.sources:
            if entry["slug"] == slug:
                return entry
        return None

    def source_for_url(self, url: str) -> dict | None:
        return next((entry for entry in self.sources if entry["url"] == url), None)

    def add_source(self, slug: str, url: str, kind: str, path: str) -> dict:
        entry = {
            "slug": slug,
            "url": url,
            "kind": kind,
            "path": path,
            "last_commit": "",
            "added": _now(),
        }
        self.sources.append(entry)
        return entry

    def drop_source(self, slug: str) -> int:
        """Forget a source and every plugin it provides; returns the count."""
        before = len(self.plugins)
        self.sources = [s for s in self.sources if s["slug"] != slug]
        self.plugins = {n: p for n, p in self.plugins.items() if p["source"] != slug}
        return before - len(self.plugins)


@dataclass
class Approvals:
    entries: dict[str, list[dict]]

    @classmethod
    def load(cls) -> "Approvals":
        path = approvals_path()
        data = _read_json(path, {"schema": APPROVALS_SCHEMA, "approvals": {}})
        entries = data.get("approvals", {})
        if not isinstance(entries, dict) or any(
            not isinstance(history, list)
            or any(not isinstance(row, dict) for row in history)
            for history in entries.values()
        ):
            raise StoreError(f"{path}: approvals must map names to lists of objects")
        for name, history in entries.items():
            for row in history:
                _require_strings(
                    path,
                    row,
                    f"approval for {name!r}",
                    ("payload_sha256", "version", "approved_at"),
                )
                caps = row.get("capabilities")
                if not isinstance(caps, list) or any(
                    not isinstance(cap, str) for cap in caps
                ):
                    raise StoreError(
                        f"{path}: approval for {name!r} needs a capabilities list"
                    )
        return cls(entries=entries)

    def save(self) -> None:
        _write_json(
            approvals_path(), {"schema": APPROVALS_SCHEMA, "approvals": self.entries}
        )

    def record(
        self, name: str, version: str, capabilities: list[str], payload_hash: str
    ) -> dict:
        """Append one approval; the entry stays as history even after removal."""
        entry = {
            "version": version,
            "capabilities": capabilities,
            "payload_sha256": payload_hash,
            "approved_at": _now(),
        }
        self.entries.setdefault(name, []).append(entry)
        return entry

    def active(self, name: str) -> dict | None:
        history = self.entries.get(name)
        return history[-1] if history else None

    def approves(self, name: str, payload_hash: str) -> bool:
        """True only when the ACTIVE approval carries this exact payload hash.

        Any payload, version, or capability change re-gates: the hash is the
        update-safety mechanism, and no flag bypasses it.
        """
        active = self.active(name)
        return bool(active and active.get("payload_sha256") == payload_hash)
