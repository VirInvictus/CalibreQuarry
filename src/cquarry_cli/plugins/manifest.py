"""The plugin manifest contract (Phase 21): parse, validate, and floor-check.

A plugin declares itself in a ``cquarry-plugin.toml`` at its package root
(see the cquarry-plugins spec; the same contract governs both sides). Every
version gate here fails CLOSED naming the version found, the floor required,
and the fix -- the floor_refusal idiom the whole repo uses. The cquarry
floor is judged against the engine the process ACTUALLY imported (the
version_guard.py honest-source rule, never dist metadata that can lag a
checkout); the calibrequarry floor against this package's own version.
"""

from __future__ import annotations

import re
import tomllib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from cquarry_cli.plugins.schema import Verb, parse_verbs

MANIFEST_NAME = "cquarry-plugin.toml"
SCHEMA = 1
CAPABILITIES = frozenset({"read", "write", "network"})
VERSION_RE = re.compile(r"^\d+\.\d+\.\d+$")
FLOOR_RE = re.compile(r"^>=(\d+)(\.(\d+))?(\.(\d+))?$")
# Installed versions may carry PEP 440 suffixes. Plugin requirements remain
# inclusive floors with a numeric final release and implicit epoch zero.
_INSTALLED_VERSION_RE = re.compile(
    r"""
    v?(?:(?P<epoch>[0-9]+)!)?
    (?P<release>[0-9]+(?:\.[0-9]+)*)
    (?P<pre>[-_.]?(?:alpha|beta|preview|pre|rc|a|b|c)[-_.]?[0-9]*)?
    (?P<post>-[0-9]+|[-_.]?(?:post|rev|r)[-_.]?[0-9]*)?
    (?P<dev>[-_.]?dev[-_.]?[0-9]*)?
    (?:\+[a-z0-9]+(?:[-_.][a-z0-9]+)*)?
    """,
    re.IGNORECASE | re.ASCII | re.VERBOSE,
)
ENTRY_RE = re.compile(
    r"^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*:[A-Za-z_][A-Za-z0-9_]*$"
)


class ManifestError(ValueError):
    """A manifest that refuses to load; the message names the defect."""


class FloorError(ValueError):
    """A version gate the running stack cannot satisfy; names found/required/fix."""


@dataclass(frozen=True)
class Manifest:
    name: str
    version: str
    api_version: int
    license: str
    capabilities: tuple[str, ...]
    entry: str
    description: str
    requires_cquarry: str
    requires_calibrequarry: str
    upstream: dict
    path: Path
    probes: tuple[str, ...] = ()
    verbs: Mapping[str, Verb] = field(default_factory=dict)

    @property
    def dir(self) -> Path:
        return self.path.parent

    @property
    def writes(self) -> bool:
        return "write" in self.capabilities

    def capabilities_of(self, argv: Sequence[str]) -> tuple[str, ...]:
        """What one command may use. When the manifest describes its verbs, a
        verb gets only its own effects, and one that isn't described can only
        read."""
        if not self.verbs or not argv:
            return self.capabilities
        verb = self.verbs.get(argv[0])
        if verb is None:
            return tuple(name for name in self.capabilities if name == "read")
        return verb.capabilities

    @property
    def networks(self) -> bool:
        return "network" in self.capabilities


def _version_tuple(text: str) -> tuple[int, ...]:
    version = _INSTALLED_VERSION_RE.fullmatch(text.strip())
    if version is None:
        raise ValueError(f"invalid version: {text!r}")
    return tuple(int(part) for part in version["release"].split("."))


def _floor_tuple(floor: str) -> tuple[int, ...]:
    """'>=1.29.2' -> (1, 29, 2); the floor shape is validated before this runs."""
    return _version_tuple(floor.removeprefix(">="))


def _satisfies_floor(text: str, floor: str) -> bool:
    version = _INSTALLED_VERSION_RE.fullmatch(text.strip())
    if version is None:
        return False
    try:
        release = _version_tuple(text)
        minimum = _floor_tuple(floor)
        if int(version["epoch"] or "0"):
            return True
    except ValueError:
        return False
    width = max(len(release), len(minimum))
    release += (0,) * (width - len(release))
    minimum += (0,) * (width - len(minimum))
    at_least_final = not version["pre"] and (not version["dev"] or version["post"])
    return release > minimum or (release == minimum and bool(at_least_final))


def host_version() -> str:
    """This package's version, the calibrequarry side of the floor check."""
    from cquarry_cli import __version__

    return __version__


def engine_version() -> str | None:
    """The cquarry engine version the process actually imported.

    The honest source is the imported module object (``__version__``, or the
    engine config module's VERSION constant); dist metadata is the LAST
    resort because it can lag a checkout. ``None`` means the engine is not
    importable at all, and every cquarry floor then refuses fail-closed.
    """
    try:
        import cquarry
    except ImportError:
        return None
    version = getattr(cquarry, "__version__", None)
    if version:
        return str(version)
    config = getattr(cquarry, "config", None)
    version = getattr(config, "VERSION", None)
    if version:
        return str(version)
    return None


def require_engine(label: str, floor: str) -> None:
    """Require an importable engine that satisfies the supplied floor."""
    engine = engine_version()
    if engine is None:
        raise FloorError(
            f"{label}: requires {floor} but the cquarry "
            "engine is not importable; fix: pip install --user cquarry"
        )
    if not _satisfies_floor(engine, floor):
        raise FloorError(
            f"{label}: requires {floor} but the imported "
            f"engine is {engine}; fix: pip install --user --upgrade cquarry"
        )


def check_floors(manifest: Manifest) -> None:
    """Raise FloorError unless the running stack satisfies the manifest.

    All three gates (api_version plus the two dependency floors) check here,
    each refusal naming found, floor, and fix. api_version is a contract
    integer: a plugin built for a NEWER host api refuses until the host
    catches up, and a host refusing an older one says so the same way.
    """
    if manifest.api_version > _HOST_API_VERSION:
        raise FloorError(
            f"{manifest.name}: manifest api_version {manifest.api_version} exceeds "
            f"this host's plugin API ({_HOST_API_VERSION}); fix: upgrade calibrequarry"
        )
    require_engine(manifest.name, manifest.requires_cquarry)
    host = host_version()
    if not _satisfies_floor(host, manifest.requires_calibrequarry):
        raise FloorError(
            f"{manifest.name}: requires {manifest.requires_calibrequarry} but this "
            f"host is {host}; fix: pip install --user --upgrade calibrequarry"
        )


#: The plugin-API contract this host speaks. It increments when the gate or
#: entry surface changes shape; plugins declaring a higher api_version refuse
#: above. Contract 2 adds the per-plugin config seam
#: (PluginContext.load_config/save_config). Contract 3 adds PlanGate /
#: WriteGate separation, network logging, and sort/size factories. Contract 4
#: adds the PluginContext context manager, cache_dir(), library_key(),
#: open_output(), progress()/page() host UX hooks, delete_files="trash" on
#: plan_remove_book, and the full writeops plan_* factory set (#103).
_HOST_API_VERSION = 4


def load_manifest(path: Path) -> Manifest:
    """Parse and validate one manifest; raises ManifestError on any defect."""
    path = Path(path)
    try:
        with path.open("rb") as fh:
            data = tomllib.load(fh)
    except (OSError, tomllib.TOMLDecodeError) as e:
        raise ManifestError(f"{path}: unreadable manifest: {e}") from e
    if type(data.get("schema")) is not int or data["schema"] != SCHEMA:
        raise ManifestError(
            f"{path}: manifest schema {data.get('schema')!r} is not {SCHEMA}; "
            "this host refuses unknown schemas fail-closed"
        )
    name = data.get("name")
    if not isinstance(name, str) or not name.strip():
        raise ManifestError(f"{path}: missing or empty 'name'")
    if name != path.parent.name:
        raise ManifestError(
            f"{path}: name {name!r} must equal its directory name {path.parent.name!r}"
        )
    version = data.get("version")
    if not isinstance(version, str) or not VERSION_RE.match(version):
        raise ManifestError(f"{path}: 'version' must be X.Y.Z, got {version!r}")
    api_version = data.get("api_version")
    if (
        not isinstance(api_version, int)
        or isinstance(api_version, bool)
        or api_version < 1
    ):
        raise ManifestError(f"{path}: 'api_version' must be a positive integer")
    license_text = data.get("license")
    if not isinstance(license_text, str) or not license_text.strip():
        raise ManifestError(f"{path}: missing or empty 'license'")
    capabilities = data.get("capabilities")
    if (
        not isinstance(capabilities, list)
        or not capabilities
        or any(
            not isinstance(cap, str) or cap not in CAPABILITIES for cap in capabilities
        )
    ):
        raise ManifestError(
            f"{path}: 'capabilities' must be a non-empty subset of "
            f"{sorted(CAPABILITIES)}, got {capabilities!r}"
        )
    entry = data.get("entry")
    if not isinstance(entry, str) or not ENTRY_RE.match(entry):
        raise ManifestError(
            f"{path}: 'entry' must be 'module:function' into the plugin dir, "
            f"got {entry!r}"
        )
    description = data.get("description")
    if not isinstance(description, str) or not description.strip():
        raise ManifestError(f"{path}: missing or empty 'description'")
    requires = data.get("requires")
    if not isinstance(requires, dict):
        raise ManifestError(f"{path}: missing [requires] (the version floors)")
    floors: dict[str, str] = {}
    for key in ("cquarry", "calibrequarry"):
        floor = requires.get(key)
        if not isinstance(floor, str) or not FLOOR_RE.match(floor):
            raise ManifestError(
                f"{path}: requires.{key} must be a '>=X.Y.Z' floor, got {floor!r}"
            )
        floors[key] = floor
    upstream = data.get("upstream")
    if not isinstance(upstream, dict):
        raise ManifestError(f"{path}: missing [upstream] (the provenance block)")
    verify = data.get("verify", {})
    if not isinstance(verify, dict):
        raise ManifestError(f"{path}: 'verify' must be a table")
    probes = verify.get("probes", [])
    if not isinstance(probes, list) or any(
        not isinstance(probe, str) for probe in probes
    ):
        raise ManifestError(f"{path}: verify.probes must be a list of argv strings")
    try:
        verbs = parse_verbs(data.get("verbs", {}), capabilities)
    except ValueError as e:
        raise ManifestError(f"{path}: {e}") from None
    return Manifest(
        name=name,
        version=version,
        api_version=api_version,
        license=license_text,
        capabilities=tuple(capabilities),
        entry=entry,
        description=description,
        requires_cquarry=floors["cquarry"],
        requires_calibrequarry=floors["calibrequarry"],
        upstream=upstream,
        path=path,
        probes=tuple(probes),
        verbs=verbs,
    )
