"""Manifest sealing: ``run approve``, ``run sign`` and ``run verify-seal``.

The bodies here were ``cquarry_cli.run``'s until the #153 split; the
run module stays the import and patch surface. The seam rule: every
name tests patch on ``cquarry_cli.run`` is referenced through the
facade (``run.<name>``) at call time, so
``mock.patch("cquarry_cli.run.<name>")`` keeps intercepting. Never
import those helpers directly here.
"""

from __future__ import annotations

import json
import sys
from datetime import UTC, datetime

from cquarry_cli import manifest
from cquarry_cli.db_ops_common import emit_verb_json


def _load(manifest_path: str) -> dict | None:
    """The raw manifest object, or None after printing why there isn't one."""
    try:
        with open(manifest_path, encoding="utf-8") as f:
            man = json.load(f)
    except (OSError, json.JSONDecodeError, UnicodeDecodeError) as e:
        print(f"ERROR: cannot read the manifest: {e}", file=sys.stderr)
        return None
    if not isinstance(man, dict):
        print("ERROR: the manifest is not a JSON object.", file=sys.stderr)
        return None
    return man


def _unresolved_lossy(man: dict) -> set[str]:
    """Approved lossy-flagged files whose pending repairs have no surviving
    ``resolution: "apply"`` consent decision (#281)."""
    consents = {
        # .get: validate() checks the kind, not the payload keys, so a
        # hand-edited entry without a file key must reach the sign door's
        # clean exit 2, not a KeyError.
        d.get("file")
        for d in man["decisions_needed"]
        if d["kind"] == "lossy_consent" and d.get("resolution") == "apply"
    }
    approved = set(man["approved_for_import"])
    return {
        f["path"]
        for f in man["files"]
        if f["path"] in approved
        and f["lossy"]["flagged"]
        and any(not r.get("applied") for r in f["lossy"]["repairs"])
    } - consents


def approve_manifest(manifest_path: str) -> int:
    """Re-derive the approved set from the per-file verdicts (``cquarry run
    approve``), the sanctioned propagation for a reviewer verdict flip.

    The 2026-09-19 hole: a flip required editing ``verdict`` AND rebuilding
    ``approved_for_import`` by hand -- two places, no warning on divergence,
    and sign sealed whatever the list said. The verdict field is the single
    source of truth; this verb re-derives the list from it (REPLACE, so a
    flip back to a refusal also propagates) and saves. Loads like sign
    (structure checks, no seal check) so a deliberate post-sign edit can be
    re-approved instead of dead-ending; save() re-seals a signed manifest
    over its new content."""
    man = _load(manifest_path)
    if man is None:
        return 2
    problems = manifest.validate(man, check_seal=False, check_approval_pairing=False)
    if problems:
        print("ERROR: invalid manifest: " + "; ".join(problems), file=sys.stderr)
        return 2
    added, removed = manifest.approve_from_verdicts(man)
    try:
        manifest.save(man, manifest_path)
    except ValueError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2
    print(
        f"Approved set re-derived from the verdicts: "
        f"{len(man['approved_for_import'])} approved "
        f"(+{len(added)} / -{len(removed)})."
    )
    for path in added:
        print(f"  + {path}")
    for path in removed:
        print(f"  - {path}")
    if man.get("signed"):
        print(
            "The manifest was signed; the save re-sealed it over the new "
            "list. Re-run `cquarry run sign` to refresh the signature "
            "timestamp."
        )
    return 0


def sign_manifest(manifest_path: str) -> int:
    """Seal the reviewed manifest for phase 2 (``cquarry run sign``).

    Loads the raw JSON and checks structure but NOT the seal, so both the
    first sign and a re-sign after a deliberate post-sign edit work; the
    human re-signing IS the approval of the new content. One derivation is
    enforced at this door: the approved list must match what the per-file
    verdicts imply. A divergence is the 2026-09-19 flip-without-propagation
    hole -- sign refuses and names `run approve` as the fix, instead of
    sealing a list that disagrees with the verdicts it also seals."""
    man = _load(manifest_path)
    if man is None:
        return 2
    problems = manifest.validate(man, check_seal=False, check_approval_pairing=False)
    if problems:
        print("ERROR: invalid manifest: " + "; ".join(problems), file=sys.stderr)
        return 2
    # The pairing cross-check is replaced by this stronger derivation: it
    # covers BOTH divergence directions (over-listed and under-listed),
    # and the refusal names the verb that repairs it.
    derived = manifest.approved_from_verdicts(man)
    listed = sorted(man.get("approved_for_import") or [])
    if derived != listed:
        print(
            "ERROR: approved_for_import disagrees with the per-file verdicts "
            f"({len(derived)} file(s) carry the approved verdict, "
            f"{len(listed)} are listed). Verdicts are the single source of "
            "truth: re-derive the list with `cquarry run approve --manifest "
            "FILE`, then sign again.",
            file=sys.stderr,
        )
        return 2
    # The lossy-consent coverage gate (#281): phase 2 refuses an import
    # whose pending lossy-flagged files lack surviving `resolution:
    # "apply"` consent decisions, so the seal refuses the same shape
    # here -- BEFORE the signature act, not after it. Same trigger and
    # all-or-nothing rule as phase 2's own guard (including the
    # --apply-lossy mint's already-applied shape, which carries the
    # consent in the flag and deliberately no decisions).
    unresolved = _unresolved_lossy(man)
    if unresolved:
        print(
            "ERROR: lossy consent is all-or-nothing: "
            f"{len(unresolved)} lossy-flagged "
            "file(s) still pending consent while repairs are ready to "
            "apply; resolve every lossy_consent (or none), then re-sign.",
            file=sys.stderr,
        )
        return 2
    again = bool(man.get("signed"))
    manifest.sign(man)
    try:
        manifest.save(man, manifest_path)
    except ValueError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2
    lossy = sum(1 for f in man["files"] if f["lossy"]["flagged"])
    print(
        f"{'Re-signed' if again else 'Signed'}: {manifest_path} "
        f"({len(man['approved_for_import'])} approved, {lossy} lossy-flagged)."
    )
    print("phase 2 recomputes the seal at load and refuses any later edit.")
    return 0


def verify_manifest_seal(manifest_path: str, *, as_json: bool = False) -> int:
    """Check a manifest's seal without writing (``cquarry run verify-seal``):
    0 when phase 2 would load it, 1 when it wouldn't, 2 when it can't be
    read. The same validation phase 2 loads through decides, so this verb
    never disagrees with it."""
    man = _load(manifest_path)
    if man is None:
        return 2
    signed = bool(man.get("signed"))
    problems = manifest.validate(man)
    if not signed:
        problems.append("the manifest is not signed; sign it with `cquarry run sign`")
    structure = manifest.validate(man, check_seal=False, check_approval_pairing=False)
    age = None
    try:
        age = round(
            (
                datetime.now(UTC) - datetime.fromisoformat(man["signed_at"])
            ).total_seconds()
        )
    except KeyError, TypeError, ValueError:
        pass
    approved, decisions = man.get("approved_for_import"), man.get("decisions_needed")
    report = {
        "manifest": manifest_path,
        "valid": not problems,
        "signed": signed,
        "schema": man.get("schema"),
        "signed_at": man.get("signed_at"),
        "age_seconds": age,
        "approved": len(approved) if isinstance(approved, list) else None,
        "decisions_needed": len(decisions) if isinstance(decisions, list) else None,
        "unresolved_lossy_consent": None
        if structure
        else sorted(_unresolved_lossy(man)),
        "covered": [] if structure else manifest.sealed_fields(man),
        "problems": problems,
    }
    if as_json:
        emit_verb_json(report)
        return 0 if report["valid"] else 1
    print(f"Seal {'valid' if report['valid'] else 'INVALID'}: {manifest_path}")
    for problem in problems:
        print(f"  problem: {problem}")
    if signed:
        print(
            f"  signed: {report['signed_at']}"
            + (f" ({_age(age)} ago)" if age is not None else "")
        )
    print(f"  approved: {report['approved']}; decisions: {report['decisions_needed']}")
    if report["unresolved_lossy_consent"]:
        print(
            "  lossy repairs without consent: "
            f"{len(report['unresolved_lossy_consent'])} file(s)"
        )
    if report["covered"]:
        print("  covered fields: " + ", ".join(report["covered"]))
    return 0 if report["valid"] else 1


def _age(seconds: int) -> str:
    for size, unit in ((86400, "day"), (3600, "hour"), (60, "minute")):
        if seconds >= size:
            count = seconds // size
            return f"{count} {unit}{'s' if count != 1 else ''}"
    return "less than a minute"
