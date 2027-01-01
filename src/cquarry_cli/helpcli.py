"""The two-level help surface: a compact overview on bare `--help` and
focused deep-dive pages on `--help TOPIC` (plus per-verb pages under `run`).
On a terminal the output is ANSI-colored with the exact CPython 3.14
argparse theme (the colorization argparse itself would have printed before
the custom renderer took over); piped output stays plain.

The grammar is untouched: this module runs as a pre-parse intercept in
cli.main() and only ever prints. Flag tables are generated from the live
parser's argument groups, so a flag added to a group shows up in its topic
by construction; the curated layer is the prose and the per-verb claim map
(which run flag belongs to which verb), and tests/test_help.py pins that
map against build_parser() so an undocumented flag cannot land quietly."""

import json
import os
import re
import sys
import argparse
import textwrap

import vir_tui

from cquarry_cli import VERSION
from cquarry_cli.style import (
    C_LABEL,
    C_LONG_OPT,
    C_PROG,
    C_SHORT_OPT,
    color as style_color,
)

# Group titles, shared with cli.py's add_argument_group calls so topic
# rendering can find the groups without knowing their positions.
MODES_TITLE = "modes (pick exactly one)"
SCOPING_TITLE = "scoping"
OUTPUT_TITLE = "output"
DISPLAY_TITLE = "display tweaks"
MODIFIERS_TITLE = "mode modifiers"
WRITE_TITLE = "write verbs (Calibre must be closed)"
SET_TITLE = (
    "set writes (dry-run by default; --apply requires --backup-dir and Calibre closed)"
)

TOPICS = (
    "read",
    "write",
    "set",
    "run",
    "plugin",
    "intake",
    "examples",
    "all",
    "json",
    "operations",
)

#: The semantics `--help json` used to leave to the prose pages (issue
#: #58): the exit contract per topic and the gate annotations that say
#: what writes and what must be true before it does. Additive-only by
#: house rule: the existing `topics` name list and `groups` keep their
#: shapes, and consumers parse them unchanged. The `read` and `run`
#: exit strings are the SAME literals their prose pages print (pinned
#: by tests/test_help.py so the two surfaces cannot drift); `write` and
#: `set` compose their pages' sentences.
TOPIC_DETAILS = {
    "read": {
        "exits": "0 clean, 1 findings (mode-dependent), 2 usage.",
        "modes": "mutually exclusive: pick exactly one per invocation; "
        "two modes in one invocation is a usage error (exit 2), the error "
        "names the flags involved",
        "writes": "nothing (every read mode is read-only)",
    },
    "write": {
        "exits": "0 clean, 1 a live-Calibre lock refusal, 2 usage.",
        "gates": [
            "every write flag commits immediately: no dry run, no --apply, no backup",
            "Calibre must be closed (a lock is exit 1; a usage problem is exit 2)",
            "one batch() transaction per invocation; --remove-book cannot "
            "combine with any other verb and gates behind --confirm-remove",
        ],
    },
    "set": {
        "exits": "0 clean, 1 a failed pass (committed: false) or a "
        "live-Calibre refusal, 2 usage.",
        "gates": [
            "one target source (--ids, --from-search, --from-untagged, "
            "--from-manifest, --from-pick), then any number of --batch-* verbs",
            "dry run by default; --apply demands --backup-dir (outside the "
            "library) and Calibre closed",
            "one transaction by default: any per-(book, verb) failure rolls "
            "the whole pass back; --commit-per-book relaxes it",
        ],
    },
    "run": {
        "exits": "0 clean; 1 failed apply or a live-Calibre refusal; "
        "2 usage or trouble-found per verb (each page states which)",
        "gates": [
            "library operations execute at --apply (dry run by default); "
            "the apply verbs (run.apply_verbs) demand a closed Calibre and "
            "--backup-dir outside the library",
            "the acquisition-pathway verbs (phase1/sign/approve/"
            "verify-seal/phase2/phase3) have no --apply; the signed manifest is the gate",
        ],
    },
    "plugin": {
        "exits": "0 clean; 1 a refused gate (an unapproved or re-gated write "
        "plugin, a floor block, a failed verify or probe, a dead source); "
        "2 usage.",
        "gates": [
            "plugins come from registered sources (git URL or local path); "
            "the registry (~/.config/cquarry/plugins.json) and the approvals "
            "ledger (plugin-approvals.json) are the durable records",
            "three version gates check fail-closed at add, install, update, "
            "verify, and run: api_version against this host's plugin API, "
            "requires.cquarry against the engine the process actually "
            "imported, requires.calibrequarry against this host",
            "write-capable plugins install, update, and run --apply only on a "
            "recorded approval whose payload sha256 matches the live payload; "
            "any change re-gates and no flag bypasses it",
            "plugin writes ride the same writeops seams as the CLI's own "
            "verbs (dry-run default, backups, the closed-Calibre guard, "
            "FORBIDDEN_COLUMNS refused by label); network is "
            "declared-and-logged",
            "trust boundary: procedural, not a security sandbox (Python "
            "plugins load in-process); the gates make accidents hard and "
            "records complete",
        ],
    },
    "intake": {
        "exits": "0 complete, 1 findings or failed apply, 2 usage or setup.",
        "gates": [
            "stage apply copies files into a new batch folder; stage archive "
            "moves originals there at --apply; neither deletes or overwrites",
            "stamping writes at --apply and needs an out-of-tree --backup-dir",
            "reconcile writes at --apply, with Calibre closed and a database backup",
            "PDF, EPUB and DJVU operations use the external tools named in the intake guide",
        ],
    },
    "examples": {
        "exits": None,
        "gates": [
            "copy-paste recipes only; exits ride the mode or verb each example uses"
        ],
    },
    "all": {
        "exits": None,
        "gates": ["every topic page rendered in sequence; exits ride the named topic"],
    },
    "json": {
        "exits": None,
        "gates": ["this document; per-topic exits and gates ride topic_details"],
    },
    "operations": {
        "exits": None,
        "gates": ["typed descriptions as JSON; opens no library and runs nothing"],
    },
}

# The renderer lays out PLAIN text and paints the finished lines through
# cquarry_cli.style -> vir_tui.core, so column math never sees zero-width
# escape sequences, one layout serves both faces, and --theme /
# VIR_TUI_THEME=hacker re-skins help output automatically.
_LONG_OPT = re.compile(r"(?<![\w/-])--[\w][\w-]*")
_SHORT_OPT = re.compile(r"(?<![\w-])-([A-Za-z])\b")
_LABEL = re.compile(r"\b[A-Z][A-Z0-9]*\b")
_PROG = re.compile(r"(?<![\w~./])cquarry\b")


def _can_color(stream=None) -> bool:
    """FORCE_COLOR wins, then non-empty NO_COLOR, PYTHON_COLORS=0, and an
    active curses TUI suppress, then a TTY check: piped output (tests,
    README embedding) stays plain."""
    if stream is None:
        stream = sys.stdout
    force = os.environ.get("FORCE_COLOR")
    if force and force != "0":
        return True
    if os.environ.get("NO_COLOR"):
        return False
    if os.environ.get("PYTHON_COLORS") == "0":
        return False
    if vir_tui.tui_active():
        return False
    try:
        return stream.isatty()
    except ValueError:
        return False


def _paint_line(line: str) -> str:
    """Paint the command-shaped tokens of one finished layout line: long
    options, short options, ALL-CAPS metavars/labels, and the prog name.
    Prose stays plain."""
    line = _LONG_OPT.sub(
        lambda m: style_color(m.group(0), C_LONG_OPT, force=True), line
    )
    line = _SHORT_OPT.sub(
        lambda m: style_color(m.group(0), C_SHORT_OPT, force=True), line
    )
    line = _LABEL.sub(lambda m: style_color(m.group(0), C_LABEL, force=True), line)
    line = _PROG.sub(lambda m: style_color(m.group(0), C_PROG, force=True), line)
    return line


def paint(text: str, enabled: bool | None = None) -> str:
    """Colorize a finished help page (layout already done on plain text).
    Disabled (piped, NO_COLOR, PYTHON_COLORS=0, active TUI) returns the
    text unchanged; FORCE_COLOR forces. Stripped of codes, the painted
    render is identical to the plain one."""
    if enabled is None:
        enabled = _can_color()
    if not enabled:
        return text
    return "\n".join(_paint_line(line) for line in text.splitlines())


# The run verbs, staged the way the acquisition pathway thinks about them:
# (verb, one-liner). Order is the run overview's order.
RUN_STAGES: tuple[tuple[str, tuple[tuple[str, str], ...]], ...] = (
    (
        "the acquisition pathway (vet -> import -> curate)",
        (
            ("phase1", "vet a downloads dir into a review manifest"),
            ("sign", "seal the reviewed manifest for phase 2"),
            ("approve", "re-derive the approved set from the per-file verdicts"),
            ("verify-seal", "check a manifest's seal without writing"),
            ("status", "show where a batch stands and what to do next"),
            ("phase2", "import the signed manifest as one batch"),
            ("phase3", "curate the import, then the mechanical pass"),
        ),
    ),
    (
        "library operations (dry-run by default; --apply executes)",
        (
            ("add", "import book files (or one --empty record) into the library"),
            (
                "edit",
                "edit one target set's metadata in $EDITOR or from a plan file",
            ),
            ("convert", "ebook-convert targets to another format"),
            ("polish", "ebook-polish EPUBs (smarten, subset, jacket, ...)"),
            ("cover", "set or remove covers"),
            ("cover-source", "source covers for coverless books (the ladder)"),
            ("cover-duplicates", "list books that share one cover image"),
            ("export", "copy format files and sidecars to a directory"),
            ("merge", "fold a duplicate into a keeper book"),
            ("flush", "embed the OPF-dirty queue (calibredb embed_metadata)"),
            ("backfill", "fetch title/authors/publisher/isbn from metadata sources"),
            ("trash", "list, restore, delete, empty, or expire .caltrash"),
            ("data-files", "list, export, or manage extra files on a book"),
            ("maintain", "vacuum/analyze/integrity-check the database and FTS sidecar"),
            (
                "refresh-sizes",
                "re-sync every format's stored size to the on-disk truth",
            ),
            ("recover", "list or settle file writes that a crash interrupted"),
            (
                "annotations",
                "import, remove, or reindex e-reader annotations",
            ),
            (
                "notes",
                "set or remove entity notes through the native notes seam",
            ),
            (
                "versions",
                "the opt-in version repository: retained masters, copies, candidates",
            ),
        ),
    ),
    (
        "headless calibre verbs (Phase 20 parity)",
        (
            ("backup-metadata", "regenerate sidecar OPFs over the dirtied queue"),
            ("restore-database", "rebuild a metadata.db from stored OPFs"),
            ("clone", "create a fresh-schema empty library"),
            ("create-library", "initialize an empty Calibre library"),
            ("fts-index", "drive Calibre's full-text extractor / report status"),
            ("catalog-epub", "calibredb's EPUB catalog plugin"),
            ("catalog-bibtex", "export a BibTeX catalog"),
            ("customize", "manage Calibre plugins without the GUI"),
            ("debug-tools", "explode / implode / diff / kepubify / inspect-mobi"),
            ("device", "list, read, and (at --apply) change files on a reader"),
            ("config", "show which library, settings and plugin folder are in use"),
            ("completion", "print a completion script for bash, zsh or fish"),
            ("news", "fetch news editions via Calibre's recipes (network at --apply)"),
        ),
    ),
)
RUN_VERBS: tuple[str, ...] = tuple(verb for _, verbs in RUN_STAGES for verb, _ in verbs)

# Which run flags each verb consumes. Shared flags every verb accepts
# (--apply where it mutates, --db, --format, --quiet) live in
# SHARED_RUN_FLAGS instead, so the claim map stays per-verb truth.
SHARED_RUN_FLAGS = ("apply", "db", "format", "quiet")
# The verbs that actually consult --apply (dry run by default). The
# acquisition-pathway verbs do NOT: phase1's file-side writes are the
# separate --stamp/--apply-lossy/--quarantine opt-ins, and
# sign/approve/phase2/phase3 execute the manifest exactly as their pages
# document, so their pages must not advertise --apply.
APPLY_VERBS = frozenset(
    {
        "add",
        "convert",
        "edit",
        "polish",
        "cover",
        "cover-source",
        "export",
        "merge",
        "flush",
        "backfill",
        "trash",
        "data-files",
        "backup-metadata",
        "restore-database",
        "create-library",
        "clone",
        "fts-index",
        "catalog-epub",
        "catalog-bibtex",
        "customize",
        "debug-tools",
        "device",
        "news",
        "maintain",
        "refresh-sizes",
        "recover",
        "annotations",
        "notes",
    }
)


def shared_flags_for(verb: str) -> tuple[str, ...]:
    if verb in APPLY_VERBS:
        return SHARED_RUN_FLAGS
    return ("db", "format", "quiet")


def _run_subparsers(parser) -> dict:
    """Return ``{verb_name: subparser}`` from ``cquarry run``'s live subparsers."""
    run_p = _subcommand(parser, "run")
    sub_action = next(a for a in run_p._actions if a.dest == "phase")
    return dict(sub_action.choices)


def derive_verb_flags(parser=None) -> dict[str, tuple[str, ...]]:
    """Derive each run verb's flag dests directly from its live subparser (#103)."""
    if parser is None:
        parser = _parser()
    shared = set(SHARED_RUN_FLAGS) | {"help"}
    return {
        verb: tuple(a.dest for a in verb_p._actions if a.dest not in shared)
        for verb, verb_p in _run_subparsers(parser).items()
    }


# Per-verb prose: what it does, what it needs, what it writes. The guard
# vocabulary is the house one: dry-run plans by default; --apply needs
# Calibre closed; mutating verbs need --backup-dir outside the library;
# usage problems exit 2, an open Calibre exits 1.
VERB_PROSE: dict[str, str] = {
    "phase1": (
        "Vet a downloads directory into a review manifest ({date}-batch.json,\n"
        "written under the library's .agents/manifests/ directory, or an\n"
        "existing .claude/manifests/ when there is no .agents/; the run\n"
        "prints the path): bindery repairs (consent-gated when lossy), the\n"
        "DRM audit, the duplicate screen, filename stamps, source digests.\n"
        "metadata.db is only read. Sign that printed path with `run sign`.\n"
        "This verb takes no --manifest: the output path is derived, never\n"
        "supplied. The file-side writes are separate opt-ins: --stamp drives\n"
        "stamp_pdf, --apply-lossy takes bindery's gated lossy repairs, and\n"
        "--quarantine MOVES true DRM hits into _quarantine/ (without it the\n"
        "verdict is recorded and the file stays put)."
    ),
    "sign": (
        "Seal the reviewed manifest for phase 2: structure checks (no seal\n"
        "check, so re-signing after a deliberate edit works), then an HMAC\n"
        "seal over the approved files, reviewed source bytes, repair evidence,\n"
        "metadata, and decisions. Use `run sign --manifest FILE`."
    ),
    "approve": (
        "Re-derive the approved set from the per-file verdicts: the sanctioned\n"
        "propagation when a reviewer flips a verdict. The derived set must\n"
        "match what the verdicts imply in both directions or the load is\n"
        "refused."
    ),
    "status": (
        "Show where an intake batch stands, without changing anything.\n"
        "Without --manifest or --staged it lists every batch in the library.\n"
        "It reads the staging receipt, the manifest and the import receipt,\n"
        "checks them against the files and the library, and names the next\n"
        "command or the decision you have to make. States: complete, accepted\n"
        "(finished with a known leftover), deferred, skipped, pending, failed\n"
        "and unknown. --book ID|FILE shows one book; --format json and\n"
        "--output FILE export the whole review. Exit 1 means a stage failed\n"
        "or its result can't be told; exit 2 means the batch can't be read."
    ),
    "config": (
        "Show which library, settings file, plugin folder, theme and editor\n"
        "cquarry uses here, and what decided each one (a flag, a variable,\n"
        "the saved settings or the default). It opens no library, uses no\n"
        "network and writes nothing. --format json prints the same as data.\n"
        "Exits 0 even when no library is found; the report says so.\n"
        "--check-tools also runs Calibre's tools, Bindery and the PDF and DJVU\n"
        "tools once each, and looks for Pillow. Each one is ok, missing,\n"
        "outdated or error, with its path, version and the commands that need\n"
        "it. A missing tool only matters for those commands, so it exits 0."
    ),
    "completion": (
        "Print a completion script for bash, zsh or fish. It is made from the\n"
        "parser, so it knows every command, flag and fixed value of this\n"
        "version. Save it where your shell looks for completions, and print it\n"
        "again after an update. Pressing Tab needs awk; it never runs cquarry\n"
        "or opens a library. Nothing is written for you."
    ),
    "verify-seal": (
        "Check a manifest the way phase 2 loads it, without writing anything.\n"
        "Prints the approved and decision counts, the signature's age, the\n"
        "fields the seal covers, and lossy repairs that still lack consent.\n"
        "Use `run verify-seal --manifest FILE`, with --format json for a\n"
        "machine report. Exits 0 when the seal is valid, 1 when it is not or\n"
        "the manifest is unsigned, 2 when the file can't be read."
    ),
    "phase2": (
        "Verify every approved source before staging repairs or importing.\n"
        "Use a signed acquisition-manifest/2. Import once and record a receipt\n"
        "with the library identity, book UUIDs and installed format digests.\n"
        "Apply the #source and\n"
        "#audience stamps (--audience, default: the constant house default).\n"
        "Requires\n"
        "--backup-dir (outside the library) and Calibre closed. Use --no-download\n"
        "to defer all metadata downloads to phase 3 and preserve reviewed stamps.\n"
        "A signed per-file deferral also skips that file's download. Otherwise,\n"
        "books with a stamped ISBN can download metadata after commit if Calibre\n"
        "is still closed. An import failure rolls back the batch."
    ),
    "phase3": (
        "Verify the signed approval, committed receipt and installed files.\n"
        "Requires --backup-dir outside the library and Calibre closed.\n"
        "Legacy imports require explicit --reviewed-associations.\n"
        "Curate the verified books (tags, comments, fixes) from\n"
        "--answer-file JSON or TTY prompts (unattended runs always pass\n"
        "--answer-file; the prompts need a terminal), then drive the\n"
        "mechanical pass (bindery + reconcile).\n"
        "To review a whole batch first, write a plan with --export-plan FILE,\n"
        "decide each field in it (set, clear, keep or defer), and preview it\n"
        "with --plan FILE. Adding --apply --expect PLAN_ID runs exactly that\n"
        "preview and the rest of phase 3; the receipt keeps every decision.\n"
        "--resume curates nothing: it runs the stages that failed, never ran,\n"
        "used other tool versions or whose books changed since, then validates.\n"
        "Phase 3 re-validates to 0 errors or\n"
        "exits 1 (curation rolls back; a mechanical-pass failure can leave\n"
        "applied file-side work behind, reported in the batch record).\n"
        "If reconcile finished but its evidence was refused, the error names\n"
        "a --recover-reconcile DB_BACKUP command. It checks the files and\n"
        "catalogue against that backup and writes only the receipt."
    ),
    "edit": (
        "Edit one target set's metadata inside $EDITOR (#330): the verb\n"
        "writes a JSON buffer of the selected books, launches $VISUAL or\n"
        "$EDITOR, validates the result (book ids only select; the\n"
        "NON-NEGOTIABLES columns are never editable), and shows a per-field\n"
        "diff. Dry run by default; --apply with --backup-dir commits every\n"
        "change as ONE batch with the closed-Calibre guard. The editor needs\n"
        "a terminal.\n\n"
        "If the edited text has a mistake, the error is shown and the editor\n"
        "can open again with your text. --from-pick chooses the books on\n"
        "screen instead of with --ids or --search.\n\n"
        "Without a terminal (#373): --export FILE writes the selected books\n"
        "as a plan, with their current values under `original` and a copy to\n"
        "edit under `books`. --plan FILE previews the edited plan, --apply\n"
        "commits it whole or not at all. Both take - for a pipe. A plan is\n"
        "refused when a book is missing, added or repeated, when a field is\n"
        "unknown or a value invalid, or when the library no longer matches\n"
        "`original`. The dry run runs the edits on an in-memory copy, so it\n"
        "needs Calibre closed; it lists other books a changed spelling also\n"
        "touches, and prints a plan id for --expect.\n"
        'A bare list of book objects, or {"42": ["Tag"]} for tags alone,\n'
        "also works with --ids or --search; applying one needs --expect,\n"
        "since it has no `original`.\n"
        "Exit 2 for a bad plan; exit 1 for a stale plan or failed write.\n"
    ),
    "add": (
        "Import book FILES into the library (or create one --empty record):\n"
        "embedded metadata seeds title/authors/publisher/pubdate/language/\n"
        "tags through ebook-meta; a file with no usable seed fails its row\n"
        "naming --title/--authors (filename guesses are never written).\n"
        "Sources are copied, never moved. --automerge picks the duplicate\n"
        "policy against identical books (ignore/overwrite/new_record,\n"
        "plus add_missing: a matching book gains the formats it lacks and\n"
        "a colliding format is skipped; default: disabled, every file\n"
        "imports); the dry plan shows each\n"
        "file against the library as it stands, while an --apply pass also\n"
        "matches later files against the books that same pass created.\n"
        "Dry run by default; --apply needs Calibre closed and --backup-dir\n"
        "(outside the library); one failed file rolls the whole import back."
    ),
    "convert": (
        "Convert the targeted books to --to FORMAT with ebook-convert\n"
        "(--from-format overrides the default largest-other-format source;\n"
        "--save-original snapshots the source as ORIGINAL_<FMT> first).\n"
        "Books already carrying the target format are skipped at plan time.\n"
        "--apply needs Calibre closed and --backup-dir."
    ),
    "polish": (
        "Run ebook-polish on the targeted EPUBs (--polish-ops: comma list of\n"
        "smarten,unused-css,compress-images,subset-fonts,jacket,kepubify;\n"
        "--save-original snapshots ORIGINAL_EPUB first; --restore-original\n"
        "restores ORIGINAL_EPUB over the current EPUB instead of polishing).\n"
        "--apply needs Calibre closed and --backup-dir."
    ),
    "cover": (
        "Set --cover FILE on every targeted book, or remove covers with\n"
        "--remove-cover. --apply needs Calibre closed and --backup-dir."
    ),
    "cover-source": (
        "Source covers for every coverless book (the default target;\n"
        "--search/--ids narrow it) through one ladder, in order: the EPUB's\n"
        "declared cover; the book's own AZW3/MOBI file's embedded cover\n"
        "(ebook-meta --get-cover; the payload must sniff JPEG/PNG); a gated\n"
        "PDF render (150 DPI; declined when blank, when a document-mill\n"
        "banner marker sits on the page, or when the render is landscape --\n"
        "a likely cover spread -- unless --spread-crop takes the right\n"
        "half, measured from the render's own pixels; a page-1 BLANK\n"
        "decline retries ONE page-2 render through the same gates); a\n"
        "gated DJVU page-1 render (ddjvu at 150% scale, re-encoded to PNG\n"
        "in stdlib; the same blank and landscape gates); the cover of\n"
        "exactly one covered same-author sibling (two or more is a\n"
        "declined ambiguity; none is a silent miss); and an explicit\n"
        "--url ID=URL (repeatable), which overrides the ladder for that\n"
        "book: image URLs are used directly, an HTML product page has its\n"
        "og:image/twitter:image extracted and fetched (no search API,\n"
        "nothing scraped beyond the URL supplied). The dry run fully\n"
        "EVALUATES the offline ladder (the renders are read-only), so the\n"
        "plan shows the cover each book would get; the url rung is planned\n"
        "only there. Declined books are the report's worklist, never\n"
        "failures: exit 1 means failed rows only.\n"
        "Network at --apply only (--timeout SECONDS bounds each fetch,\n"
        "default 60). --apply needs Calibre closed and --backup-dir."
    ),
    "export": (
        "Plan concrete export files and refuse destination collisions. --apply copies "
        "formats and requested sidecars outside the library. --update-metadata uses "
        "Calibre to embed library metadata in the exported copies."
    ),
    "merge": (
        "Fold --duplicate ID into --keeper ID: the keeper gains every format\n"
        "it lacks from the duplicate, its extra files, and its highlights and\n"
        "bookmarks. The duplicate's folder moves to .caltrash, never deleted.\n"
        "Highlights and bookmarks only fit the exact file they were made in.\n"
        "When the keeper has a different one, the merge is refused and the\n"
        "plan exits 1; --drop-uncarried merges anyway and loses them.\n"
        "Last-read positions are never copied.\n"
        "The duplicate's metadata is discarded\n"
        "unless you pass --merge-missing: that fills the keeper's empty\n"
        "publisher, date, series, languages, comments and cover, and adds the\n"
        "duplicate's tags and identifiers. The keeper's own values stay, and\n"
        "ratings and custom columns are never copied. The plan lists all of\n"
        "it. --apply needs Calibre closed and --backup-dir."
    ),
    "flush": (
        "Embed current database metadata into the files of every book in\n"
        "the OPF-dirty queue (--search/--ids are optional filters on that\n"
        "queue) via calibredb embed_metadata, --chunk books at a time\n"
        "(default 50). Calibre edits copies kept in --backup-dir. Each copy\n"
        "is compared with its original, and the library file is replaced\n"
        "only when nothing but metadata or the cover changed; otherwise it\n"
        "is held and left alone. Originals of replaced files and a JSON\n"
        "receipt stay in --backup-dir. The EPUB dc:date, identifier and NCX\n"
        "cleanup rides along. The dry run lists every file. --apply needs\n"
        "Calibre closed; exits 1 when a file is held, fails, or still\n"
        "differs from the database."
    ),
    "backfill": (
        "Fetch missing metadata (--fields: comma list of\n"
        "title,authors,publisher,isbn) for the targeted books and apply it to\n"
        "the database at --apply. Network-touching like phase2's download\n"
        "segment. --apply needs Calibre closed and --backup-dir."
    ),
    "trash": (
        "List trash entries or preview a recovery action. --copy-to DIR exports "
        "copies to a directory outside the library at --apply. Use --ids and "
        "--formats to narrow the export. --restore IDs puts entries back into "
        "the library and needs --backup-dir at --apply. Empty, expire, delete, "
        "and restore require Calibre closed when applying."
    ),
    "data-files": (
        "List extra files for --book BOOK_ID or copy one out with --get NAME "
        "--output FILE. --replace permits replacing an existing export. "
        "--add, --rename, and --remove preview changes and require Calibre "
        "closed at --apply. With --add, --auto-rename preserves an existing "
        "file by putting the incoming copy under a merge conflict directory."
    ),
    "backup-metadata": (
        "Regenerate the sidecar metadata.opf files over the dirtied queue\n"
        "(--all: every book). --apply needs Calibre closed and --backup-dir."
    ),
    "maintain": (
        "Vacuum/analyze/integrity-check the library database and its FTS\n"
        "sidecar (upstream's vacuum plus the two maintenance statements).\n"
        "The dry run is a read-only report: integrity rows, page and\n"
        "free-list counts with the reclaimable bytes, and the actions an\n"
        "--apply would run. --apply needs Calibre closed and --backup-dir\n"
        "(VACUUM rewrites the database file) and runs OUTSIDE batch():\n"
        "VACUUM cannot run in a transaction, so the engine pass is this\n"
        "verb's own transaction boundary. --no-vacuum/--no-analyze/\n"
        "--no-fts narrow it; --integrity-check adds the PRAGMA check at\n"
        "--apply (the dry run always reports it)."
    ),
    "cover-duplicates": (
        "List the books whose cover.jpg files are identical, which is how a\n"
        "cover on the wrong book shows up. A group is same-work when every\n"
        "pair has the same title and a shared author, and needs-eyes when not.\n"
        "That is advice: look at the covers before you change one. --ids or\n"
        "--search lists only groups with one of those books, compared with the\n"
        "whole library. It only reads, so Calibre can stay open. Exits 1 when\n"
        "a cover can't be read."
    ),
    "refresh-sizes": (
        "Re-sync every format row's stored size to the file's on-disk\n"
        "truth through the engine's refresh_format_sizes() (the stored-\n"
        "size repair). The dry run is read-only: it counts and lists the\n"
        "rows that disagree with the disk. --apply needs Calibre closed\n"
        "and --backup-dir."
    ),
    "recover": (
        "List file writes that a crash interrupted, or settle them. While\n"
        "such a record exists, writes to that book are refused. The dry run\n"
        "lists each record and exits 1 when there are any. --apply puts the\n"
        "earlier file back, or finishes a change the database had already\n"
        "saved, whichever the disk and the database agree on. A record that fits neither is left for\n"
        "you: check the files, then retire it with --acknowledge TX. --apply\n"
        "needs Calibre closed and --backup-dir."
    ),
    "annotations": (
        "Import, remove, or reindex e-reader annotations (calibredb\n"
        "annotations parity). Exactly one action: --import-book with\n"
        "--import-format and --import-file (the payload is a\n"
        "calibre_annotation_collection v1 collection, validated with the\n"
        "engine's own import validator, or a raw annotation array; '-'\n"
        "reads stdin), --remove-ids ID[,ID...] (annotation row ids, the\n"
        "values --search-annotations and the JSON exports carry), or\n"
        "--reindex (optionally scoped with --ids). The dry run validates\n"
        "the payload and renders the plan read-only. --apply needs\n"
        "Calibre closed and --backup-dir and runs ONE engine call."
    ),
    "notes": (
        "Set or remove one entity note through the native notes seam\n"
        "(the writeops.NotesWriteOp path: the engine dispatches through\n"
        "Calibre's own interpreter behind a whole-tree .calnotes/\n"
        "snapshot, because the notes_fts triggers tokenize with\n"
        "Calibre's compiled C tokenizer). Exactly one action:\n"
        "--set-note FIELD ITEM_ID FILE ('-' reads the document from\n"
        "stdin; HTML or plain text, stored verbatim) or --remove-note\n"
        "FIELD ITEM_ID (the engine's empty-doc delete). The dry run is\n"
        "the engine's own preview, read-only. --apply needs --backup-dir\n"
        "(outside the library): the mandatory snapshot lands there, and\n"
        "the closed-Calibre guard holds."
    ),
    "versions": (
        "The opt-in version repository over cquarry.versionrepo (#389):\n"
        "retained representations for stewardship -- immutable masters\n"
        "(as acquired, never a claim of publisher authenticity),\n"
        "accepted reading copies, derived alternatives, and\n"
        "held/rejected candidates. Exactly one action: --init (create\n"
        "the repository at --versions-root, refused inside a library),\n"
        "--acquire BOOK_ID (--object-format, default EPUB, under --role;\n"
        "a digest-verified private copy, identical bytes deduplicated\n"
        "within the root, the live file never hardlinked), --history\n"
        "BOOK_ID, --verify [BOOK_ID] (re-reads actual bytes; defects\n"
        "exit 1), --retention [BOOK_ID] (a DRY RUN: sharing, unique\n"
        "recoverable copies and bytes; this verb never deletes), --diff\n"
        "A B (byte identity only), --set-role VERSION ROLE (recorded in\n"
        "the manifest's role history; master and rejected terminal), or\n"
        "--restore VERSION --into DIR (NEW digest-verified files into an\n"
        "empty target; a live representation switch is a separate,\n"
        "gated decision). The library is only ever read: Calibre may\n"
        "stay open, and every write lands in the versions root."
    ),
    "restore-database": (
        "Rebuild a metadata.db from the library's stored OPFs into --target\n"
        "DIR: this verb CREATES a database, so --target is required and the\n"
        "destination is never guessed. An existing metadata.db there is\n"
        "replaced only under --force (upstream keeps it as\n"
        "metadata_pre_restore.db). Preview and apply report conflicting entity\n"
        "links and the selected value when cquarry supplies those findings.\n"
        "No --backup-dir: the source library is only read."
    ),
    "clone": (
        "Create a fresh-schema EMPTY library at --target DIR (schema and\n"
        "custom columns only, no books). The target must not exist or must\n"
        "be empty, and never collides with the source. The source is only\n"
        "read."
    ),
    "create-library": (
        "Initialize an empty Calibre library at --target DIR. Requires a new or "
        "empty destination and --apply with Calibre closed."
    ),
    "fts-index": (
        "--fts-status reports the stored preference and format counts. --enable and "
        "--disable change the preference. --queue-reindex and --queue-clear manage "
        "pending format pairs for all books or a target set. These writes need Calibre "
        "closed and --backup-dir. --extract-now (the default action) uses Calibre."
    ),
    "catalog-epub": (
        "Write an EPUB catalog of the library (or a --search/--ids subset) to\n"
        "--dest FILE: calibredb catalog through its EPUB_MOBI plugin. The\n"
        "extension is enforced (a wrong one would silently fall back to the\n"
        "EPUB plugin). Read-only: no backup."
    ),
    "catalog-bibtex": (
        "Write a native BibTeX catalog to --dest FILE (.bib) over all books or a "
        "--search/--ids subset. Optional fields are included when available."
    ),
    "customize": (
        "Calibre plugin management without the GUI: --list-plugins (read\n"
        "only), --add-plugin ZIP, --remove-plugin NAME (builtins unaffected),\n"
        "--enable-plugin / --disable-plugin NAME. Needs no library. Installs\n"
        "and changes happen at --apply and modify your REAL Calibre config\n"
        "(there is no sandbox; Calibre must be closed)."
    ),
    "debug-tools": (
        "Calibre's file-level debugging pair-tools, no library needed:\n"
        "--explode FILE DIR (book into editable parts), --implode DIR FILE\n"
        "(rebuild), --diff OLD NEW, --kepubify / --un-kepubify FILES, and\n"
        "--inspect-mobi FILES. Existence rules are per action: explode checks\n"
        "its FILE, implode its DIR; the other operand is the output, created\n"
        "on demand."
    ),
    "device": (
        "Talk to a connected ebook reader: --device-ls / --device-cat PATH,\n"
        "--device-df, --device-books, and the write verbs --device-mkdir /\n"
        "--device-rm / --device-touch PATH and --device-cp SRC DST (dry-run\n"
        "by default; --apply executes). Needs no library. Without hardware\n"
        "the upstream no-device answer is surfaced as-is."
    ),
    "news": (
        "Fetch news editions through Calibre's builtin recipes\n"
        '(ebook-convert "<Recipe Title>.recipe" out.epub), into --dest DIR\n'
        "(default ./news/<date>/; one <title>.epub per recipe). The default\n"
        "batch is a CURATED SUBSET of free, subscription-free sources, not\n"
        "--all: the installed recipe catalogue can take hours to fetch from sites that\n"
        "actively block automation. --recipe TITLE (exact; repeatable)\n"
        "overrides; --all floods deliberately; --list prints every title.\n"
        "ANTI-BOT CAVEATS: news sites treat scripted fetchers as bots;\n"
        "upstream fights that war for you (recipes carry browser\n"
        "user-agents and calibre refreshes recipe sources from its own\n"
        "server at fetch time), but expect SOME recipes to fail anyway\n"
        "(bot walls, paywalls, redesigns). Failures are isolated: one dead\n"
        "recipe is one report row (its partial output is deleted), the\n"
        "batch continues, exit 1 iff anything failed. Fetches run\n"
        "sequentially: no hammering. Re-running the same command skips the\n"
        "editions already on disk (--force re-fetches). Recipes are\n"
        "addressed by exact title; the handful of titles calibre ships\n"
        "more than once (Deutsche Welle, The Economist, ...) are refused\n"
        "(use Calibre's GUI scheduler for those). Needs no library; no\n"
        "database, no backup, no closed-Calibre guard. The fetched EPUBs\n"
        "are NOT imported: vet them like any downloads dir with\n"
        "`run phase1 <dest>`.\n"
        "Network at --apply only (plus the recipe-source refresh calibre\n"
        "itself performs). --timeout SECONDS bounds each fetch (default\n"
        "1200: a full edition can be a 100+ MB download)."
    ),
}


def _parser():
    from cquarry_cli.cli import build_parser

    return build_parser()


def _groups(parser):
    return parser._action_groups


def _group_by_title(parser, title):
    for g in _groups(parser):
        if g.title == title:
            return g
    return None


def _flag_token(action):
    if action.option_strings:
        token = "/".join(action.option_strings)
    else:
        token = action.dest
    if action.nargs == 0:
        return token
    met = action.metavar
    if met is None:
        if action.choices:
            met = "{" + ",".join(str(c) for c in action.choices) + "}"
        else:
            met = action.dest.upper()
    if isinstance(met, tuple):
        met = " ".join(met)
    elif action.nargs == "?":
        met = f"[{met}]"
    elif isinstance(action.nargs, int) and action.nargs > 1:
        met = " ".join([met] * action.nargs)
    elif action.nargs in ("+", "*"):
        met = f"{met} ..."
    return f"{token} {met}" if met else token


def _flag_rows(actions, pad=26, indent=2, width=88, *, wrap_aligned=True, slack=2):
    """Render aligned options and a separate help block for long entries."""
    lines = []
    prefix = " " * indent
    for action in actions:
        if action.dest == "help" or action.help == argparse.SUPPRESS:
            continue
        token = _flag_token(action)
        detail = " ".join((action.help or "").split())
        if wrap_aligned and len(token) < pad:
            chunks = textwrap.wrap(detail, width - indent - pad)
            lines.append(prefix + (token.ljust(pad) + chunks[0] if chunks else token))
            lines.extend(" " * (indent + pad) + chunk for chunk in chunks[1:])
        elif not wrap_aligned and (
            not detail
            or (
                (not slack or len(token) < pad)
                and len(token) + indent + slack + len(detail) <= width
            )
        ):
            lines.append(prefix + (token.ljust(pad) + detail if detail else token))
        else:
            lines.append(prefix + token)
            lines.extend(
                " " * (indent + 4) + chunk
                for chunk in textwrap.wrap(detail, width - indent - 4)
            )
    return lines


def _wrapped_flag_block(actions, indent=2, width=88):
    return _flag_rows(actions, pad=28, indent=indent, width=width, wrap_aligned=False)


def overview(parser) -> str:
    modes = _group_by_title(parser, MODES_TITLE)
    scoping = _group_by_title(parser, SCOPING_TITLE)
    lines: list[str] = [
        "cquarry - Calibre library toolkit: catalog, stats, audit, export,",
        "the acquisition run pathway, and headless Calibre verbs.",
        "",
        "usage: cquarry [--db DB] [--restrict SEARCH] MODE [mode flags]",
        "       cquarry run VERB [verb flags]",
        "",
    ]
    lines.append(f"{modes.title}:")
    lines.extend(_flag_rows(modes._group_actions))
    lines.append("")
    lines.append(f"{scoping.title}:")
    lines.extend(_flag_rows(scoping._group_actions))
    lines.append("")
    lines.append("also:")
    lines.append(
        "  write verbs   --set-title, --add-tag, ... per-book edits"
        "            (see: --help write)"
    )
    lines.append(
        "  set writes    --from-search/--ids + --batch-* edits"
        "          (see: --help set)"
    )
    lines.append(
        "  run VERB      the acquisition pathway + headless calibre verbs"
        "   (see: --help run)"
    )
    lines.append(
        "  intake       audit, check, screen, stage, reconcile, validate, stamp   (see: --help intake)"
    )
    lines.append("  cquarry (no arguments)        the interactive TUI")
    lines.append("")
    lines.append(
        "exit codes: 0 clean, 1 findings (mode-dependent) or a failed"
        " apply/live-Calibre refusal, 2 usage."
    )
    lines.append("")
    lines.append("deep dives:")
    lines.append(
        "  cquarry --help read|write|set|run|plugin|intake|examples|all|json|operations"
    )
    lines.append("  cquarry --version")
    lines.append("  cquarry run --help VERB        e.g. run --help phase2")
    lines.append("")
    lines.append("example:")
    lines.append(
        '  cquarry --catalog --wing "The Tabletop" --show-tags --db ~/Calibre/metadata.db'
    )
    return "\n".join(lines)


def run_overview() -> str:
    lines: list[str] = [
        "cquarry run - the acquisition pathway and the headless Calibre verbs",
        "",
        "usage: cquarry run VERB [verb flags]",
        "",
    ]
    for stage, verbs in RUN_STAGES:
        lines.append(stage + ":")
        for verb, blurb in verbs:
            lines.append("  " + verb.ljust(20) + blurb)
        lines.append("")
    lines.append(
        "shared flags: --apply (library operations execute at --apply; the"
        " acquisition-pathway verbs have none, except phase3 --plan), --db, --format json,"
        " --quiet, --backup-dir (required at --apply on the mutating verbs:"
        " the out-of-tree backup rail)"
    )
    lines.append("")
    lines.append(f"exit codes: {TOPIC_DETAILS['run']['exits']}")
    lines.append("")
    lines.append("per-verb detail: cquarry run --help VERB   (e.g. run --help phase1)")
    return "\n".join(lines)


def verb_page(verb: str) -> str:
    parser = _parser()
    verb_p = _run_subparsers(parser)[verb]
    shared = set(SHARED_RUN_FLAGS) | {"help"}
    actions = [a for a in verb_p._actions if a.dest not in shared]
    lines: list[str] = [f"run {verb}", "", VERB_PROSE[verb].rstrip(), ""]
    if actions:
        lines.append("flags:")
        lines.extend(_flag_rows(actions, pad=26, width=84, wrap_aligned=False, slack=0))
        lines.append("")
    footer = "shared: " + ", ".join(
        "--apply (execute; dry run without it)" if f == "apply" else f"--{f}"
        for f in shared_flags_for(verb)
    )
    if verb == "phase3":
        footer += " (--apply goes with --plan; without a plan phase 3 always writes)"
    elif verb not in APPLY_VERBS:
        footer += " (this verb ignores --apply: it executes as documented)"
    lines.append(footer)
    return "\n".join(lines)


def topic_read(parser) -> str:
    lines = [
        "cquarry read modes - every mode flag, its modifiers, and scoping",
        "",
        "Modes are mutually exclusive: pick exactly one per invocation.",
        "Everything reads metadata.db read-only; nothing here writes.",
        "`cquarry --help json` lists each mode's formats, modifiers and exits.",
        "",
    ]
    for title in (
        MODES_TITLE,
        MODIFIERS_TITLE,
        DISPLAY_TITLE,
        OUTPUT_TITLE,
        SCOPING_TITLE,
    ):
        group = _group_by_title(parser, title)
        if group is None:
            continue
        lines.append(group.title + ":")
        lines.extend(_wrapped_flag_block(group._group_actions))
        lines.append("")
    lines.append(
        "common sorts (with --search):\n"
        "  --sort-by=-timestamp       newest additions first\n"
        "  --sort-by=sort             Calibre's title sort\n"
        "  --sort-by=author_sort,-pubdate  by author, newest publication first\n"
        "  --sort-by=series           series, then position in the series\n"
        "composition notes:\n"
        "  --book --untagged          select every untagged book\n"
        "  --recent                   sorts by added timestamp. For the highest book ID,\n"
        "                             use --search '' --sort-by=-id --limit 1\n"
        "                             --format json --fields id.\n"
        "  --health --fail-on-findings  turn the dashboard into a gate (exit 1)\n"
        "  --audit --duplicate-key KEY  select a duplicate rule (repeatable)\n"
        "  --analytics genres --genre-depth N   deeper tag-hierarchy levels\n"
        "  --restrict SEARCH          scopes every read mode (--trash stays\n"
        "                             library-shape); refused with write verbs,\n"
        "                             the run verbs, --book/--id, bare --untagged,\n"
        "                             --show-card, --relations, --vl-export, and\n"
        "                             the --notes family (the export-annotations\n"
        "                             --list-* discovery dumps stay library-wide)\n"
        "  two modes in one invocation  a usage error (exit 2); the error\n"
        "                             names the flags involved\n"
        f"exit codes: {TOPIC_DETAILS['read']['exits']}",
    )
    return "\n".join(lines)


def topic_write(parser) -> str:
    group = _group_by_title(parser, WRITE_TITLE)
    lines = [
        "cquarry write verbs - per-book edits, one flag per edit",
        "",
        "Opt-in and dispatched only when a write flag is present. THESE VERBS",
        "COMMIT IMMEDIATELY: no dry run, no --apply, no backup (only",
        "--remove-book gates, behind --confirm-remove). Calibre must be",
        "closed (a lock is exit 1; a usage problem is exit 2). Every edit",
        "funnels through one batch() transaction per invocation, so an",
        "interrupt mid-verb cannot commit a torn edit. (Empty-string values",
        "are refused on the set and schema doors, not here.) Combine freely:",
        "--set-title + --add-tag in one call; --remove-book cannot combine",
        "with any other verb.",
        "",
        group.title + ":",
    ]
    lines.extend(_wrapped_flag_block(group._group_actions))
    return "\n".join(lines)


def topic_set(parser) -> str:
    group = _group_by_title(parser, SET_TITLE)
    lines = [
        "cquarry set writes - one target set, id-less --batch-* verbs",
        "",
        "Pick exactly one target source (--ids, --from-search,",
        "--from-untagged, --from-manifest, --from-pick), then any number of",
        "--batch-* verbs. --ids - reads the ids from standard input.",
        "Dry run by default: the plan prints per book and verb.",
        "--apply demands --backup-dir (outside the library) and Calibre",
        "closed, then commits ONE transaction: any per-(book, verb) failure",
        "rolls the whole pass back (exit 1, committed: false).",
        "--commit-per-book relaxes that to one transaction per book.",
        "--select shows each book's changes first and asks whether to make",
        "them; its questions go to standard error.",
        "",
        group.title + ":",
    ]
    lines.extend(_wrapped_flag_block(group._group_actions))
    return "\n".join(lines)


def topic_run() -> str:
    return run_overview()


def topic_examples() -> str:
    return "\n".join(
        [
            "cquarry examples",
            "",
            "# Catalog a wing, tags instead of ratings, ids for scripting",
            '  cquarry --catalog --wing "The Tabletop" --show-tags --show-id \\',
            "      --db ~/Calibre/metadata.db",
            "",
            "# One catalog per virtual library, into a directory",
            "  cquarry --all-wings --db ~/Calibre --outdir ~/docs/catalogs",
            "",
            "# Search + export JSON",
            '  cquarry --search "tags:Fic.SciFi and rating:>=4" --format json \\',
            "      --output scifi.json --db ~/Calibre/metadata.db",
            "",
            "# The 20 newest books, as JSON",
            "  cquarry --search '' --sort-by=-timestamp --limit 20 \\",
            "      --fields id,title,authors --format json --db ~/Calibre",
            "",
            "# Sort by author, newest publication first; page with --offset",
            "  cquarry --search '' --sort-by=author_sort,-pubdate \\",
            "      --limit 20 --offset 20 --db ~/Calibre",
            "",
            "# Every flag, read mode and run verb, for programs",
            "  cquarry --help json",
            "",
            "# Health digest as a gate",
            "  cquarry --health --fail-on-findings --db ~/Calibre/metadata.db",
            "",
            "# A scoped audit",
            "  cquarry --audit --restrict 'vl:Unsorted' --output audit.csv \\",
            "      --db ~/Calibre/metadata.db",
            "",
            "# What two virtual libraries share, then coverage across all of them",
            '  cquarry --vl-compare "Sci-Fi" "Fantasy" --db ~/Calibre',
            "  cquarry --vl-report --format json --db ~/Calibre",
            "",
            "# Full-text search over the books' actual text",
            '  cquarry --fts "dread empire" --db ~/Calibre/metadata.db',
            "",
            "# Per-book dossier",
            "  cquarry --book 6688 --db ~/Calibre/metadata.db",
            "",
            "# A batch edit over a search, dry run first",
            "  cquarry --from-search 'tags:\"To Sort\"' --batch-add-tag Curated \\",
            "      --db ~/Calibre/metadata.db",
            "",
            "# The acquisition pathway (phase1 prints its manifest path; sign THAT)",
            "  cquarry run phase1 ~/Downloads",
            "  cquarry run sign --manifest <library>/.agents/manifests/2026-10-06-batch.json",
            "  cquarry run phase2 --manifest <same-path> --backup-dir ~/bak --no-download",
            "  cquarry run phase3 --manifest <same-path> --backup-dir ~/bak --answer-file a.json",
            "",
            "# Headless calibre verbs",
            "  cquarry run flush --apply --backup-dir ~/bak --db ~/Calibre/metadata.db",
            "  cquarry run fts-index --fts-status --db ~/Calibre/metadata.db",
        ]
    )


def topic_all(parser) -> str:
    from cquarry_cli.intake.commands import COMMANDS

    lines = ["cquarry - the complete flag reference", ""]
    for group in _groups(parser):
        if not group.title:
            continue
        lines.append(group.title + ":")
        lines.extend(_wrapped_flag_block(group._group_actions))
        lines.append("")
    lines.append(run_overview())
    lines.append("")
    # The plugin subcommand's own flag space (issue #102 part 4: `plugin`
    # was in TOPICS but its flags never reached the complete reference).
    plugin_p = _subcommand(parser, "plugin")
    plugin_choices = next(
        a for a in plugin_p._actions if a.dest == "plugin_command"
    ).choices
    for verb_name in sorted(plugin_choices):
        lines.append(f"plugin {verb_name}:")
        for group in plugin_choices[verb_name]._action_groups:
            if group._group_actions:
                lines.extend(_wrapped_flag_block(group._group_actions))
        lines.append("")
    lines.append(topic_plugin())
    for route, module, _ in COMMANDS:
        lines.extend(("", f"{route}:"))
        lines.extend(_wrapped_flag_block(module.build_parser()._actions))
    return "\n".join(lines)


def _subcommand(parser, name: str):
    """The named subparser off the top-level `sub` positionals."""
    for action in parser._actions:
        if action.dest == "subcommand" and name in getattr(action, "choices", {}):
            return action.choices[name]
    raise ValueError(f"no {name!r} subcommand on the parser")


def topic_plugin() -> str:
    """The plugin-system page: the verb family, its gates, the exit contract."""
    lines = [
        "plugin - the CQ plugin system: git-sourced plugins over a registry",
        "",
        "  cquarry plugin add <git-url-or-path>",
        "      clone (or register a local path), discover the manifests,",
        "      classify single- vs multi-plugin BY DISCOVERY, and install;",
        "      write-capable plugins pass the verify-and-approve gate first.",
        "      --plugin NAME (repeatable) selects a subset of a multi source;",
        "      --no-install registers the source alone; --force re-discovers",
        "      a known source; --yes approves without the prompt.",
        "",
        "  cquarry plugin list [--format json]",
        "      the registry: sources with their last-synced commit; per plugin",
        "      the version, capabilities, live payload hash, approval state,",
        "      and any floor block. --format json is the machine surface.",
        "",
        "  cquarry plugin install <name>",
        "      install from a registered source (write-capable through the gate).",
        "",
        "  cquarry plugin remove <name> | remove --source <url-or-slug>",
        "      unregister; the approvals entries stay as history.",
        "",
        "  cquarry plugin update <name...> | update --all",
        "      fetch each source, name the commit delta, hash-compare per",
        "      plugin: unchanged = no-op line; changed read-only = floor-",
        "      gated update in place; changed write-capable = re-verify and",
        "      re-approve. Every gate runs before anything lands: a source",
        "      with any failed gate rolls its tree back whole (the old",
        "      payload stays installed, the commit is not recorded, and a",
        "      re-run re-gates instead of printing up-to-date). Plugins",
        "      newly appearing in a known source are reported, never",
        "      auto-installed. One dead source never blocks the rest;",
        "      exit 1 names the failures.",
        "",
        "  cquarry plugin verify <name> [--spec FILE]",
        "      the test run against a scratch library: the manifest's [verify]",
        "      probes plus any --spec JSON probes, each a dry run. The",
        "      approval prompt follows for write-capable plugins (--yes for",
        "      scripts). Read-only plugins install without the prompt.",
        "",
        "  cquarry plugin run [--apply] [--library DB] [--backup-dir DIR]",
        "                          <name> [verb] [args...]",
        "      invoke a registered plugin verb (bare: list the verbs). The",
        "      host's --apply/--library/--backup-dir precede the plugin NAME;",
        "      the tail is the plugin's own flag space, passed verbatim.",
        "      Dry-run default; --apply executes writes behind the approval,",
        "      with the mandatory out-of-tree backup and the closed-Calibre",
        "      guard enforced host-side.",
        "",
        f"exit codes: {TOPIC_DETAILS['plugin']['exits']}",
        "",
        "gates:",
    ]
    for gate in TOPIC_DETAILS["plugin"]["gates"]:
        lines.append(f"  - {gate}")
    return "\n".join(lines)


def topic_json() -> str:
    """The complete parser surface as machine-readable JSON, generated from
    the live parser (the same anti-rot principle as the flag tables: a new
    flag lands here by construction). Painted NEVER: the output must stay
    valid JSON even under FORCE_COLOR. Shape: groups (every top-level
    argument group with its flags), read_modes (per mode: formats, output,
    modifiers, restriction and exits), run.verbs (per verb: stage, summary,
    prose, the flags it consumes, the shared flags, and whether it takes
    --apply), run.apply_verbs, topics, usage."""
    from cquarry_cli.cli import read_mode_contracts
    from cquarry_cli.intake.commands import COMMANDS

    parser = _parser()
    run_subs = _run_subparsers(parser)
    shared = set(SHARED_RUN_FLAGS) | {"help"}

    def flag_entry(action):
        entry = {
            "flags": list(action.option_strings) or [action.dest],
            "dest": action.dest,
            "help": " ".join((action.help or "").split()),
        }
        if action.metavar:
            met = action.metavar
            entry["metavar"] = " ".join(met) if isinstance(met, tuple) else met
        if action.choices:
            entry["choices"] = [str(c) for c in action.choices]
        if action.nargs not in (None, 0):
            entry["nargs"] = str(action.nargs)
        entry["takes_value"] = action.nargs != 0
        if action.type in (int, float):
            entry["type"] = action.type.__name__
        if isinstance(action, argparse._AppendAction):
            entry["repeatable"] = True
        return entry

    groups = []
    for group in _groups(parser):
        if not group.title:
            continue
        groups.append(
            {
                "title": group.title,
                "description": group.description or "",
                "flags": [
                    flag_entry(a) for a in group._group_actions if a.dest != "help"
                ],
            }
        )
    verbs = {}
    for stage, stage_verbs in RUN_STAGES:
        for verb, blurb in stage_verbs:
            verb_p = run_subs[verb]
            verbs[verb] = {
                "stage": stage,
                "summary": blurb,
                "prose": " ".join(VERB_PROSE[verb].split()),
                "flags": [
                    flag_entry(a) for a in verb_p._actions if a.dest not in shared
                ],
                "shared": ["--" + f for f in shared_flags_for(verb)],
                "takes_apply": verb in APPLY_VERBS,
            }
    plugin_p = _subcommand(parser, "plugin")
    plugin_cmd = next(a for a in plugin_p._actions if a.dest == "plugin_command")
    plugin_groups = []
    for group in plugin_p._action_groups:
        if group.title:
            plugin_groups.append(
                {
                    "title": group.title,
                    "description": group.description or "",
                    "flags": [
                        flag_entry(a) for a in group._group_actions if a.dest != "help"
                    ],
                }
            )
    payload = {
        "tool": "cquarry",
        "version": VERSION,
        "usage": (
            "cquarry [--db DB] [--restrict SEARCH] MODE [mode flags]"
            " | cquarry run VERB [verb flags]"
        ),
        "topics": list(TOPICS),
        "groups": groups,
        "read_modes": read_mode_contracts(parser),
        "run": {
            "verbs": verbs,
            "apply_verbs": sorted(APPLY_VERBS),
        },
        "plugin": {
            "verbs": sorted(plugin_cmd.choices),
            "groups": plugin_groups,
            "verb_details": {
                verb: {
                    "flags": [
                        flag_entry(action)
                        for action in verb_parser._actions
                        if action.dest != "help"
                    ],
                }
                for verb, verb_parser in plugin_cmd.choices.items()
            },
        },
        "intake": {
            route: {
                "exits": exits,
                "flags": [
                    flag_entry(a)
                    for a in module.build_parser()._actions
                    if a.help != argparse.SUPPRESS and a.dest != "help"
                ],
            }
            for route, module, exits in COMMANDS
        },
        "topic_details": TOPIC_DETAILS,
        "help": "cquarry --help TOPIC | cquarry run --help VERB",
    }
    return json.dumps(payload, indent=1, sort_keys=True)


def render_topic(topic: str) -> str:
    parser = _parser()
    if topic == "read":
        return topic_read(parser)
    if topic == "write":
        return topic_write(parser)
    if topic == "set":
        return topic_set(parser)
    if topic == "run":
        return topic_run()
    if topic == "plugin":
        return topic_plugin()
    if topic == "intake":
        from cquarry_cli.intake.commands import COMMANDS

        lines = ["cquarry intake and integrity tools", ""]
        for route, module, _ in COMMANDS:
            lines.append(f"  {route:16} {module.build_parser().description}")
        lines.extend(("", "Run cquarry <command> --help for flags and exit codes."))
        return "\n".join(lines)
    if topic == "examples":
        return topic_examples()
    if topic == "all":
        return topic_all(parser)
    if topic == "json":
        return topic_json()
    if topic == "operations":
        from cquarry_cli.operations import describe

        return describe()
    raise ValueError(f"unknown topic {topic!r}")


def _unknown_topic(topic: str) -> str:
    return (
        f"ERROR: unknown help topic {topic!r}.\n"
        f"topics: {', '.join(TOPICS)}\n"
        "per-verb run pages: cquarry run --help VERB"
    )


def _unknown_verb(verb: str) -> str:
    return (
        f"ERROR: unknown run verb {verb!r}.\n"
        f"verbs: {', '.join(RUN_VERBS)}\n"
        "overview: cquarry run --help"
    )


def _walk_options(parser, argv: list[str]):
    """Yield the positions and values of recognized leading options."""
    index = 0
    while index < len(argv):
        if argv[index] in ("--help", "-h", "--"):
            return
        options = parser._parse_optional(argv[index])
        if options is None or len(options) != 1 or options[0][0] is None:
            return
        action, option, _, explicit = options[0]
        index += 1
        if explicit is not None:
            values = [explicit]
        else:
            values = []
            arity = action.nargs
            if isinstance(arity, int):
                # argparse takes fixed-arity values as they are, dashes
                # included (#500).
                values = argv[index : index + arity]
                index += len(values)
            else:
                while index < len(argv) and parser._parse_optional(argv[index]) is None:
                    if values and (arity is None or arity == "?"):
                        break
                    values.append(argv[index])
                    index += 1
        if explicit is None and (
            (arity is None and not values)
            or (isinstance(arity, int) and len(values) != arity)
            or (arity == "+" and not values)
        ):
            return
        yield index, action, option, values


def first_positional_index(parser, argv: list[str]) -> int | None:
    index = 0
    for index, *_ in _walk_options(parser, argv):
        pass
    if index < len(argv) and parser._parse_optional(argv[index]) is None:
        return index
    return None


def _help_option_index(parser, argv: list[str]) -> int | None:
    """The first -h/--help argparse reads as an option request (#316):
    never a value slot of a preceding option and never a token after the
    ``--`` terminator. The walk mirrors argparse's own consumption rules
    (fixed-arity options take their value slots raw, single- and
    variadic-value options stop at option-looking tokens, and a
    single-value option starved by one errors before help fires)."""
    i = 0
    n = len(argv)
    while i < n:
        tok = argv[i]
        if tok == "--":
            return None
        if tok in ("--help", "-h"):
            return i
        if not tok.startswith("-") or tok == "-":
            i += 1
            continue
        options = parser._parse_optional(tok)
        if options is None or len(options) != 1 or options[0][0] is None:
            # Unknown to THIS parser: it may belong to a subcommand tail
            # (run phase1 --manifest x --help), so skip it and keep
            # scanning rather than deciding for a parser we cannot see.
            i += 1
            continue
        action, _opt, _marker, explicit = options[0]
        i += 1
        if explicit is not None:
            continue  # --opt=value carries its value inline
        arity = action.nargs
        if isinstance(arity, int):
            i = min(i + arity, n)
        elif arity is None:
            # Exactly one value: starved by an option-looking token is
            # argparse's error ("expected one argument"), never help.
            if i < n and parser._parse_optional(argv[i]) is not None:
                return None
            if i < n:
                i += 1
        elif arity == "?":
            if i < n and parser._parse_optional(argv[i]) is None:
                i += 1
        else:  # "+" or "*": variadic values stop at option-looking tokens
            while i < n and parser._parse_optional(argv[i]) is None:
                i += 1
    return None


def handle_help(argv: list[str], *, parser=None) -> tuple[int, str] | None:
    """The pre-parse help intercept. Returns (exit code, text) when this
    request is help's to answer, None to fall through to argparse (bare
    --help/-h lands on the parser's custom overview action)."""
    if not ("--help" in argv or "-h" in argv):
        return None
    parser = parser or _parser()
    help_i = _help_option_index(parser, argv)
    if help_i is None:
        return None
    index = first_positional_index(parser, argv)
    command = argv[index] if index is not None else None
    subparsers = next(
        action for action in parser._actions if action.dest == "subcommand"
    )
    if command in subparsers.choices and command != "run":
        # Let argparse render command help and keep plugin argument tails intact.
        return None
    if command == "run":
        rest = argv[index + 1 :]
        hi = next((i for i, token in enumerate(rest) if token in ("--help", "-h")), -1)
        if hi >= 0:
            verb_index = first_positional_index(subparsers.choices["run"], rest[:hi])
            if verb_index is not None:
                if rest[verb_index] in RUN_VERBS:
                    return 0, paint(verb_page(rest[verb_index]))
                # #316: a named-but-unknown verb before --help is the
                # unknown-verb error, never the run overview.
                return 2, _unknown_verb(rest[verb_index])
            if hi + 1 < len(rest) and not rest[hi + 1].startswith("-"):
                candidate = rest[hi + 1]
                if candidate in RUN_VERBS:
                    return 0, paint(verb_page(candidate))
                return 2, _unknown_verb(candidate)
            return 0, paint(run_overview())
    if help_i + 1 < len(argv) and not argv[help_i + 1].startswith("-"):
        topic = argv[help_i + 1]
        if topic in TOPICS:
            text = render_topic(topic)
            if topic not in (
                "json",
                "operations",
            ):  # JSON must stay valid under FORCE_COLOR
                text = paint(text)
            return 0, text
        return 2, _unknown_topic(topic)
    return None
