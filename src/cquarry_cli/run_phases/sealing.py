"""Manifest sealing: ``run approve`` and ``run sign``.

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

from cquarry_cli import manifest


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
    try:
        with open(manifest_path, encoding="utf-8") as f:
            man = json.load(f)
    except (OSError, json.JSONDecodeError) as e:
        print(f"ERROR: cannot read the manifest: {e}", file=sys.stderr)
        return 2
    if not isinstance(man, dict):
        print("ERROR: the manifest is not a JSON object.", file=sys.stderr)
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
    try:
        with open(manifest_path, encoding="utf-8") as f:
            man = json.load(f)
    except (OSError, json.JSONDecodeError) as e:
        print(f"ERROR: cannot read the manifest: {e}", file=sys.stderr)
        return 2
    if not isinstance(man, dict):
        print("ERROR: the manifest is not a JSON object.", file=sys.stderr)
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
