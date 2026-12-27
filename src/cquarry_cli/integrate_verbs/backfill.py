"""run backfill: fill empty fields from downloaded metadata."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys

from cquarry_cli import integrate, opf_apply
from cquarry_cli.integrate_verbs.report import _print_plan, _print_results
from cquarry_cli.targets import resolve_targets


def plan_backfill(db, args) -> list[dict]:
    fields = [f for f in (args.fields or "").split(",") if f]
    # comments is deliberately NOT offered: the OPF round-trip carries
    # publisher HTML and overwriting a curated description from it is a
    # curation decision, not a backfill.
    allowed = {"title", "authors", "publisher", "isbn"}
    bad = [f for f in fields if f not in allowed]
    if bad:
        raise ValueError(
            f"unknown field(s): {', '.join(bad)}; available: "
            + ", ".join(sorted(allowed))
        )
    if not fields:
        raise ValueError("run backfill needs --fields (title,authors,...)")
    plans = []
    for bid in resolve_targets(db, args):
        book = db.get_book(bid)
        plans.append(
            {
                "book": bid,
                "action": "backfill",
                "fields": fields,
                "title": book["title"],
                "authors": book["authors"],
                "isbn": book["identifiers"].get("isbn", ""),
            }
        )
    return plans


def run_backfill(db, args, *, apply: bool, before_apply=None) -> int:
    try:
        plans = plan_backfill(db, args)
    except ValueError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2
    if not apply:
        return _print_plan(plans, args, "backfill plan")
    if not shutil.which("fetch-ebook-metadata"):
        print("ERROR: fetch-ebook-metadata is not on PATH.", file=sys.stderr)
        return 2
    if before_apply and (rc := before_apply()):
        return rc
    applied = failed = 0
    import tempfile

    for p in plans:
        # No --allowed-plugin: by default every enabled metadata source
        # runs, which is what a backfill wants ("Google Images" here was
        # the cover plugin and silently allowed no metadata source at all
        # -- caught by the authorized live drill, 3.39.2-era).
        # -o alone: the OPF arrives on stdout (the stray "--opf <file>"
        # this used to append was a positional the binary ignores).
        query = ["fetch-ebook-metadata", "-o"]
        if p["isbn"]:
            query += ["--isbn", p["isbn"]]
        else:
            query += ["--title", p["title"] or ""]
            if p["authors"]:
                query += ["--authors", p["authors"][0]]
        opf = None
        try:
            fd, opf = tempfile.mkstemp(suffix=".opf")
            os.close(fd)
            proc = subprocess.run(
                query,
                capture_output=True,
                text=True,
                errors="replace",
                timeout=300,
            )
            if proc.returncode != 0 or not proc.stdout.strip():
                p["result"] = "failed"
                p["detail"] = "metadata source returned nothing"
                failed += 1
                continue
            with open(opf, "w", encoding="utf-8") as f:
                f.write(proc.stdout)
            if _apply_backfill(db, p, opf):
                applied += 1
            else:
                failed += 1
        except subprocess.TimeoutExpired:
            p["result"] = "failed"
            p["detail"] = "metadata source timed out"
            failed += 1
        finally:
            if opf and os.path.exists(opf):
                os.unlink(opf)
    return _print_results(plans, args, applied, failed)


def _apply_backfill(db, plan: dict, opf_path: str) -> bool:
    """Apply the requested fields from an OPF through the shared applier."""
    ok, detail = opf_apply.apply_opf_metadata(
        db.db_path,
        plan["book"],
        opf_path,
        fields=plan["fields"],
        require_metadata_elem=True,
        writer_cls=integrate.WritableCalibreDB,
    )
    if not ok:
        plan["result"] = "failed"
        plan["detail"] = detail
        return False
    plan["result"] = "applied"
    return True


#: calibredb catalog picks its plugin from the output file's extension and
#: SILENTLY falls back to the EPUB plugin on anything it does not recognize,
#: so each verb enforces its own extension: a .bib request must never
#: quietly produce an EPUB.
