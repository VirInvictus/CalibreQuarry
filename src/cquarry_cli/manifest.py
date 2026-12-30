"""The acquisition manifest (``acquisition-manifest/2``): the
machine-readable hand-off between the three import phases and the calling
agent (Phase 17, roadmap box 1).

One JSON file per batch lives in the library-local ``.agents/manifests/``
directory and is RETAINED after phase 3 (Brandon's 2026-09-06 decision):
the prose ``project_*.md`` records beside it stay the human summary, while
the manifest remains the durable structured record of which batch imported
which book from which file. ``cquarry run phase1`` creates it, phase 2
appends import outcomes, phase 3 consumes it and emits the batch record.

Shape (all writers must keep this honest; :func:`validate` is the gate):

- manifest-level: ``schema``, ``created``/``updated``, ``downloads_dir``,
  ``signed``/``signed_at`` (Brandon's sign-off of the phase-1 report;
  the signature IS standing consent for the lossy repairs the report
  listed, per the 2026-09-06 decision), ``signature`` (the seal:
  an HMAC over the approved set, the per-file stamps, provenance, and
  lossy flags, and the decisions list, recomputed by every load of a
  signed manifest so a post-sign edit fails loudly instead of importing),
  ``files``, ``quarantines``, ``decisions_needed``,
  ``approved_for_import``.
- per-file: path, format, size, reviewed source identity, ``provenance`` (the ``#source`` stamp's
  origin: seeded from the filename's site markers at phase 1, corrected
  at review, sealed at sign, stamped mechanically at import per the
  2026-09-06 decision),
  ``verdict``, ``checks``, ``lossy`` (flagged repairs; applied only when
  the manifest is signed), ``repairs`` + ``backup_path``, ``stamps``
  (the seed metadata phase 2 hands ``add_book``), ``origin`` (the
  download a staged copy came from; staged batches only), ``duplicate_of``
  (the matched library book's id, or the matched sibling's path for a
  within-batch refusal),
  and the phase-2 ``import`` block (imported id, download outcome,
  clears, mechanical fixes, clobber watch).
- ``settled`` (optional): the decisions a reviewer closed in the menu, each
  with the ``choice`` and when it was made; sealed with the rest.
- ``decisions_needed`` entries carry a ``kind`` from a fixed taxonomy.
  The runner never guesses: refused duplicates (kind ``duplicate``),
  failed/ambiguous metadata downloads (``metadata_download``; the
  2026-09-06 decision pushes residue to phase 3 rather than a GUI
  fallback), missing lossy consent, and anything else the phases cannot
  decide alone land here while the batch continues.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from cquarry_cli.acquisition import (
    encodable,
    fingerprint,
    json_digest,
    valid_fingerprint,
)

SCHEMA_NAME = "acquisition-manifest/2"
LEGACY_SCHEMA_NAME = "acquisition-manifest/1"

MANIFESTS_DIRNAME = os.path.join(".agents", "manifests")
LEGACY_MANIFESTS_DIRNAME = os.path.join(".claude", "manifests")

#: cc9 `#audience` appended to every imported book (2026-09-06 decision:
#: unconditional, no per-file override in the schema).
DEFAULT_AUDIENCE = "Brandon"

FILE_VERDICTS = (
    "approved_for_import",
    "quarantined",
    "rejected",
    "duplicate_refused",
    "needs_decision",
)

#: The seal is tamper-EVIDENCE, not secret authentication: the key is a
#: constant of the schema, so anybody can recompute it. What it buys is that
#: an edit after sign() no longer validates quietly: every load of a signed
#: manifest recomputes the seal over the fields an import would act on and
#: refuses a mismatch loudly. Re-sign (``cquarry run sign``) after a
#: deliberate edit; that is the human approving the new content.
_SEAL_KEY = b"cquarry acquisition-manifest/1 seal key v1"

DECISION_KINDS = (
    "duplicate",
    "metadata_download",
    "lossy_consent",
    "manual_repair",
    "investigate",
)

DOWNLOAD_OUTCOMES = (
    "ok",
    "no_result",
    "ambiguous",
    "failed",
    "deferred_to_phase3",
)

_REQUIRED_TOP = (
    "schema",
    "created",
    "updated",
    "downloads_dir",
    "files",
    "quarantines",
    "decisions_needed",
    "approved_for_import",
    "signed",
    "signed_at",
    "signature",
)
_REQUIRED_FILE = (
    "path",
    "format",
    "size",
    "provenance",
    "verdict",
    "checks",
    "lossy",
    "repairs",
    "backup_path",
    "stamps",
    "duplicate_of",
    "import",
)
_REQUIRED_IMPORT = (
    "imported_id",
    "download_outcome",
    "clears",
    "fixes",
    "clobber_watch",
)
_REQUIRED_LOSSY = ("flagged", "repairs")


def manifests_dir(library_dir: str) -> str:
    """The library's manifests directory: ``.agents/manifests``, unless the
    library has no ``.agents`` tree and already keeps its manifests under
    ``.claude`` (issue #342)."""
    legacy = os.path.join(library_dir, LEGACY_MANIFESTS_DIRNAME)
    if not os.path.isdir(os.path.join(library_dir, ".agents")) and os.path.isdir(
        legacy
    ):
        return legacy
    return os.path.join(library_dir, MANIFESTS_DIRNAME)


def new_manifest(downloads_dir: str) -> dict[str, Any]:
    """A fresh, valid manifest for one vetting batch."""
    now = datetime.now(UTC).isoformat()
    return {
        "schema": SCHEMA_NAME,
        "created": now,
        "updated": now,
        "downloads_dir": os.path.abspath(downloads_dir),
        "signed": False,
        "signed_at": None,
        "signature": None,
        "files": [],
        "quarantines": [],
        "decisions_needed": [],
        "approved_for_import": [],
    }


def new_file_entry(path: str, *, source=...) -> dict[str, Any]:
    """One per-file record with its byte identity, when a source exists."""
    if source is ...:
        try:
            source = fingerprint(path)
        except OSError, ValueError:
            source = None
    return {
        "path": path,
        "format": os.path.splitext(path)[1][1:].upper(),
        "size": source["size"] if source is not None else None,
        "source": source,
        "provenance": None,
        "verdict": "needs_decision",
        "checks": {},
        "lossy": {"flagged": False, "repairs": []},
        "repairs": [],
        "backup_path": None,
        "stamps": {},
        "duplicate_of": None,
        "import": {
            "imported_id": None,
            "download_outcome": None,
            "clears": {"tags_removed": 0, "rating_cleared": False},
            "fixes": [],
            "clobber_watch": None,
        },
    }


def add_file(manifest: dict[str, Any], entry: dict[str, Any]) -> None:
    """Append a per-file record keyed by path (one entry per file)."""
    existing = {f["path"] for f in manifest["files"]}
    if entry["path"] in existing:
        raise ValueError(f"duplicate manifest file entry: {entry['path']!r}")
    manifest["files"].append(entry)


def approve(manifest: dict[str, Any], paths: list[str]) -> None:
    """Mark files approved for import (the phase-1 verdict the signer sees).

    The verdict field is the source of truth, so every listed path must
    already carry verdict ``approved_for_import``: a list entry that
    disagrees with its file's verdict is how a rejected file rides into
    phase 2, and validate() refuses that pairing even when the manifest is
    edited by hand after the fact."""
    known = {f["path"]: f for f in manifest["files"]}
    for path in paths:
        entry = known.get(path)
        if entry is None:
            raise ValueError(f"cannot approve unknown file: {path!r}")
        if entry["verdict"] != "approved_for_import":
            raise ValueError(
                f"cannot approve {path!r}: its verdict is "
                f"{entry['verdict']!r}; set the verdict first"
            )
    manifest["approved_for_import"] = sorted(
        set(manifest["approved_for_import"]) | set(paths)
    )


def approved_from_verdicts(manifest: dict[str, Any]) -> list[str]:
    """The approved set the per-file verdicts imply, sorted.

    The verdict field is the single source of truth; this is the derivation
    the sign verb enforces and ``run approve`` applies, so a reviewer verdict
    flip has a sanctioned propagation path instead of a hand-rebuilt list."""
    return sorted(
        entry["path"]
        for entry in manifest.get("files", [])
        if isinstance(entry, dict) and entry.get("verdict") == "approved_for_import"
    )


def approve_from_verdicts(manifest: dict[str, Any]) -> tuple[list[str], list[str]]:
    """Re-derive ``approved_for_import`` from the per-file verdicts.

    REPLACE, not the union approve() grows: a reviewer flipping a file
    FROM approved back to rejected must lose it from the list, or the flip
    is a lie. Returns (added, removed) for the caller's report."""
    derived = approved_from_verdicts(manifest)
    current = sorted(manifest.get("approved_for_import") or [])
    added = [p for p in derived if p not in current]
    removed = [p for p in current if p not in derived]
    manifest["approved_for_import"] = derived
    return added, removed


def add_decision(manifest: dict[str, Any], kind: str, **detail: Any) -> dict[str, Any]:
    """Record a decisions_needed entry; the run continues, never guesses."""
    if kind not in DECISION_KINDS:
        raise ValueError(
            f"unknown decision kind {kind!r} (known: {', '.join(DECISION_KINDS)})"
        )
    entry = {"kind": kind, **detail}
    manifest["decisions_needed"].append(entry)
    return entry


def open_decisions(manifest: dict[str, Any]) -> list[dict[str, Any]]:
    """The decisions that stop an import.

    ``metadata_download`` is phase 2's own product. A lossy repair with
    ``"resolution": "apply"`` carries its consent, and a duplicate that phase 1
    refused is settled by its verdict (#60); a duplicate decision on any other
    verdict still blocks."""
    refused = {
        f.get("path")
        for f in manifest["files"]
        if f.get("verdict") == "duplicate_refused"
    }
    return [
        d
        for d in manifest["decisions_needed"]
        if d["kind"] != "metadata_download"
        and not (d["kind"] == "lossy_consent" and d.get("resolution") == "apply")
        and not (d["kind"] == "duplicate" and d.get("file") in refused)
    ]


def _seal_payload(data: dict[str, Any]) -> dict[str, Any]:
    """The manifest content the seal binds: the approved set, the per-file
    stamps, provenance, and lossy flags, and the decisions list. Stamps and
    provenance because phase 2 imports them as metadata; the decisions
    because removing a blocking decision is as much an attack as adding an
    approval. Verdicts and formats are sealed too (#310): phase 2 reads the
    verdict to settle the duplicate gate and the format for cover extraction
    and #91 recovery, so a post-sign flip of either must fail every load.
    Import outcomes (imported ids, download records) are deliberately
    outside: they are the phases' own product, written after the gate."""
    files = [
        f for f in data.get("files") or [] if isinstance(f, dict) and f.get("path")
    ]
    payload = {
        "schema": data.get("schema"),
        "approved_for_import": sorted(data.get("approved_for_import") or []),
        "stamps": {f["path"]: f.get("stamps") for f in files},
        "provenance": {f["path"]: f.get("provenance") for f in files},
        "lossy": {f["path"]: f.get("lossy") for f in files},
        "verdicts": {f["path"]: f.get("verdict") for f in files},
        "formats": {f["path"]: f.get("format") for f in files},
        "decisions_needed": data.get("decisions_needed") or [],
    }

    if data.get("schema") == SCHEMA_NAME:
        payload["downloads_dir"] = data.get("downloads_dir")
        payload["sources"] = {f["path"]: f.get("source") for f in files}
        payload["sizes"] = {f["path"]: f.get("size") for f in files}
        payload["checks"] = {f["path"]: f.get("checks") for f in files}
        payload["repairs"] = {f["path"]: f.get("repairs") for f in files}
        # Only staged batches (#377) have these, so older seals still match.
        if origins := {f["path"]: f["origin"] for f in files if "origin" in f}:
            payload["origins"] = origins
        if data.get("settled"):
            payload["settled"] = data["settled"]
    return payload


def review_identity(data):
    """Identity shared by approval and receipt across result-only updates."""
    approved = set(data["approved_for_import"])
    return json_digest(
        {
            "schema": data["schema"],
            "created": data["created"],
            "signing_time": data["signed_at"],
            "downloads_dir": data["downloads_dir"],
            "approved": {
                entry["path"]: {
                    key: entry.get(key)
                    for key in (
                        "size",
                        "source",
                        "format",
                        "provenance",
                        "stamps",
                        "checks",
                        "repairs",
                    )
                }
                | {
                    "repair_selection": [
                        {
                            key: value
                            for key, value in record.items()
                            if key != "applied"
                        }
                        for record in entry["lossy"]["repairs"]
                    ],
                }
                for entry in data["files"]
                if entry["path"] in approved
            },
        }
    )


def _compute_seal(data: dict[str, Any]) -> str:
    canonical = encodable(
        json.dumps(
            _seal_payload(data),
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        ),
        "manifest",
    )
    return hmac.new(_SEAL_KEY, canonical.encode("utf-8"), hashlib.sha256).hexdigest()


def sealed_fields(data: dict[str, Any]) -> list[str]:
    """The names of the content a seal over ``data`` binds."""
    return sorted(_seal_payload(data))


def verify_seal(data: Any) -> bool:
    """Recompute the seal over the current content and compare (unsigned
    manifests trivially verify; the gate is ``signed`` + a matching seal)."""
    if not isinstance(data, dict) or not data.get("signed"):
        return True
    return bool(data.get("signature")) and data["signature"] == _compute_seal(data)


def sign(manifest: dict[str, Any]) -> None:
    """Brandon signs the phase-1 report (``cquarry run sign``): standing
    consent for the lossy repairs the report listed, and the gate phase 2
    refuses to run without. Signing also seals the approved set, the
    stamps, the provenance, the lossy flags, the per-file verdicts and
    formats (#310), and the decisions list: any later edit to those fails
    every load until the manifest is re-signed."""
    manifest["signed"] = True
    manifest["signed_at"] = datetime.now(UTC).isoformat()
    manifest["signature"] = _compute_seal(manifest)


def file_by_path(manifest: dict[str, Any], path: str) -> dict[str, Any] | None:
    for entry in manifest["files"]:
        if entry["path"] == path:
            return entry
    return None


def validate(
    data: Any,
    *,
    check_seal: bool = True,
    check_approval_pairing: bool = True,
) -> list[str]:
    """Return every structural problem with ``data`` (empty list = valid).

    With ``check_seal`` (the default, and how every consumer loads), a
    signed manifest must also carry a seal matching its content. The sign
    verb passes ``check_seal=False`` so a deliberate post-sign edit can be
    loaded, re-approved, and re-signed instead of dead-ending.

    ``check_approval_pairing=False`` suspends the approved_for_import vs
    per-file-verdict cross-check. Only the sign/approve pair passes it
    False: approve exists to REPAIR exactly that pairing (a reviewer verdict
    flip leaves the list divergent, and the manifest cannot be loaded to fix
    itself otherwise), and sign replaces the check with the stronger
    derived-vs-listed comparison that covers both divergence directions."""
    errors: list[str] = []
    if not isinstance(data, dict):
        return ["manifest must be a JSON object"]
    for key in _REQUIRED_TOP:
        if key not in data:
            errors.append(f"missing top-level key: {key}")
    modern = data.get("schema") == SCHEMA_NAME
    if not modern and data.get("schema") != LEGACY_SCHEMA_NAME:
        errors.append(
            f"unsupported acquisition manifest schema: {data.get('schema')!r}"
        )
    files = data.get("files")
    if not isinstance(files, list):
        errors.append("files must be a list")
        return errors
    known_paths: set[str] = set()
    verdicts: dict[str, Any] = {}
    for entry in files:
        if not isinstance(entry, dict):
            errors.append("every file entry must be an object")
            continue
        path = entry.get("path")
        if not isinstance(path, str) or not path:
            errors.append("file entry missing path")
            continue
        if path in known_paths:
            errors.append(f"duplicate file entry: {path!r}")
        known_paths.add(path)
        verdicts[path] = entry.get("verdict")
        for key in _REQUIRED_FILE:
            if key not in entry:
                errors.append(f"{path}: missing file key: {key}")
        if modern and "source" not in entry:
            errors.append(f"{path}: missing file key: source")
        elif (
            modern
            and entry["source"] is not None
            and not valid_fingerprint(entry["source"])
        ):
            errors.append(f"{path}: invalid source fingerprint")
        if entry.get("verdict") not in FILE_VERDICTS:
            errors.append(f"{path}: unknown verdict {entry.get('verdict')!r}")
        for key in ("checks", "stamps"):
            if key in entry and not isinstance(entry[key], dict):
                errors.append(f"{path}: {key} must be an object")
        if "repairs" in entry and not isinstance(entry["repairs"], list):
            errors.append(f"{path}: repairs must be a list")
        lossy = entry.get("lossy")
        if isinstance(lossy, dict):
            if "repairs" in lossy and (
                not isinstance(lossy["repairs"], list)
                or any(not isinstance(record, dict) for record in lossy["repairs"])
            ):
                errors.append(f"{path}: lossy repairs must be a list of objects")
            for key in _REQUIRED_LOSSY:
                if key not in lossy:
                    errors.append(f"{path}: lossy missing key: {key}")
        elif "lossy" in entry:
            # #310: sealing.py indexes f["lossy"]["flagged"]; a null or
            # non-object lossy must be a structural error here, never a
            # TypeError at the seal door.
            errors.append(f"{path}: lossy must be an object, got {lossy!r}")
        import_block = entry.get("import")
        if isinstance(import_block, dict):
            for key in _REQUIRED_IMPORT:
                if key not in import_block:
                    errors.append(f"{path}: import missing key: {key}")
            outcome = import_block.get("download_outcome")
            if outcome is not None and outcome not in DOWNLOAD_OUTCOMES:
                errors.append(f"{path}: unknown download_outcome {outcome!r}")
        elif "import" in entry:
            errors.append(f"{path}: import must be an object, got {import_block!r}")
    approved = data.get("approved_for_import", [])
    if not isinstance(approved, list):
        errors.append(f"approved_for_import must be a list, got {approved!r}")
    elif any(not isinstance(path, str) for path in approved):
        errors.append("approved_for_import paths must be strings")
    decisions = data.get("decisions_needed", [])
    if not isinstance(decisions, list):
        errors.append("decisions_needed must be a list")
        decisions = []
    settled = data.get("settled", [])
    if not isinstance(settled, list) or any(not isinstance(s, dict) for s in settled):
        errors.append("settled must be a list of objects")
    for decision in decisions:
        if not isinstance(decision, dict) or "kind" not in decision:
            errors.append("every decisions_needed entry needs a kind")
        elif decision["kind"] not in DECISION_KINDS:
            errors.append(f"unknown decision kind {decision['kind']!r}")
    if check_approval_pairing and isinstance(approved, list):
        approved_paths = set()
        for path in approved:
            if not isinstance(path, str):
                continue
            if path in approved_paths:
                errors.append(f"duplicate approved path: {path!r}")
            approved_paths.add(path)
            if path not in known_paths:
                errors.append(f"approved_for_import names an unlisted file: {path!r}")
            elif verdicts.get(path) != "approved_for_import":
                errors.append(
                    f"{path}: listed in approved_for_import but its verdict is "
                    f"{verdicts.get(path)!r}; phase 2 imports only what the "
                    "verdict approved"
                )
    if check_seal and data.get("signed"):
        if not data.get("signature"):
            errors.append(
                "signed manifest carries no seal; sign it with `cquarry run sign`"
            )
        elif not errors and data["signature"] != _compute_seal(data):
            errors.append(
                "seal mismatch: the manifest was modified after signing; "
                "re-sign it (`cquarry run sign`) if the edit was deliberate"
            )
    return errors


def save(manifest: dict[str, Any], path: str) -> None:
    """Stamp ``updated`` and write atomically (temp + os.replace). A signed
    manifest is re-sealed over its current content: the writer owns the
    state it is saving, so a phase-2 append leaves the retained manifest
    verifiable for phase 3 rather than sealed in the past."""
    manifest["updated"] = datetime.now(UTC).isoformat()
    if manifest.get("signed"):
        manifest["signature"] = _compute_seal(manifest)
    problems = validate(manifest)
    if problems:
        raise ValueError("refusing to save an invalid manifest: " + "; ".join(problems))
    destination = Path(path).absolute()
    destination.parent.mkdir(parents=True, exist_ok=True)
    f = tempfile.NamedTemporaryFile(
        mode="w",
        encoding="utf-8",
        dir=destination.parent,
        prefix=f".{destination.name}.",
        suffix=".cquarry-tmp",
        delete=False,
    )
    tmp = Path(f.name)
    try:
        with f:
            json.dump(manifest, f, indent=1)
            f.write("\n")
        os.replace(tmp, destination)
    finally:
        tmp.unlink(missing_ok=True)


def load(path: str) -> dict[str, Any]:
    """Load and validate a manifest; raises ValueError listing problems.
    For a signed manifest the problems include a missing or mismatching
    seal (an edit after signing), so phase 2 and phase 3 never consume
    content the signature did not cover."""
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    problems = validate(data)
    if problems:
        raise ValueError(f"invalid manifest {path!r}: " + "; ".join(problems))
    return data
