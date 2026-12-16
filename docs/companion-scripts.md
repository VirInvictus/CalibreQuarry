# Intake commands and the 4.0 migration

CalibreQuarry installs the intake commands with the CLI. Run
`cquarry --help intake` for the list, or add `--help` to a command for its
flags and exit codes. The acquisition phases call the same tools.

## Retired script commands

| Old path | Installed command |
|----------|-------------------|
| `scripts/audit_drm.py` | `cquarry audit drm` |
| `scripts/check_pdf.py` | `cquarry check pdf` |
| `scripts/screen_duplicate.py` | `cquarry screen` |
| `scripts/reconcile_file_metadata.py` | `cquarry reconcile` |
| `scripts/validate_metadata.py` | `cquarry validate` |
| `scripts/extract_stamp_evidence.py` | `cquarry stamp evidence` |
| `scripts/stamp_epub.py` | `cquarry stamp epub` |
| `scripts/stamp_pdf.py` | `cquarry stamp pdf` |
| `scripts/drive_stamps.py` | `cquarry stamp drive` |


## Optional curation tools

The following tools ship as [cquarry-plugins](https://github.com/VirInvictus/cquarry-plugins).
Use `cquarry plugin list` to see your installed plugins. To install a
missing one, register the source with
`cquarry plugin add https://github.com/VirInvictus/cquarry-plugins --no-install`,
then run `cquarry plugin install NAME`. Use `cquarry plugin run NAME --help`
for that plugin's own arguments. Plugin writes require approval,
`--apply`, an out-of-library backup directory, and Calibre closed.

| Old path | Plugin name |
|----------|-------------|
| `scripts/fetch_library_codes.py` | `library_codes` |
| `scripts/compress_pdf.py` | `compress_pdf` |
| `scripts/audit_duplicates_content.py` | `content_duplicates` |
| `scripts/audit_isbns.py` | `audit_isbns` |
| `scripts/audit_cover_aspect.py` | `audit_cover_aspect` |
| `scripts/audit_truncation.py` | `audit_truncation` |
| `scripts/audit_conversion_overrides.py` | `conversion_overrides` |
| `scripts/comments_census.py` | `comments_census` |
| `scripts/spot_check.py` | `spot_check` |


The taxonomy template is now [docs/examples/taxonomy.example.json](examples/taxonomy.example.json).
The shared checkout-only helpers `db_util.py` and `version_guard.py` have
been retired. Existing library-code misses files can be kept as worklists.
The plugin keeps new misses in its per-library cache.

## Command reference

### `cquarry audit drm` flag DRM-locked files across every format (read-only)

Scans ebook files for DRM, which the metadata and structural audits never inspect. A DRM-locked file can pass `epubcheck`, report its page count, and even import, yet silently refuse to let its embedded metadata be rewritten (the case that prompted this tool was a PDF carrying a residual Adobe ADEPT `EBX_HANDLER` dictionary that `qpdf` and `pdfinfo` both called "not encrypted" while `exiftool` choked on it).

Detection is deliberately conservative: two benign things look like DRM to a crude check and are explicitly cleared.

- **font obfuscation**: an EPUB may carry `META-INF/encryption.xml` that scrambles only its embedded fonts (the IDPF or Adobe font-mangling algorithms). That is not DRM. Obfuscated fonts are sometimes named `fonts/00001.dat` with no font extension, so an entry is cleared when it uses a font-scrambling algorithm *or* targets a font resource.
- **permission flags**: a PDF may be "encrypted" with the Standard handler and an empty user password: it opens with no password and is only flagged against printing/copying. That is not a lock.

Detection per format: EPUB (an `encryption.xml` that encrypts content documents is DRM; a standalone `rights.xml` or `sinf.xml` with no content encryption is a residual marker from a freed book and is reported benign, since the content reads and embeds fine), PDF (a non-Standard security handler found by a streaming byte scan, so a residual/inactive dictionary is still caught because for PDF it still breaks metadata embedding; active Standard encryption is classed with `qpdf` into password-locked or permissions-only. When classification fails, including when qpdf is unavailable, the audit marks the file `UNVERIFIED`, exits 1, and phase 1 keeps the file out of the approved set), Kindle MOBI/AZW3 (the record-0 encryption-type field), DJVU (no DRM scheme, reported N/A). It opens `metadata.db` strictly `mode=ro`.

The PDF residue class splits on reachability since 3.96.4 (issue #71): a handler dictionary that no reference in the file reaches is the inert corpse of a past decryption or heal and reads `CLEAN` with the leftover named (a standing `DRM_RESIDUE` after a successful heal means the rewrite never ran on that file); a dictionary something still points at, or a bare signature no object wrapper explains, keeps `DRM_RESIDUE` and its heal advice.

```bash
cquarry audit drm                  # scan every file in the library (from the library dir)
cquarry audit drm ~/Downloads      # vet loose files before importing them
cquarry audit drm --csv drm.csv    # also write a CSV audit (id,status,kind,detail,path)
```

Exit codes: `0` clean (no DRM; font obfuscation and permission flags are not DRM), `1` DRM found or a scan error, `2` setup error.

### `cquarry check pdf` the PDF/DJVU battery (read-only)

The per-file battery behind `run phase1`: header, page count, `qpdf --check`
with real-vs-benign classification (a check that exceeds its 120 s budget
reports `timeout` with an advisory finding instead of crashing the
battery: environmental, re-check the file without contention), fonts,
text layer, images. Per-file report plus `--json FILE` for the machine
shape. Exit codes: 0 clean, 1 structural findings (the normal trouble
outcome, report still written), 2 a file it could not read at all.

The image pass reports `avg_dpi` (area-weighted) plus `image_px` (the
largest embedded image's long edge) and keeps `low_dpi` for genuinely
soft scans: a digital export places its page images at 1 px = 1 pt, so
the nominal density reads exactly 72.0 ppi regardless of real resolution,
and a file whose largest image reaches 2000 px on the long edge is named
`digital_scale` instead (advisory, like `low_dpi`; issue #73's 4K/Retina
2-up spreads measured 3112-3456 px). Since 3.96.3 the `run phase1`
manifest carries the findings list verbatim (kinds and details) with the
DPI context, not just a count.

### `cquarry screen` screen downloads for duplicates (read-only)

The one-pass duplicate screen the acquisition pathway uses: each file's
embedded metadata is read with Calibre's `ebook-meta`, matched against the
library (exact ISBN first, with the 10-form and its 13-form read as the
one edition they are, then classified normalized title + first author,
where a middle initial on one side no longer splits one author in two)
and within the batch, and printed as comparison columns. Beyond true
duplicates, the classifier surfaces advisory classes it never auto-
refuses: differing declared volume annotations as one multi-volume set
(`batch_volumes`), and colon-boundary title containment as related
candidates (`batch_related`, `related_hits`): the shape a series/store
prefix makes when it can either mask a duplicate or join two distinct
products, so the human judges. Junk seeds refuse nothing either: a
title that parses as a print pipeline's filesystem path or an author
that is a print-tool string, and any identical title+author seed
shared by three or more identifier-less files (print-shop template
spill), surface as related advisories naming their basis instead of
refusing distinct files (since 3.92.0). `--format json` emits the bare list of
per-file records the `run phase1` seam consumes (only records with
`library_hits`/`batch_duplicates` are duplicates; advisories ride into the
manifest's `checks`). Overlapping paths are screened once. Exit codes:
`0` clean, `1` candidates found, `2` setup error or incomplete metadata scan.
If a read fails or times out, the screen names that file on stderr and
reports the files it could read. Do not treat the partial report as a
clean batch. Report-only, always.

### `cquarry reconcile` sync DB metadata into book files (writes with `--apply`)

Calibre's `metadata.db` is where you curate titles, authors, series, tags, publishers, dates, identifiers, and blurbs; the copy embedded *inside* each EPUB/MOBI/AZW3/PDF/DJVU is what travels with the book when it leaves the library. Those drift apart whenever you edit metadata in Calibre without re-exporting the file. This script finds that drift and, with `--apply`, closes it. The flow is always database to file; it never reads file metadata back into the database.

It reads the database `mode=ro`, reads each file's embedded metadata with `ebook-meta` (EPUB/MOBI/AZW3), `exiftool` (PDF), or `djvused` (DJVU), and diffs a per-format set of fields so a format is never faulted for something it cannot carry (a PDF holds title/author/publisher/date, a DJVU only title/author, an EPUB the full record). Default is a dry-run report. `--apply` selects files with metadata drift and chooses a writer by format: `calibredb embed_metadata` for EPUB/MOBI/AZW3 (full record plus cover), `exiftool` for PDF (Info dict + XMP; calibredb is skipped for PDF because it silently leaves some PDFs unchanged, whereas exiftool wrote every PDF tested), and `djvused` for DJVU. Apply requires Calibre closed. Scanning requires `ebook-meta`, `exiftool`, and `djvused` on PATH. Apply also requires `calibredb`. After a Calibre embed, reconcile also normalizes and verifies sibling EPUBs for the same book. After an EPUB embed, one normalization pass updates the OPF to one canonical `dc:date` and identifier set and syncs the EPUB2 NCX's `dtb:uid` to the freshly embedded OPF identifier (calibre's writer updates the OPF slot and never the NCX, which used to leave every embedded EPUB failing epubcheck NCX-001). On an EPUB 3 package the identifier pass writes the EPUB 3 spellings (scheme-less elements whose values carry the scheme as a prefix (`urn:isbn:` for ISBN, `scheme:value` for the rest; the package slot holds the uuid bare), the forms calibre's reader parses back), because the embed-era `opf:scheme` attributes are illegal on EPUB 3 `dc:identifier` elements and EPUBCheck failed every reconciled EPUB 3 with RSC-005 (issue #78; verified live: the filed Bad Manners fixture goes from 4 RSC-005 errors to 0 and reads back its exact database set). A few PDFs carry a damaged cross-reference table that exiftool refuses to write; pass `--repair-pdf` to rebuild it in place with `qpdf --replace-input` and retry the embed only after confirming the page count. A failed check restores the original file. It is opt-in because it structurally rewrites the file.


Apply validates the backup destination before checking whether Calibre is closed, and backs up the database before writing. An AZW3 or MOBI file with only identifier or series drift is reported as format-limited and does not trigger an embed. Use `--backup-dir` to choose an out-of-library destination, or keep the default `$XDG_STATE_HOME/calibrequarry/backups` (`~/.local/state/calibrequarry/backups` when unset). After embedding, reconcile updates stored byte counts in one batch. To repair size drift from a prior pass, rerun apply with the same scope.

```bash
cquarry reconcile                 # dry-run report, ./metadata.db
cquarry reconcile --db ~/Calibre  # a library directory
cquarry reconcile --sample 50     # a random 50 books (quick look)
cquarry reconcile --id 6688,6690  # specific books
cquarry reconcile --format epub   # only EPUB files
cquarry reconcile --apply         # embed DB metadata into drifted files
```

Reading every file spawns a subprocess per file, so an unscoped run is slow (tens of minutes for thousands of books); scope it with `--sample` / `--id` / `--format` for a quick look. `--id` is repeatable since 3.96.4 (issue #75): the single-string argparse default silently dropped every earlier flag but the last, so `--id 12311 --id 12312` processed one book in silence; the comma-separated spelling still works. Sample output:

```
Reconciling /path/to/metadata.db  [5 book(s)]

DRIFT (5 file(s))
  #6688 [EPUB] Slumdog Deckbuilder
      differs: title, series, publisher, pubdate, tags, identifiers, comments
  #5061 [PDF] Rogue Trader: Core Rulebook
      differs: authors
  #2231 [DJVU] The B-Book: Assigning Programs to Meanings
      differs: title, authors

checked 5 file(s): 0 in sync, 5 drifted, 0 unreadable/missing.

Run again with --apply to embed the database metadata into the drifted files.
```

After the embed, every written EPUB's OPF and NCX are also parsed strictly: files the embed left unparseable (calibre's writer can emit unbound XML prefixes) are reported as SCARS rows and fail the run, with the exact scoped `bindery library ... --fix-unbound-prefix` follow-up command printed beneath the block, so the remediation never has to be remembered.

Exit codes: `0` no drift (or `--apply` finished cleanly), `1` drift found (dry run) or an apply/embed step failed, `2` setup error (no `metadata.db`, or a missing external tool).

### `cquarry validate` lint database integrity (read-only)

A linter for `metadata.db` with two layers. It is the database-side companion to `cquarry audit drm`, and it is strictly `mode=ro`.

**Integrity layer (always on, zero config).** Taxonomy-agnostic, schema-level problems the UI and `--audit` leave alone: books with no language, one ISBN attached to two books, placeholder (`0101-01-01`) or unparseable publication dates, junk identifier types (`url`, `uri`, `guid`, `isbn13`, ...), an ISBN-10 misfiled under `amazon`/`mobi-asin` (checksum-verified, so genuine ASINs are left alone), and custom-column link rows orphaned by deleted books. Safe to point at any library; needs no configuration.

**Opinionated layer (on when a taxonomy is loaded).** A `taxonomy.json` describes your tag tree, publisher consolidations, and identifier vocabulary, and these checks enforce it: every tag in use must be declared (`TAG_IN_SPEC`), alias publishers must be merged into their canonical (`PUBLISHER_NOT_CONSOLIDATED`), and fiction should not be PDF-only (`FORMAT_FICTION_PDF`). Loading a taxonomy also makes the identifier-type vocabulary authoritative (the `--strict` behavior turns on automatically). A ready-to-adapt template ships as **`docs/examples/taxonomy.example.json`** (three roots: `Fic` / `NonFic` / `Gaming`, with a deep, single-tag-per-book hierarchy; a branch is a valid tag on its own only when its `bare_allowed` is `true`). A fuller real-world reference in YAML, **`docs/taxonomy.example.yaml`**, is also included; it is the richer schema used by a separate library-side linter (the stdlib tools here read the JSON form).

Errors are bad data Calibre or tooling can trip on; warnings are hygiene.

```bash
cquarry validate                   # integrity checks on ./metadata.db
cquarry validate --db ~/Calibre    # a library directory
cquarry validate library/metadata.db
cquarry validate --strict          # also flag non-canonical identifier types
cquarry validate --quiet           # only problems; truncate long lists

# Opinionated mode: copy the template, edit it to match your tree, drop it
# beside your library (it is auto-detected), or pass it explicitly.
cp docs/examples/taxonomy.example.json taxonomy.json
cquarry validate --taxonomy taxonomy.json
cquarry validate --no-taxonomy     # force integrity-only
```

Sample output (opinionated mode):

```
Validating /path/to/metadata.db
Taxonomy: /path/to/taxonomy.json

ERRORS (2)
  NO_DUPLICATE_ISBN (1)
    ISBN 9780026581509 appears on books: 6352,6355
  TAG_IN_SPEC (1)
    tag 'Fic.Fantasy.Wierd' is not declared in the taxonomy

WARNINGS (2)
  FORMAT_FICTION_PDF (1)
    #5145 'Vermis I' (tag 'Fic.Fantasy.Weird') is PDF-only; fiction prefers EPUB
  PUBLISHER_NOT_CONSOLIDATED (1)
    publisher 'Tor' should be merged into 'Tor Books'

FAIL: 2 error(s), 2 warning(s).
```

A `taxonomy.json` next to the library or in the working directory is loaded automatically; `taxonomy.example.json` is a template and is never auto-loaded.

Exit codes: `0` clean (warnings do not fail), `1` one or more errors, `2` setup error (no `metadata.db`, or a bad taxonomy file).

### `cquarry stamp evidence` the stamp-research evidence feeder (read-only)

One JSON row per file for the phase-1 research pass (the feeder the
research briefs and slice files read): `file`/`path`/`fmt`, `seed` (the
raw `ebook-meta` display fields, ISBN/identifiers included), `opf_ids`,
`front` (first 4 EPUB spine documents or `pdftotext` pages 1-4; a PDF
window that carries no ISBN and no copyright evidence widens once to
pages 1-12, because print-scan copyright leaves sort at pages 5-10),
`isbn_snips` (copyright-page ISBN shapes), `copyright_snips` (edition
lines and LCCNs), `provenance` (the same seeder
phase 1 uses), and a per-file `error` that never stops the run. The OPF
manifest parses with ElementTree. On an ISBN miss the snippet scans also
read the last two unread EPUB spine documents or PDF pages. PDF tail
sampling requires `pdfinfo`. The capped `front` sample uses tail text
only when the front is blank. Known placeholder ISBN-10s are excluded
from `isbn_snips`. The OPF `<item>` attribute order cannot
matter (the 2026-10-14 href-first wave broke a hand-rolled regex copy 87
EPUBs deep, which is why this is a tool and not a snippet). The
thin-front census is the extraction's quality gate: rows whose front came
back under `--thin-chars` (default 200) are listed by name and the run
exits 1. Reads only: directory inputs list top-level files (a prior
phase's `_quarantine/` never sweeps in) and `--out` (required) is refused
inside any scanned directory. Exit codes: `0` clean extraction, `1`
thin-front rows to inspect, `2` usage error.

### `cquarry stamp epub` pre-stamp EPUB metadata for clean imports (writes with `--apply`)

The EPUB sibling of `cquarry stamp pdf`: one `ebook-meta` write puts
Title/Author/Publisher and the ISBN into the OPF (Calibre rewrites it in
place and REPLACES any existing isbn identifier, which is how a wrong
embedded ISBN gets corrected). The `--isbn` checksum gate, the out-of-tree
`--backup-dir` requirement, and the dry-run default all match stamp_pdf.
Verification differs because EPUB differs: title/authors/publisher are
read back through `ebook-meta`, while the ISBN is verified from the OPF's
`dc:identifier` elements under value equality, so every producer spelling
verifies and a file that already carried the right ISBN stays untouched.
A failed stamp stops the batch with the remainder named; `--json FILE`
records every target exactly once.

### `cquarry stamp pdf` pre-stamp PDF metadata for clean imports (writes with `--apply`)

Obscure PDFs (TTRPG modules, scans, indie releases) often carry no embedded
metadata, so Calibre imports the FILENAME as the title. This tool stamps
Title/Author/Publisher (and ISBN via keywords, so phase 2's metadata
download can match) before import; an `--isbn` failing its check digit is
refused outright, in dry-run and apply alike. It verifies with Calibre's own
`ebook-meta` and prints `STAMP_FAILED` rather than fighting a stubborn XMP
store. Dry-run by default; `--apply` requires `--backup-dir` OUTSIDE the
library tree and backs up every original first. The phase-1 skill owns the
research rules: never stamp from the filename or from memory, and prefer
no ISBN over a wrong one.

### `cquarry stamp drive`

Pass the researched stamps JSON map and the target directory. The driver
checks that the map covers the directory before stamping. It previews by
default, calls the EPUB or PDF stamp command for each file, and writes the
results beside the map unless you give `--results`. Apply requires
`--backup-dir` outside the target directory.

```bash
cquarry stamp drive stamps.json ~/Downloads
```
