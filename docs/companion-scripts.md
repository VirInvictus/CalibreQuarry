# Intake commands

CalibreQuarry installs the intake commands with the CLI. Run
`cquarry --help intake` for the list, or add `--help` to a command for its
flags and exit codes. The acquisition phases call the same tools.

These commands check and prepare files. To take a batch from download to
library, see [Review downloads before importing](library-maintenance.md#review-downloads-before-importing).
If a script of yours still calls `scripts/*.py`, see
[Commands that moved in 4.0](#commands-that-moved-in-40).

## Command reference

### `cquarry audit drm`: flag DRM-locked files across every format (read-only)

Scans library formats or loose ebook files for DRM. EPUB content encryption
and Kindle MOBI/AZW3 encryption are reported as locks. EPUB font
obfuscation and PDF permission flags on files that open without a password
are treated as benign. DJVU is reported as outside the DRM check.

For PDFs, `qpdf` distinguishes password locks from permission flags. An
active encryption dictionary that qpdf cannot classify, including when
qpdf is unavailable, is reported as `UNVERIFIED`. The audit exits 1 and
phase 1 keeps the file out of the approved set. A PDF may also carry a
security handler left by a previous decryption. The audit reports
`DRM_RESIDUE` if that handler remains referenced or cannot be resolved.
An unreferenced handler is reported as `CLEAN` with a note.

```bash
cquarry audit drm                  # scan every file in the library (from the library dir)
cquarry audit drm ~/Downloads      # vet loose files before importing them
cquarry audit drm --csv drm.csv    # also write a CSV audit (id,status,kind,detail,path)
```

Exit codes: `0` clean (no DRM; font obfuscation and permission flags are not DRM), `1` DRM found or a scan error, `2` setup error.

### `cquarry check pdf`: the PDF/DJVU battery (read-only)

The per-file battery behind `run phase1`: header, page count, `qpdf --check`
with real-vs-benign classification (a check that exceeds its 120 s budget
reports `timeout` with an advisory finding instead of crashing the
battery: environmental, re-check the file without contention), fonts,
text layer, images. Per-file report plus `--json FILE` for the machine
shape. Exit codes: 0 clean, 1 structural findings (the normal trouble
outcome, report still written), 2 a file it could not read at all.

The image pass reports area-weighted `avg_dpi` and the largest embedded
image's long edge as `image_px`. A large digital export at 72 DPI can
surface as the `digital_scale` advisory. Small images at low DPI surface
as `low_dpi`. Phase 1 records the findings and the measurements in the
manifest.

### `cquarry check pdf-pair`: compare two copies of a PDF (read-only)

`check pdf` judges one file. This command answers a different question:
does a stamped, repaired or compressed PDF still hold the pages of the
file it came from?

```bash
cquarry check pdf-pair original.pdf stamped.pdf
cquarry check pdf-pair original.pdf stamped.pdf --json receipt.json
cquarry check pdf-pair scan.pdf new-cover.pdf --expect-changed 1
```

It compares four things:

- **Page objects**, through `qpdf`: contents, resources, page boxes and
  annotations. Rebuilding the file or recompressing its Flate streams isn't
  a difference. Any other recompression is, because the command can't show
  that the pixels survived.
- **Document entries**: bookmarks, forms, page labels and the rest of the
  catalog.
- **Text** on every page, through `pdftotext`.
- **Rendered pages**, through `pdftoppm`. The default renders up to 12 pages
  spread through the file, plus every changed page, at 40 dpi. Use
  `--raster all`, `--raster none` or `--dpi` to change that.

Each `qpdf`, `pdftotext` and `pdftoppm` run may take 600 seconds; `--timeout`
changes the limit. `--quiet` prints only the result line.

The title, author and other metadata are listed on their own line and don't
count as a difference. Pages you replaced on purpose go in
`--expect-changed`.

| Result | Meaning | Exit |
|--------|---------|------|
| `identical` | The files are the same, byte for byte. | 0 |
| `preserved` | Every page and document entry matches, apart from pages you expected to change. | 0 |
| `changed` | Something differs. The report names the pages and what changed on them. | 1 |
| `unproven` | Nothing differed, but the page objects couldn't be compared: `qpdf` is missing or timed out, or the file needs a password. | 1 |

Exit 2 means an input can't be used: a missing file, a file that isn't a
PDF, or one that changed during the comparison. A symbolic link stands for
the file it points to. Lines that start with
"Not covered" name anything the comparison skipped. A low-resolution render
that matches is supporting evidence, never proof on its own. Reading the
page objects needs free temporary space of about 1.25 times the file's size.

### Stage download folders

`cquarry stage` turns one or more download folders into a dated batch of
checked copies, so later steps never work on a half-finished or changed file.
Your downloads stay where they are until you archive them.

```bash
cquarry stage plan ~/Downloads ~/Desktop --workspace ~/intake --output plan.json
cquarry stage apply plan.json
cquarry run phase1 --staged ~/intake/2026-12-27-intake/receipt.json --db "$db"
cquarry stage archive ~/intake/2026-12-27-intake/receipt.json --apply
```

`stage plan` reads only. It searches the folders and their subfolders for
EPUB, PDF, MOBI, AZW3 and DjVu files and lists each one with its size and
SHA-256. It skips folders named `_quarantine`, `_stamp_backups` or
`completed`, and takes the same `--exclude-dir` and `--exclude` as phase 1.
The workspace must be outside the folders it searches. The command exits 1
when it holds a file, for one of these reasons:

| Reason | Meaning |
| --- | --- |
| `partial` | It has a download program's temporary name, such as `.part` or `.crdownload`, or sits beside one. |
| `active` | A program has it open for writing, or it changed in the last 30 seconds (`--settle`). Open files are only detected on Linux. |
| `empty`, `incomplete` | It has no content, or it is an EPUB whose ZIP directory is missing. |
| `symlink` | It is a symbolic link. Links aren't followed. |
| `unreadable`, `name` | It can't be read, or its name isn't valid UTF-8. |

A file that is staged but looks odd, such as a PDF without an end marker, gets
a warning. Files with the same name are numbered: `Book.epub`,
`Book (2).epub`. Files with the same content are all staged and pointed out,
unless you add `--skip-identical`.

`stage apply` copies the files in the plan, and only if their content still
matches it. It exits 1 if a file failed. Run it again to continue after an
interruption. `--relocate` also moves the originals, as `stage archive` does.

The batch folder holds `files/` with the copies and `receipt.json`, which maps
each copy to its original. `run phase1`, `stamp intake` and `stamp drive`
accept that receipt with `--staged` and record the files they change. If you
edit a file yourself, run `cquarry stage check RECEIPT --accept` afterwards.
Use it too when a stamping or lossy-repair run failed partway.

`stage archive` previews by default. With `--apply` it moves each original to
`originals/` in the batch after checking that it hasn't changed. Add
`--manifest FILE` to move only the books that phase 2 imported.

### `cquarry screen`: screen downloads for duplicates (read-only)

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
refusing distinct files. `--format json` emits the bare list of
per-file records the `run phase1` seam consumes (only records with
`library_hits`/`batch_duplicates` are duplicates; advisories ride into the
manifest's `checks`). Overlapping paths are screened once. Exit codes:
`0` clean, `1` candidates found, `2` setup error or incomplete metadata scan.
If a read fails or times out, the screen names that file on stderr and
reports the files it could read. Do not treat the partial report as a
clean batch. Report-only, always.

### `cquarry reconcile`: sync DB metadata into book files (writes with `--apply`)

Reconcile compares library metadata with the metadata inside each book
file. The default run reports drift. `--apply` copies actionable changes
from the database into the files. The comparison checks only the fields
each format supports.

Reconcile reads EPUB, MOBI, and AZW3 with `ebook-meta`, PDF with
`exiftool`, and DJVU with `djvused`. Apply also needs `calibredb` and a
closed Calibre. When a MOBI or AZW3 file has drifted, reconcile also
updates the same book's EPUB. It normalizes EPUB dates, identifiers, and
EPUB2 NCX UIDs, and writes the identifier syntax appropriate to the EPUB
version.

The tools edit copies in the backup directory, not your library. Reconcile
compares each finished copy with its original and replaces the library file
only when the text, images, contents and reading order are unchanged. A copy
that fails is reported as `held` or `failed`, and your file stays as it was.
PDFs need `qpdf` and poppler for this comparison. If the library's
`cover.jpg` is smaller than the cover inside the file, the file keeps its own.

`File receipt:` names a `receipt.json` in the backup directory. The originals
of replaced files are next to it, in folders named after the book ids. To undo
a change, put one back with `cquarry --add-format-file ID FORMAT FILE
--replace-format`. Delete the
folder once you no longer need it.

Use `--repair-pdf` to rebuild a damaged cross-reference table with qpdf
before retrying the embed. If the rebuild fails or changes the page
count, the library file is left alone.

Apply validates the backup destination before checking whether Calibre
is closed and backs up the database before writing. Use `--backup-dir`
or the default `$XDG_STATE_HOME/calibrequarry/backups`
(`~/.local/state/calibrequarry/backups` when unset). AZW3 and MOBI
identifier-only or series-only drift is reported as format-limited and
does not trigger an embed. Reconcile updates stored byte counts after
embedding. Rerun apply with the same scope to correct stored size drift
left by an earlier pass.

```bash
cquarry reconcile                 # dry-run report, ./metadata.db
cquarry reconcile --db ~/Calibre  # a library directory
cquarry reconcile --sample 50     # a random 50 books (quick look)
cquarry reconcile --id 6688,6690  # specific books
cquarry reconcile --format epub   # only EPUB files
cquarry reconcile --apply         # embed DB metadata into drifted files
```

A full scan starts a metadata tool for every file. For a quick look, use `--sample`, `--id`, or `--format`. `--sample` accepts `--seed N` (default 20260607) for a reproducible draw: the same seed and library produce the same book set. Select several IDs with `--id 6688,6690` or with repeated flags. Sample output:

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

[...]

Run again with --apply to embed the database metadata into the drifted files.
```

The part left out names each file that `--apply` would edit a copy of, their
total size, and what else changes in the library when a file is replaced.

After the embed, every written EPUB's OPF and NCX are also parsed strictly: files the embed left unparseable (calibre's writer can emit unbound XML prefixes) are reported as SCARS rows and fail the run, with the exact scoped `bindery library ... --fix-unbound-prefix` follow-up command printed beneath the block, so the remediation never has to be remembered.

Existing scripts can still pass the deprecated `reconcile --force` flag.
It prints a warning and has no effect on the write checks.

Exit codes: `0` no drift (or `--apply` finished cleanly), `1` drift found (dry run) or an apply/embed step failed, `2` setup error (no `metadata.db`, or a missing external tool).

### `cquarry validate`: lint database integrity (read-only)

A linter for `metadata.db` with two layers. It is the database-side companion to `cquarry audit drm`, and it is strictly `mode=ro`.

**Integrity layer (always on, zero config).** Taxonomy-agnostic, schema-level problems the UI and `--audit` leave alone: books with no language, one ISBN attached to two books, placeholder (`0101-01-01`) or unparseable publication dates, junk identifier types (`url`, `uri`, `guid`, `isbn13`, ...), an ISBN-10 misfiled under `amazon`/`mobi-asin` (checksum-verified, so genuine ASINs are left alone), and custom-column link rows orphaned by deleted books. Safe to point at any library; needs no configuration.

**Opinionated layer (on when a taxonomy is loaded).** A `taxonomy.json` describes your tag tree, publisher consolidations, and identifier vocabulary, and these checks enforce it: every tag in use must be declared (`TAG_IN_SPEC`), alias publishers must be merged into their canonical (`PUBLISHER_NOT_CONSOLIDATED`), and fiction should not be PDF-only (`FORMAT_FICTION_PDF`). Loading a taxonomy also makes the identifier-type vocabulary authoritative (the `--strict` behavior turns on automatically). A ready-to-adapt template ships as [`docs/examples/taxonomy.example.json`](examples/taxonomy.example.json) (three roots: `Fic` / `NonFic` / `Gaming`, with a deep, single-tag-per-book hierarchy; a branch is a valid tag on its own only when its `bare_allowed` is `true`).

Errors are bad data Calibre or tooling can trip on; warnings are hygiene.

```bash
cquarry validate                   # integrity checks on ./metadata.db
cquarry validate --db ~/Calibre    # a library directory
cquarry validate library/metadata.db
cquarry validate --strict          # also flag non-canonical identifier types
cquarry validate --quiet           # only problems; truncate long lists in text
cquarry validate --format json --suggest --output reports/validation.json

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

JSON output carries the paths in `db` and `taxonomy` (null when skipped),
the `errors` and `warnings` arrays, and the Boolean `passed`. JSON includes
all findings even with `--quiet`. Findings carry a stable `code` and a
`message`. With `--suggest`, actionable findings also carry a shell-quoted
`suggestion`. Review any command before running it. Publisher renames apply
immediately when run. You can use `--health --suggest` for dry-run previews
for size drift, OPF sync and missing covers.

`--output` writes text or JSON through the guarded report path. Exit codes
are `0` for clean results or warnings, `1` for one or more errors, and `2`
for setup errors.

### `cquarry stamp evidence`: the stamp-research evidence feeder (read-only)

Write a JSON list with one row per ebook. Each row records embedded
metadata, publication and ISBN snippets, a provenance hint, and any
read error. ISBN snippets accept typographic dashes and spaces and use ASCII separators
in the report. The surrounding excerpt keeps the original text.

`labeled_isbns` keeps each printed label next to its ISBN spelling in
`{label, raw}` entries in scan order. It recognizes labels such as
`ISBN`, `eISBN`, `E-book ISBN`, and `EPub Edition`, including edition
lines with a copyright date before the ISBN. Format-prefixed labels
(`EPUB ISBN`, `Print ISBN`, `Electronic ISBN`, `Hardcover ISBN`,
`Paperback ISBN`, `Trade Paperback ISBN`, `Kindle ISBN`) keep their
format word, and parenthetical qualifiers (`ISBN (EPUB)`, `ISBN (13)`,
`ISBN (pbk.)`) stay inside the label (issue #322). The same value can
appear under different labels. An empty list means the scanned text had
no matching labeled ISBN. Review the candidates before stamping.

The evidence comes from the first four EPUB spine documents
or PDF pages. The PDF search widens to pages 1 through 12 when the first
pass finds neither an ISBN nor copyright evidence. If the search still
finds no ISBN, it samples the last two unread EPUB spine documents or PDF
pages. PDF tail sampling uses `pdfinfo`, and the front sample uses tail
text only if the front is blank.

```bash
cquarry stamp evidence ./incoming --out ./stamp-evidence.json
```

Directory inputs scan only top-level files. `--out` is required and must be
outside the scanned directories and distinct from the scanned files. A
short front sample is flagged for review (`--thin-chars` defaults to 200).
Exit codes are `0` report written, `1` thin evidence to inspect, and `2`
setup error.

Add `--copyright-doc` to also read every EPUB spine document whose file
name says copyright (`copy` or `crt`). The row then lists those documents
in `copyright_docs`, which spares the manual probe rounds a mid-archive
copyright page otherwise costs. When the scans still come back empty, one
widen arm reads EPUB spine documents whose file name carries a
split-numbered fragment (a `dummy_split_NNN` conversion artifact that can
carry the copyright page's ISBN block while sitting outside every named
window) and lists them in the row's `split_docs`.

If an EPUB still has no evidence, the scan checks the text of every unread
spine document, then the archive's other HTML files, for a page that reads
like a copyright page, whatever its file name. Those pages are listed in
`copyright_scan_docs`. A PDF with no evidence reads its last six pages.
`front_alts` lists the alt text of images in an EPUB's front documents,
which is often the only text on a title page set as an image.

### `cquarry stamp epub`: pre-stamp EPUB metadata for clean imports (writes with `--apply`)

Preview title, author, publisher, and ISBN changes before importing. Add
`--apply` with `--backup-dir` outside the input directory to write the
metadata. Repeat `--author` for each author. The tool joins the names with
` & `. An ISBN must pass its checksum. Supplying it replaces any existing
EPUB ISBN.

```bash
cquarry stamp epub ./incoming/book.epub --title 'Example Title' \
  --author 'First Writer' --author 'Second Writer'
cquarry stamp epub ./incoming/book.epub --title 'Example Title' \
  --author 'First Writer' --author 'Second Writer' \
  --apply --backup-dir ./stamp-backups
```

The stamper reads back a staged copy through `ebook-meta` and checks the
ISBN in the EPUB's OPF before replacing the original. EPUBs with protection
metadata, ambiguous archives, or unsupported archive layouts are held.
A failed or held stamp stops the batch and names the remaining files.
Use `--json FILE` for one result per input, with a reason code for an archive hold.

### `cquarry stamp pdf`: pre-stamp PDF metadata for clean imports (writes with `--apply`)

Preview title, authors, publisher, and an optional ISBN before importing.
Use repeatable `--author` flags to store names joined by ` & `. The tool
uses the ISBN in the PDF keywords and validates its checksum even on a dry
run. Leave the ISBN out when the edition's number is uncertain.

```bash
cquarry stamp pdf ./incoming/book.pdf --title 'Example Title' \
  --author 'First Writer' --author 'Second Writer'
cquarry stamp pdf ./incoming/book.pdf --title 'Example Title' \
  --author 'First Writer' --author 'Second Writer' \
  --apply --backup-dir ./stamp-backups
```

Apply backs up the originals outside the input directory first. The tool
verifies the write. If that fails, it reports `STAMP_FAILED` and puts the
original back.

### `cquarry stamp drive`

Pass the researched stamps JSON map and the target directory. The driver
checks that the map covers the directory, and that no value is blank or an
invalid ISBN, before it stamps anything. It previews by
default, calls the EPUB or PDF stamp command for each file, and writes the
results beside the map unless you give `--results`. Apply requires
`--backup-dir` outside the target directory.

```bash
cquarry stamp drive stamps.json ~/Downloads
```

`--results` writes one envelope, not a per-file status map:

| Key | Shape |
| --- | --- |
| `stamps_file`, `target_dir`, `backup_dir` | The run's inputs; `backup_dir` is `null` without `--backup-dir`. |
| `apply` | `true` when the run wrote, `false` for the preview. |
| `format_filter` | The `--format` value, or `null`. |
| `loaded` | How many entries the driver planned from the stamps map (after `--discard`), before any skip. |
| `done` | File names whose stamp command exited 0 (in a preview, its dry run). |
| `failed` | Objects of `{file, detail}`. |
| `skipped` | Objects of `{file, reason}`. |

Count each list with jq: `.done | length`, `.failed | length`, and
`.skipped | length`. There is no status object to look a file up in.

### `cquarry stamp intake`

Pass `--staged RECEIPT` instead of `DIR` to stamp a
[staged batch](#stage-download-folders). `stamp drive` accepts it too.

Use this before screening new arrivals. It previews embedded title and
author stamps for EPUBs and PDFs in the top level of `DIR`. It uses
`ebook-meta` and checks the actual embedded fields with the EPUB package
metadata or ExifTool for PDFs. Empty or placeholder fields stay untouched.
Publisher and publication date are left for the later research pass.

```bash
cquarry stamp intake ./incoming --results ./intake-preview.json
cquarry stamp intake ./incoming --apply --backup-dir ./originals --results ./intake-apply.json
```

For EPUBs, candidate ISBNs come from package identifiers with valid
check digits. ISBN-13 values must begin with 978 or 979. If ISBN-10
and ISBN-13 describe the same edition, the ISBN-13 spelling wins.
If the file carries distinct valid editions, the command omits the
ISBN stamp and reports the ambiguity.

The driver rechecks that the plan covers the directory before stamping.
It reports unsupported formats, symbolic links and files without usable
seeds as skips. A file changed since its metadata was read fails its row.
Apply backs up each original outside the input directory and uses the
existing per-file verification. Preview and apply both write a results
ledger outside the input directory. The default is
`DIR-stamp-results.json` beside the input directory. It uses the table
above with `stamps_file: null` and adds `findings` objects with `file`
and `detail` for omitted ambiguous ISBNs.

## Commands that moved in 4.0

Before 4.0 these tools were scripts in a checkout of the repository.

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

The shared checkout-only helpers `db_util.py` and `version_guard.py` have
been retired. Existing library-code misses files can be kept as worklists.
The `library_codes` plugin keeps new misses in its per-library cache.

### Optional curation tools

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
