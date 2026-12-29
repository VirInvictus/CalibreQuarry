# CalibreQuarry Application Specification

**Version:** 5.25.0
**Language:** Python 3.14+  
**Dependencies:** `cquarry` (>= 3.12.0), `vir-tui` (>= 2.10.0), `tqdm` (stdlib sqlite3, json, csv, argparse, re, unicodedata, datetime)
**License:** MIT

---

## 1. Mission Statement

CalibreQuarry is a CLI toolkit for Calibre users who treat their libraries as curated collections. It reads `metadata.db` directly in read-only mode, bypassing the overhead of `calibredb`, JSON intermediaries, or external library dependencies.

Design philosophy: **replace every `calibredb list | jq | awk` pipeline with a single command.** The script resolves Calibre's **Virtual Library** (Wing) search expressions natively, ensuring existing library definitions work without re-encoding.

---

## 2. Architecture

### 2.1 Decoupled Shared Library Architecture
The CLI/TUI frontend is decoupled from the database and search logic: 

**`cquarry` (External Dependency)**: The core database connection, schema mapping, Calibre lock handling (snapshots), and the search grammar AST parser are provided by the `cquarry` standalone package.

The floor is `cquarry >= 3.12.0`. A test pins the floor against `pyproject.toml`.
The frontend uses `normalize_rating()` to convert catalogue ratings to stars.
Search, facets, LibraryThing export with a search, and `--restrict` compile
expressions before evaluating book rows. A restricted search evaluates over
the IDs in that view.


- **2.1.1**: cover audits report dimensions from valid JPEG headers and
  skip malformed headers whose dimensions cannot be read (#180).

- **2.1.0**: search result sorting accepts `+` for ascending and `-` for
  descending on each field. Unprefixed fields use the direction selected
  by `--desc`. The 2.x engine also canonicalizes exact language searches,
  treats explicit identifier matches for `true` and `false` as literal
  values, and compares existing language links in Calibre display order
  when deciding whether a write changes them (#168).

- **1.34.1–1.34.3**: atomic SQLite backups, isolated setter rollbacks, safer
  trash restore and extra-file operations, transactional path repair, and
  original-format preservation on filesystems without hard links. Pre-write
  backups use `CalibreDB.backup_to` after reserving a unique destination.
  The whole-library rename call also works on cquarry 2.0.0.
- **2.15.0**: the opt-in notes sidecar writer (`cquarry.writenotes`, issue #113 seam 3; the 4.21.0 record). **2.16.0**: `WritableCalibreDB.book_dir_path`, shipped unconsumed here (the 4.21.0 record). The annotations surfaces the 4.22.0 wave renders predate this window (1.31.0's portable annotations FTS search and read-only entity notes).
- **2.17.0-2.18.0** (issues #282/#283): `list_books()` text sort keys fold case/accent and sort blank builtin values last (ordering changes for mixed-case libraries; `picker.py`/`modes/export.py`/`restrict.py` ride it); `tag_rollup_ids()`/`tags_to_tree()` keep empty-level values as one opaque node; `genre_distribution()` returns `GenreDistribution` (`.untagged`/`.total`, the library's tags separator, no literal-`untagged` overwrite; 2.17.2 with the rest of cquarry's audit sweep) and this frontend renders all of it; `detect_series_gap_runs()` gives the compact missing-index runs this frontend now displays (2.17.2; the list form stays capped); `strip_html()` keeps literal `<` text (2.17.2; the BibTeX writer escapes the angle brackets); `restore_database()` scans at every depth and skips sidecars whose OPF Calibre id disagrees with the folder suffix; `backup_to()` gained `leash=` and raises under a held lock; the export planner resolves any `#` reference; `annotation_search_count()` takes the row search's scope keywords (2.18.0; the restricted view's count override); trash verbs refuse symlinked roots and restore skips unresolvable files.
- **3.0.0** (#228): `genre_distribution()` no longer writes the legacy
  synthetic `"untagged"` key; the mapping holds only real tag paths and
  the no-tags share stays on `.untagged`. The genre report drops its
  migration-window filter (#421).
- **3.5.0** (#459): the recovery journal also covers covers, book folder
  moves, trash, added books and sidecar OPFs. File work left over after a
  commit is finished by `run recover --apply`.
- **3.12.0** (#389 engine): `cquarry.versionrepo` lands the opt-in version
  repository this frontend drives through `run versions` (masters, reading
  copies, candidates, dry-run retention, restore into new copies).
- **3.6.0** (#469): the recovery types are public (`RecoveryPendingError`
  from `cquarry.write`/`cquarry.recovery`; the preflight import moves off
  the private module). **3.4.0** (#460): `cquarry.preservation` lands the
  receipt contract this frontend records from `run phase2`, `run flush`
  and `run recover --apply` behind `--preservation-store`.
- **3.3.0-3.4.0** (#386): file replacements, moves and removals write a
  recovery journal first. A pending journal refuses later writes to that
  book with `RecoveryPendingError`; `run recover` lists and settles it.
- **1.34.0**: transactional book-path repair through `WritableCalibreDB.update_path`.
- **1.33.0**: gated replacement of verified files through `WritableCalibreDB.replace_format_file`.
- **1.32.0**: issue #35 deepening completion and #36 mixin decomposition (CalibreQuarry #111). Composite custom columns wire into `custom_locations()` and evaluate lazily per book for `#label:query` and bare-term `all:` sweeps; `WritableCalibreDB.add_book(..., apply_defaults=True)` honors `preferences.new_book_tags` and editable non-composite custom-column `display.default_value` (phase 2's immediate `clear_tags` clears auto-applied tags while non-tag defaults land before `#source`/`#audience`); `_ascii_filename` applies NFKD diacritic decomposition before ASCII encoding (`Le Carré` becomes `Le Carre`); `helpers.title_sort()` uses Calibre's per-language article table and library preferences on read and write; author-like custom columns (`display.is_names`) split on `&` and compute author-sort keys; `get_annotations(..., sort_by_cfi=False)` and `export_annotations_markdown()` add reading-order CFI sorting and Markdown export; `get_categories()` gains `sort='name'|'popularity'|'rating'` and hierarchy-aware `.` -> `\t` sorting; and `db.py`/`write.py` decompose into private mixins with unchanged public imports. Pinned by `TestCquarry132Seam` (version-gated at 1.32.0).

- **1.29.6-1.31.0**: the 2026-12-01 six-release day (#107 named 1.29.7; the wave continued through 1.31.0 the same day and the bump adopts the day's head). Search fidelity (1.29.6, cquarry #30/#32/#33): quoted operands bind to their match-kind/relational/count operator prefixes keeping the operator (`title:~"Foo Bar"`, `tags:=."Sci Fi"`, `pubdate:>"2020-01-01"` parse as single queries), integer locations compare as exact Python ints (`id:=9007199254740993` no longer matches the adjacent id above 2^53), absolute date overflow raises `ParseException`, and empty stored VL/saved-search expressions follow upstream's shapes; pinned by `TestQuotedOperatorSearch` (version-gated at 1.29.6). Batch commit integrity (1.29.7, cquarry #24/#28): a rejected outer `batch()` commit compensates like a failed pass (rollback + queue drop + directory compensation, no stranded format files, no dead pass publishable through the writer exit) and a savepoint rollback discards its setter's queued fs ops; the named impact was this repo's phase-2 import, and the regression contract is the existing phase-2 suite. Write-side file safety (1.29.8): the relayout preserves a same-stem occupant beside the book instead of deleting it, a same-size `set_format` still queues the FTS/pages/OPF follow-ups (the polish/flush class named verbatim in its notes; the identical-row `False` return keeps its meaning), and bulk imports build their duplicate-candidate map once per writer. Read parity and the snapshot raw-fallback removal (1.29.9): highlights read their real `highlighted_text` key, custom highlight styles survive, `book_storage` caps at upstream's code-unit arithmetic, the bare-term sweep reaches every custom column, and a lock past the snapshot leash raises an actionable `OperationalError` instead of serving a mixed uncommitted copy. The scale wave (1.30.0): integrity's N+1 queries gone, search regex compile-once with the ASCII fold fast path, `color()` honors `NO_COLOR`, series-gap and facet-count bounds. The deepening wave (1.31.0): `refresh_format_sizes`/`has_format` (the size sync lives on the write module per the read-only constraint), portable annotations FTS search, read-only entity notes over the `.calnotes/notes.db` sidecar, the restricted `conversion_options_payload` unpickler, `__class__`-tagged preference revival, VL-scoped renames, the housekeeping trio (`tags_older_than`, `find_identical_books`, `get_plugin_data_for_book`), and the minimal read-only composite evaluator (spec §7's blanket GPM decline moved to a SCOPED commitment upstream). The stored-size repair here consumes 1.29.8's `set_format` semantics (#102 part 3, `TestRefreshFormatSizeAction`).
- **1.29.5**: the read/write/batch fix wave from cquarry's own issue-sweep audit (#16-#23, the #52/#49/#42/#35/#14 precedent), adopted as one floor jump because none of the three releases required code here. Read side (1.29.3): piped-stored comma authors answer on every read surface (`authors:="Last, First"` search, `get_categories` nodes, facet counts, link-map keys, `find_candidate_duplicates`, `get_entity_book_ids`, `precedent_tags`) while the hydrated rows stay raw piped, so existing `unpipe_author` display sites are unaffected; derived `#<series>_index` cache fixes (a real `<label>_index` column no longer gets clobbered, and index searches stop re-running a full-table JOIN per book); three N+1 loops removed (`get_custom_columns` cached, comments bulk-loaded; `get_book(include_comments=True)` and `get_book_dossier` comment reads stay lazy per book); and `get_all_link_maps_for_book` returns per-value links (the one observable return-shape change, zero call sites here, recorded for completeness). Write side (1.29.4): trash restores stop promoting editors/translators to authors (namespaced `opf:role` now parsed); entity resolution is exact-spelling first (no more `IntegrityError` on tables holding legacy case-variant rows); author re-cases store the piped create shape. Batch semantics (1.29.5 proper): one causal-ordered FIFO queue for deferred filesystem work (covers no longer land in ghost directories; trashed books no longer strand on disk) and per-setter SAVEPOINTs inside `batch()` -- a caught setter failure commits nothing partial while the rest of the pass still commits. The adoption here is the floor plus the pins (`TestPipedAuthorReadSurfaces`, version-gated: the quoted `authors:=` search shape, the raw-piped hydration the `unpipe_author` display sites ride, and the `precedent_tags` call the run tier makes through its own wrapper answering on both spellings).
- **1.29.1**: the author_sort flip assembly matches upstream verbatim (cquarry issue #11, this repo's own live report: the 1.26 port comma-joined every flipped token, so the phase-2 import stored `Kemp, Paul, S.` where Calibre writes `Kemp, Paul S.`, and suffixes landed as `Egremont, Carlton, III`; two-token names never diverged, which is why the suite and the live library missed it). Every phase-2 import creating a three-or-more-token author through `add_book`/`set_authors` gets Calibre-shaped row sorts and book-level `author_sort` from 1.29.1 on; the adoption here is the floor plus the pin (`TestImportAuthorSortFlipParity`: the Kemp shape and the trailing-suffix shape at the seam the verb rides, both `authors.sort` and the book's `author_sort` asserted together). Rows written by 1.26-1.29.0 keep the broken sorts (author-row reuse stores the row's sort verbatim by design); the repair is one `set_author_sort_name(display_name, proper_sort)` call per affected row.
- **1.29.2**: three audit-wave fixes the write wrappers consume (the #52/#49/#42/#35/#14 precedent): `set_series`/`set_publisher` clear on an empty or whitespace-only name (the series row prunes and `series_index` resets to 1.0) instead of INSERTing a ghost entity row -- the flag help already documented `"" clears`, so documented intent became truth -- with the same NBSP-preserving `single_text` collapse the custom-column writers have had since 1.26.2/1.28.1; format writes flip `books_pages_link.needs_scan` BEFORE the FTS-sidecar gate, so a library without `full-text-search.db` still gets the pages rescan on every format add/change (`remove_format`'s unconditional-rescan shape); and `get_entity_book_ids("publishers", ...)` returns real ids (no CQ call site; recorded for completeness). The adoption here is the floor plus the pin (`TestSetSeriesPublisherEmptyNameClears`, version-gated at the writeops pass-through seam).
- **1.29.0**: Calibre 9.18's date-search vocabulary joined the grammar (`lastmonth`, `thisyear`, `lastyear`, `N monthsago`, `N yearsago`, beside the `today`/`yesterday`/`thismonth`/`N daysago` forms the engine already carried). Every search surface here routes user queries through the engine, so on the 1.28.3 floor a patron query like `date:lastmonth` or `pubdate:<2yearsago` died on `ParseException` while the installed 9.18 GUI understood the same words; the adoption here is the floor plus the pin (`TestDateSearchVocabulary`: `date:thisyear` binds by added year, `pubdate:<2yearsago` bounds at the first of the month 24 back, and the months word is pinned at month precision in the glued spelling the calibre manual documents and the quoted spaced form; an unquoted spaced spelling never reaches the date parser). Precision follows the standing rule: month words compare year + month, year words year only; the ago forms bound at the first day of the month N months back.

- **1.28.3**: the cover surface aligned with Calibre's own reader, which reads ONLY `cover.jpg` (`calibre/db/constants.py` `COVER_FILE_NAME`; cquarry issue #10: a `cover.png` write was invisible in the GUI, on devices, and in every cover query). `set_cover`/`add_book(cover=...)` write the file as `cover.jpg` ALWAYS (PNG payloads land verbatim, no transcode) and sweep a stale `cover.png`; `get_cover_path`/`get_cover_bytes`/`get_cover_last_modified` resolve `cover.jpg` only, so a legacy png-only row answers None, the GUI's own answer. This frontend owns no cover-writing code beyond `run cover-source`, so the adoption here is the floor plus the pin (`TestCoverJpgNaming`: write-side naming and the sweep, read-side resolution, and the ladder's rung-3 decline for a png-only sibling); the issue-#45 renders become GUI-visible under it. Healing for pre-1.28.3 png-only rows: one `set_cover(book_id, png_bytes)` rewrites the same bytes at `cover.jpg`; `cquarry.integrity.find_missing_cover_files` lists exactly the affected ids.

- **1.28.2**: the format-row setters (`add_format`/`set_format`) refuse an extension-carrying `name` before any SQL, naming the stem to pass (cquarry issue #9: a verbatim `.epub` name stored into `data.name` made every `<name>.<fmt>` consumer build a double-extended path -- the live 11305 case where reconcile reported "1 unreadable/missing" off a `<stem>.epub.epub` row while `ebook-meta` on the real path succeeded). This frontend's free-text doors (`--add-format`, the TUI Add Format prompt) fail loudly on the new floor (`run_write` maps the `ValueError` to `ERROR: ...`, exit 1, nothing written); `run_polish`/`run_merge` on a library still carrying a pre-1.28.2 double-extended row raise instead of re-registering the corrupt spelling (the remedy is the incident's own: fix the row stem first). `TestAddFormatExtensionRefusal` pins both seams.

- **1.28.1**: the text-family custom-column writes normalize through the NBSP-preserving whitespace collapse (upstream `normalize_whitespace`, Calibre 9.17's own adapter): interior breaking-whitespace runs still collapse to one space and ends still strip, but the three non-breaking spaces (U+00A0, U+2007, U+202F) that Python's `str.split()` destroys survive, so a `--set-column` value stores what the 9.17 GUI would store (issue #35; the version-gated seam test pins the round-trip). `add_data_file`'s atomic temp-file write is in the same release with no consumer here.

- **1.28.0**: the entity case-change wave (cquarry issue #6): a name matching an existing entity row only by CASE is a real write now -- the shared row re-cases to the requested spelling (upstream `change_case`), every linked book is touched + queued for OPF resync, and the setter returns True (`set_publisher`, `set_series`, `set_authors`, `add_tag`, and the text-family custom-column writes; `add_tag` stops INSERTing duplicate case-variant rows and `remove_tag` gained a NOCASE fallback). A case-variant write consolidates, so the canonical-form linter's finding clears through the write itself; `--rename-entity` stays the tool for PRE-EXISTING case-duplicate rows, which cquarry no longer creates and deliberately does not heal (`TestSetPublisherCaseChangeParity` pins the seam).
- **1.27.0**: the author display-form parity wave (the three issue-#5 follow-ups): `rename_entity` resolves author names through the display comma form of a piped-stored row (raw first, so stored-spelling addressing keeps working) -- `--rename-entity authors` is this frontend's one consumer of the wave; `set_authors`/`add_book` display-normalize pipe-bearing inputs; piped-stored authors lay out under display-form directories on their next write. The 1.26.3-era caveat that `set_author_sort_name` resolves stored spellings only is retired here.
- **1.26.3**: the piped-author resolution (`set_authors`/`add_book` resolve incoming names through both spellings, raw first then the piped form the create path stores), so comma-bearing bylines reuse a piped artifact row instead of dying on `UNIQUE(authors.name)`; no frontend code consumed it beyond the floor (issue #12; `TestSetAuthorsPipedRowParity` pins the seam).
- **1.24.0**: `CalibreDB.get_dirtied_formats()`, the FTS sidecar's extraction queue read (retires modes/fts.py's raw sidecar read, the frontend tier's one recorded raw-SQL exception, and feeds `run fts-index`); the typed `set_preference` writer plus `saved_search_add`/`saved_search_delete`/`saved_search_rename` behind `--saved-search-*`; the FTS queue verbs and `maintain()` ride the floor without frontend consumers yet.
- **1.22.0**: `CalibreDB.precedent_tags()`, the phase-3 prompt's tag-by-precedent read (promoted from run.py).
- **1.21.0**: the metadata-quality predicates `--audit` renders (`find_invalid_uuids`, `find_sentinel_pubdates`, `find_bad_language_codes`), plus the write-path fixes the 3.41 run-verb batch rides on.
- **1.12-1.14**: the foundations every mode rides: native list hydration for `authors`/`tags`/`languages`/`formats` (never comma-split them), computed row `size`, `analytics.genre_distribution()` behind `--analytics genres`, the set-mode write helpers (`clear_tags`, `add_custom_column_values`, `clear_rating`), and `add_book` as `run phase2`'s creation path. The search-engine features here are engine-level: saved-search interpolation (`search:"Name"`), multi-valued count operators (`tags:#>2`), language canonicalization, and unknown virtual libraries raising instead of matching nothing.
- **Older floors**: see `patchnotes.md`, which records what each cquarry bump adopted at release time.

**`cquarry_cli` (Internal Package)**: The frontend modules live in `src/cquarry_cli/`:

| Module | Responsibility |
|--------|----------------|
| `cli_parser.py` | Argument parsing: `build_parser`, the per-verb `run` subparsers, and the plugin subparser (`cli` re-exports `build_parser`; issue #153). |
| `cli.py` | Mode dispatch: the declarative `_READ_MODE_SPECS` registry drives active-mode detection, read-mode `--format`/`--output` validation, the modifier-owner checks, and dispatch (issue #153). |
| `run.py` / `run_phases/` | The acquisition run verbs: `run.py` keeps `dispatch_run`, `_run`, and the patched-seam surface, resolving every historical name from the `run_phases/` phase modules (`phase1`, `phase2`, `phase3`, `sealing`) through a lazy module `__getattr__`; moved callers reference the patched names as `run.<name>` so `mock.patch("cquarry_cli.run.<name>")` keeps intercepting (issue #153). |
| `tui.py` | Curses-based interactive terminal UI with declarative menu dispatch. |
| `writeops.py` | The single-book write verbs: builders shared by the CLI, the set verbs, the menu and plugins, plus the notes write path. |
| `integrate.py` / `integrate_verbs/` | The run verbs that work on book files: dispatch, and one module per verb group (`files`, `merge`, `flush`, `backfill`, `export`). |
| `targets.py` | Turns a run verb's `--search` and `--ids` into book ids, reads ids from standard input, and opens the picker for `--from-pick`. |
| `setreview.py` / `textdiff.py` | The `--select` questions, and how a changed value is shown. |
| `modes/template.py` / `run_config.py` | `--template`, and `run config`. |
| `news.py` / `coversource.py` | News downloads through Calibre's recipes, and the cover search for books without one. |
| `streams.py` | Chunked reading and hashing, for every tier. |
| `epub_archive.py` / `epubdates.py` | The shared EPUB readers and checks, and the date, identifier and NCX cleanup after a metadata write. |
| `backups.py` / `dests.py` | Database snapshots, and checks on where files may be written. |
| `intake/` | The installed `audit`, `check`, `screen`, `stage`, `stamp`, `reconcile` and `validate` commands (§5). |
| `plugins/` | The plugin host (§6). |
| `guards.py` | Consolidated closed-Calibre probe (`pgrep ^calibre`), preflight write rails, and SQLite lock-error formatting. |
| `headless.py` / `db_*.py` / `opf_apply.py` | Headless Calibre verbs, library maintenance verbs (`db_lifecycle`, `db_fts`, `db_files`, `db_maintain`, `db_annotations_notes`), and the shared OPF metadata applier. |
| `run_add.py` / `run_edit.py` / `run_editplan.py` | The direct book-add verb (#186), the `$EDITOR` metadata-curation verb (#330), and its file form: `--export` writes a baseline and an editable copy, `--plan` previews on the engine's snapshot and applies one batch that re-reads the baseline under the write lock (#373). |
| `content_proof.py` / `stagedwrite.py` | The staged file-write boundary (#386): `stagedwrite` runs external writers on copies and installs proven ones; `content_proof` decides whether a copy still holds its original's reading content. |
| `picker.py` | The interactive book picker (reads, never writes). |
| `tui_batches.py`, `tui_plugins.py`, `tui_common.py` | The menu's Workflows section: intake batches and plugins, run as `cquarry` commands. |
| `bibtex.py` | The BibTeX catalog writer behind `run catalog-bibtex`. |
| `manifest.py`, `acquisition.py` | Acquisition manifest and receipt schemas, content evidence, validation, and recovery. |
| `coverfind.py` | Declared-cover extraction from EPUB/PDF (the import doors' cover seam). |
| `httpfetch.py` | The metadata-source fetch helper (ISBN lookups). |
| `schemawrite.py` / `setwrite.py` / `preview.py` | Library-schema writes, set-oriented book writes, and the shared isolated-snapshot preview runner. |
| `vlwrite.py` / `modes/virtual.py` | Virtual-library changes over the engine's plan and apply pair, and the inspection, coverage, comparison, and export reads. |
| `helpcli.py` / `restrict.py` / `style.py` | Help and machine contracts (`--help json`), the `--restrict` scoping view, and terminal themes. |
| `operations.py` / `contract.py` | The typed operation descriptions (`--help operations`) and the JSON Schema checker they use. |
| `scoped.py` | Typed reads of a fixed set of books, for Python callers only. |
| `output.py` | The read surface's output guard (`open_output`, `validate_output_file`, `OutputRefusedError`). |
| `modes/*.py` | Feature-specific read-mode implementations plus shared JSON/custom/plugin helpers in `modes/common.py`. |
### 2.2 Virtual Library (Wing) Resolution
The shared `cquarry` engine reads virtual-library expressions from Calibre preferences and evaluates them through `cquarry.search`, the same module that backs `--search`. It supports hierarchical tag matching (`tags:Fic.Fantasy`), boolean operators, and `vl:` cross-references.

### 2.3 Search Engine

The search engine provided by `cquarry` ports Calibre's grammar and matching semantics as closely as the standard library allows. It is the single source of truth for both `--search` and Wing resolution.

**Supported:**

- Full grammar: quotes, `\\` / `\"` / `\(` / `\)` escapes, parentheses, `or` / `and` / `not`, implicit AND, and `location:query` tokens, evaluated with Calibre's candidate-set boolean semantics.
- Match kinds: contains (default, case- and accent-folded), `=` exact, `~` regex, `^` accent.
- Field locations: `title`, `authors`/`author`, `author_sort`, `series`, `publisher`, `tags`/`tag` (hierarchical), `rating`, `formats`/`format`, `languages`/`language`, `pubdate`, `timestamp`/`date`, `last_modified`, `identifiers`/`identifier`/`isbn`, `comments`/`comment`, `cover`, `id`, `uuid`, `#custom` columns, `all`, and `vl:`.
- Numeric relational (`= > < >= <= !=`, plus `true`/`false` for presence) and date relational (incl. `today`, `yesterday`, `thismonth`, `lastmonth`, `thisyear`, `lastyear`, and `N daysago`, `N monthsago`, `N yearsago`).

**Deliberate, dependency-bound deviations from Calibre** (the engine is pure stdlib):

- `~` regex uses the stdlib `re` engine, not Calibre's third-party `regex` module.
- Accent/contains folding uses `unicodedata` (NFKD), not ICU collation, so punctuation-insensitivity is not reproduced.
- GPM templates (`@...:`) are tokenized but not evaluated. Saved-search references (`search:"Name"`) ARE evaluated, interpolated from the `preferences` table (cquarry 1.1).
- `tags:` uses cquarry's anchored hierarchical match (`Foo` matches `Foo` and `Foo.*`) rather than Calibre's raw substring default. This is a long-standing invariant; `=` opts into strict exact match.

### 2.4 Database Access

Read-only. Never writes. Opens with a `?mode=ro` URI, built by
`cquarry.helpers.db_uri_ro`, which percent-encodes the path: `?` and `#` are URI
syntax, so a library directory containing either would otherwise resolve to
a different file. All data comes from standard Calibre tables; no custom
columns required. Ratings are stored 0–10 internally (10 = 5 stars);
converted to 0–5 for display.

If the database is locked by a running Calibre instance, CalibreQuarry
copies it (plus WAL/SHM journals) to a temporary snapshot and reads
from there. The temp files are cleaned up on exit.

### 2.5 Database Resolution

If `--db` is omitted, the database is resolved in order:
1. Saved config (`~/.config/cquarry/config.json`)
2. Default paths (`./metadata.db`, `~/Calibre Library/metadata.db`, `~/calibre/metadata.db`)
3. Interactive prompt (if running in a TTY)

The path is saved to config on first successful resolution.

---

## 3. Modes

Recent in the interactive menu requires a positive count. Esc cancels
the active book edit and returns to the Edit Book menu. Report actions
display the command's own result, including failures and empty exports.
Workflows holds Intake Batches and Plugins. Both offer only the steps that are
possible now, show the command line of each step with its output and exit code,
and ask for an explicit yes, no by default, before a step that writes.
Cancelling changes nothing.

| Mode | Flag | Description |
|------|------|-------------|
| Help | `--help`, `--help TOPIC` | Two-level: the bare flag prints the compact overview (mode table, scoping, topic pointers); `--help read|write|set|run|plugin|intake|examples|all` prints the focused deep dives with flag tables generated from the live parser's groups (the plugin page carries the verb family, its gates, and every plugin verb's flags in `--help all`); `run --help VERB` (or `run VERB --help`) prints a per-verb page. The pre-parse intercept answers before argparse; the grammar is untouched. Modes stay mutually exclusive (one per invocation, exit 2 otherwise). On a terminal the pages are ANSI-colored through `vir_tui.core` (honoring `--theme`/`VIR_TUI_THEME`, `NO_COLOR`, `PYTHON_COLORS=0`, `FORCE_COLOR`, and `tui_active()`), laid out on plain text and painted on the finished lines (plain when piped); stripped of codes the painted page is byte-identical to the plain one; `--help json` emits the whole surface (groups, flags, run verbs with claimed flags, apply-verb table, the plugin verb family and its flag groups) as valid-JSON-under-any-env machine output, generated from the live parser. Its `read_modes` map gives each read mode's formats, output rule, default destination, modifiers, allowed pairings, restriction support and exits, derived from the dispatch tables and handlers without opening a library |
| Catalog | `--catalog` | Formatted text grouped by author with ratings and series; `--format md` renders the Markdown shape (headings per author, bulleted books, bold totals) |
| All wings | `--all-wings` | Separate catalog per virtual library (`--format md` names the files `.md`); a per-file failure drops the stale file and fails the sweep |
| All saved searches | `--all-saved-searches` | Separate catalog per saved search (`--outdir`), each headed with the search's expression |
| Statistics | `--stats` | Total books, format breakdown, ratings, tags, publishers. The text total counts books in scope even under `--quiet`. |
| Relations | `--relations` (`--relations-book BOOK_ID`) | Project cquarry's opt-in bibliographic relationship catalogue (the v3.10.0 engine's `.calrelations` sidecar): store identity, the bounded graph, and per-book dossiers (bindings, typed edges within one hop, candidates). Read-only -- reviewed relationships are written by cquarry's own verbs, never here; a missing sidecar is an explicit empty answer (exit 0), never a crash or a fabricated graph; one that is damaged or has another schema version is exit 1 (#503). An invalid or unknown book id is exit 2, and `--restrict` is refused (#495) |
| Book picker | `--pick` | Filter the title, author, series, formats, or ID in an interactive terminal. Tab marks books and Enter emits selected IDs in title order, one per line. Esc exits cleanly with no output. `--pick-field path` emits absolute paths, preferring an existing EPUB and then other formats alphabetically. If a selected book has no eligible format, path mode exits 1 before emitting any lines. `--restrict` scopes the picker and `--theme` sets its colors. `--template` prints the chosen books in a given layout. Missing or unusable terminals exit 2. A closed output pipe exits cleanly. |
| Health digest | `--health` | Audit counts plus twelve Calibre filesystem checks under `filesystem_checks` in JSON. `catalogue_integrity` counts the books whose catalogued path the reader blanked or whose format rows it cannot resolve. Disk classification runs over the whole catalogue before filtering book-level findings to the active `--restrict` selection. Library-wide findings stay global. Repeat `--ignore-names GLOB` to omit matching paths from the filesystem checks. Exit 0 unless `--fail-on-findings` detects findings. `--suggest` adds dry-run follow-up commands. `--check NAME` (repeatable) runs only those check families, and `--list-checks` lists them. |
| Audit | `--audit` | Untagged, unrated, coverless/low-res books, and covers the DB claims but the disk lacks; deprecated formats; duplicates; series gaps; manual conversion overrides (per-book `conversion_options`, surfaced by size and format, never unpickled); metadata-quality rows (invalid uuid, sentinel pubdate, bad language; advisory inventory from the cquarry 1.21 predicates, false-positive notes in the renderer); filesystem-vs-database tree rows (missing book dirs/format files, extra/unknown files, extra covers, orphan book/author dirs, malformed paths, root strays); catalogue-integrity rows (`catalogue_integrity`: an escaping or missing `books.path`, a format row the catalogue reader cannot resolve). `--check NAME` (repeatable) runs only those check families, and the report names the ones it skipped; `--list-checks` lists them |
| Full-text search | `--fts QUERY` | Content search over the `full-text-search.db` sidecar's plain `books_text` table (read-only; no FTS5 machinery), with an index-staleness summary after the matches; `--fmt FORMAT` narrows to one format and `--snippets` attaches context excerpts; `--fts-evidence` switches to the evidence-backed report: every indexed file in scope is hashed against its extraction and the outcome is `found`, `no_matches` (complete coverage) or `inconclusive`, with a status and reason for each format, at most `--fts-max-books` books (default 500); the text report names each match and marks the unverified ones; `--fts-status` reports the staleness classes and whole-library indexing preference and progress; all accept `--format json` and `--output` |
| Recent | `--recent N` | N most recent books by added timestamp (`--format json` and `--output`; `--show-id` prefixes the text listing; `--show-tags` swaps the first-tag-plus-stars shape for the whole tag block, and `--show-custom COL` appends the search listing's `<column: value>` suffixes and carries the columns onto the JSON rows) |
| Series | `--series` | All series with completeness and gap detection (`--format json` and `--output`) |
| Analytics | `--analytics {author,pace,tags,genres,overlap,reading}` | Per-author stats, reading-pace trend (`--pace-granularity {month,year}`), tag tree (split on the library's configured tag hierarchy separator), genre share breakdown (`--genre-depth N` for deeper hierarchy levels), Wing overlap, reading analytics (`#reading_status` funnel in enum order, `#date_read` recent finishes, days-from-added-to-finished with the era split; read-only); all six accept `--format json` and `--output` |
| Export | `--export` | Full library to JSON, CSV, or AI-readable format |
| Search | `--search QUERY` | Books matching a search expression; prints to stdout, or a file with `--output`; supports `--sort-by`/`--desc`/`--limit`/`--offset`, `--fields`, `--template`, `--count`, and `--ids-only`. Sort keys include cquarry's built-in book fields and `#custom` columns, with series index as the series tie-breaker. `--fields` accepts `comments` as an opt-in entry: the stored HTML in JSON and CSV, one line of plain text in the default listing. A CSV search with no matches still validates `--show-custom` and writes the header to stdout or `--output`. |
| Facets | `--facets [QUERY]` | Per-field facet counts over `QUERY` (or the whole library) via `facet_counts_for_ids()`; composes with `--restrict`, `--facet-fields`, `--format json\|csv`, and `--output` |
| Categories | `--categories` | Tag-browser categories via `get_categories()`; composes with `--restrict`, `--category-sort {name,popularity,rating}`, `--format json\|csv`, and `--output`. An empty `search_expression` in cquarry 2.19 and later means the category has no exact reproducing query. Skip empty expressions because evaluating one matches the whole scope. JSON includes the exact book IDs as `id_set`. |
| Annotations | `--export-annotations` | E-reader highlights/bookmarks/notes as JSON, Markdown (`--format md`), or plain text (`--format text`); filterable with `--id`, `--user`, `--user-type {local,web}`, `--kind`, `--style`, `--sort-by-cfi`, and `--collection`; `--list-users`/`--list-types`/`--list-styles` dump the discovery surfaces (library-wide, unscoped by --restrict) |
| Annotation search | `--search-annotations QUERY` | Ranked FTS5 search over the annotation index (raw FTS5 MATCH syntax, best first): `--id`, `--user`, `--kind`, and `--user-type {local,web}` filter, `--snippets` attaches context, `--no-stemming` searches exact word forms; composes with `--restrict` (book-id intersection) and the `--search` expression pairing; `--format json` and `--output` |
| Entity notes | `--notes [FIELD]`, `--notes-show FIELD ITEM_ID`, `--notes-search QUERY` | Reads over `.calnotes/notes.db` through the engine's read tier: the list (field, item, display name, timestamps; orphaned notes show nameless), one note's document (the engine's plain-text export; `--as-html` for the engine's HTML export, `calres://` attachments inlined as data URLs when their resources resolve; missing exits 1), and the case/accent-folded text scan (`--field` scopes, `--snippets` attaches). Library-shape: `--restrict` refuses them (entity notes hang off fields, not books) |
| Wings | `--wings`, `--list-all-vls` | List virtual libraries with book counts and their hidden, startup, empty or invalid state (`--format json` and `--output`). `--vl-sort {name,sidebar,count}` orders them (`--counts` is the sidebar order), `--vl-visible` leaves out hidden ones, `--vl-expressions` prints definitions. |
| Virtual library | `--vl-info NAME` | Definition, references in both directions, members, and recent additions; `--vl-summary` adds formats, size, tags, authors, series, additions by month, and metadata gaps. An invalid definition is printed with its reason and exits 1. |
| Coverage | `--vl-report [NAME ...]` | Coverage, exclusive books, exact combinations, containment, and pairwise overlap for the named libraries, or all of them; `--vl-exclude` drops cross-cutting views, `--vl-group` lists one exact combination, `--vl-max-pairs` bounds the pairs (default 500; over it they are skipped with a notice). An invalid definition makes the report partial: counts that need every definition are null and it exits 1. Text, JSON, or CSV. |
| Compare | `--vl-compare A B` | Books in both, only in A, and only in B, with the search for each. Text, JSON, or CSV. |
| Definitions | `--vl-export` | Every definition and the sidebar layout as version 1 JSON, the form `--vl-import` reads. `--restrict` is refused. |
| Tags | `--tags` | Flat dump of every tag in the library with its book count (`--format json` and `--output`) |
| Interactive | (no args) | Launch the Curses TUI with scrollable output pager |
| Book detail | `--book ID[,ID...]`, `--book --untagged`, `--book ID --as-opf` | Full dossier per book: identifiers, format files (with stored-vs-disk verification and SHA-256 hashes), extra `data/` files, page metadata, sidecar `metadata.opf` vs DB drift, cover, comments (HTML stripped), custom columns, annotations, per-device reading progress, plugin data, conversion overrides; `--format json` for the machine-readable shape; `--untagged` selects cquarry's `find_untagged()`. `--as-opf` emits a Calibre OPF for one explicit ID and accepts guarded `--output`. |
| Book card | `--show-card ID [--card-fields LIST] [--card-full]` | One book in a framed card: title, series, authors and the formatted description. Optional fields and custom columns come from the `book_card` section of `config.json` (all off by default) or `--card-fields`. A description longer than `description_lines` is cut with a note unless `--card-full` is given. Text only, with `--output`; an unknown book exits 1 and an unusable setting exits 2 |
| Entities | `--entities KIND` | `authors`/`series`/`publishers`/`tags`/`languages`/`ratings` with book counts; sort and link columns where they exist (`--format json` and `--output`) |
| Identifierless | `--identifierless` | Books with no identifiers (id and title): the curation queue for Calibre-Companion-style lookups, via cquarry's `find_identifierless()` (`--format json` and `--output`) |
| Trash | `--trash` | List the library's `.caltrash` entries with title, author, formats, removal time, and whether each entry can be restored. Keeps category, book ID, age, and files. Supports `--format json` and `--output` over the whole trash. |
| Reading progress | `--reading-progress` | Every recorded position across devices, progress bars, newest first (`--format json` and `--output`) |
| Custom columns | `--columns` | Custom-column schema: label, search location, datatype, editability, enum values (`--format json` and `--output`). `--all-fields` lists the built-in fields first, with their type, whether `--sort-by` takes them, their `--fields` name and their search aliases |
| Line template | `--template TEXT` | With `--search`, `--recent` or `--pick`: one line per book. Plain `{field}` and `{#label}` names with an optional width; `\t`, `\n`, `\\`, `{{` and `}}`. No attributes, indexes, conversions or nested fields. Control characters in a value become spaces. It excludes `--format`, `--fields`, `--count`, `--ids-only`, `--pick-field` and the `--show-*` options. A bad template or unknown field exits 2 |
| Library info | `--info` | Library dossier: identity UUID, wings + expressions, saved searches, `@Name` categories, grouped search terms, feeds, sync queues, conversion overrides (`--format json` and `--output`) |
| LibraryThing | `--exportlt` | LibraryThing import CSVs (fixed eleven-column template), batched, self-checked; failures exit 1 ("do not upload") |
| Format stats | `--format-stats` | Per-format book counts and total catalogued bytes (`--format json` and `--output`) |
| Run: phase1 | `run phase1 DIR` or `run phase1 --staged RECEIPT` | Vet a downloads directory into an `acquisition-manifest/2` batch with reviewed input digests (duplicate screen, temporary DRM audit, PDF/DJVU battery, Bindery's EPUB slice over the intake inventory); embedded-metadata stamp seeds (via `ebook-meta`, filename parse as fallback; ISBN never seeded) and provenance seeds land in the manifest for the review step to verify (since 3.66.0 the seeder has no None case: marker files seed their site, including WeLib.gl and WeLib.org as `Z-Lib`; bare names seed `Z-Lib` per the standing ruling); read-only against `metadata.db`; each same-day batch gets a distinct manifest, unsigned until `run sign` seals it. Repeatable `--exclude-dir NAME` prunes directories by name at any depth and `--exclude GLOB` drops files by name, so non-book content never enters the manifest; the run lists what it left out (silenced by `--quiet`); a path-shaped, empty, or whitespace-padded value is a usage error (exit 2). `--staged` takes a batch from `stage apply` instead of a directory, refuses it (exit 2) if its files differ from the receipt, and records each file's `origin` in the manifest; the menu's review moves decisions it settled from `decisions_needed` to the optional `settled` list, which the signature covers; it excludes `DIR`, `--quarantine` and the exclusion flags |
| Run: approve | `run approve --manifest FILE` | Rebuild `approved_for_import` from the per-file verdicts. Saves the new list and refreshes the seal if the manifest was already signed. |
| Run: sign | `run sign --manifest FILE` | Seal the reviewed manifest for phase 2: structure checks (no seal check, so re-signing after a deliberate edit works), then an HMAC seal over the approved set, the per-file stamps, provenance, and lossy flags, and the decisions list. The approved set must equal what the per-file verdicts imply (both divergence directions refused); `run approve --manifest FILE` re-derives the list from the verdicts, the sanctioned propagation for a reviewer flip. The seal also refuses what phase 2 would refuse: pending lossy-flagged files whose consent decisions were removed instead of resolved (the all-or-nothing lossy-consent coverage gate, checked before the signature act) |
| Run: verify-seal | `run verify-seal --manifest FILE` | Check a manifest the way phase 2 loads it and write nothing. Reports the approved and decision counts, the signature's age, the covered fields, and lossy repairs without consent, as text or `--format json`. Exits 0 for a valid seal, 1 for an invalid or unsigned manifest, 2 when the file can't be read. |
| Run: status | `run status [--manifest FILE \| --staged RECEIPT] [--plan FILE] [--book ID\|FILE] [--output FILE]` | Report a batch's stages (`intake`, `vetting`, `evidence`, `repairs`, `approval`, `import`, `curation`, `plan`, `bindery`, `reconcile`, `validation`, `archive`) and books from the staging receipt, manifest and import receipt, checked against the files and library. Read-only. States: `complete`, `accepted`, `deferred`, `skipped`, `pending`, `failed`, `unknown`. `next` names the first open stage with its command and decision. Without a selector, list every batch in the library. JSON uses `batch-status/1`. Exit 1 when a stage is `failed` or `unknown`, 2 when the batch cannot be read. |
| Run: phase2 | `run phase2 --manifest FILE --backup-dir DIR` | Verify the complete approved set against the signed manifest, stage reviewed bytes and apply only agreed repairs to copies. A Bindery repair must reproduce the candidate digest recorded in phase 1 (Bindery 1.36.1 or later); otherwise the file is refused with a `manual_repair` decision. Use one `add_book` transaction, verify installed bytes, and record a durable receipt with library and book identity. Optional ISBN metadata downloads happen after receipt verification. Refuse legacy manifests and changed input before library writes. `--preservation-store PATH` appends one `import` preservation receipt per imported book to a JSONL ledger, from the byte identity verified before the commit, only after the committed receipt verifies (#460). The path must be new, empty or an existing ledger; the database, its sidecars and any other file exit 2 before phase 2 starts (#496). |
| Run: phase3 | `run phase3 --manifest FILE --backup-dir DIR` | Require a signed approval and a matching committed receipt. Verify every imported ID, book UUID, installed format, and cover, including already tagged rows. Back up the catalogue and scoped artifacts before curation. Compare catalogue snapshots, record file digest changes through Bindery and reconciliation, then revalidate. Legacy imports require an explicit `--reviewed-associations FILE`. During reconcile, a forward move of Calibre's `last_expired_trash_at` is recorded; every other preference change stops the run. `--recover-reconcile DB_BACKUP` records a finished reconcile whose evidence was refused, and writes only the receipt. `--export-plan FILE` writes a `curation-plan/1` template from the verified receipt. `--plan FILE` validates and previews it, read-only; `--apply --expect PLAN_ID` commits that preview as one batch and continues with the mechanical stages. Every field of every imported book needs a decision (`set`, `clear`, `keep`, `defer`) or a per-book `rest`. A plan that is stale, out of scope, malformed or reaches other books is refused. The receipt records decisions, notes, outcomes and observed values. Every mechanical stage and the validation record their time, tool versions and a per-book state digest. `--resume` curates nothing and runs a stage only for books whose recorded result failed, is missing, used other or unknown tool versions, or no longer matches; validation always runs. |
| Run: integration verbs | `run convert\|polish\|cover\|cover-source\|export\|merge\|flush\|backfill\|trash\|backup-metadata\|restore-database\|clone\|create-library\|fts-index\|catalog-epub\|catalog-bibtex\|customize\|debug-tools\|device\|data-files` | Integration and library maintenance commands preview by default. Library mutations require Calibre closed and, where the verb requires a database backup, an out-of-library `--backup-dir`. convert drives `ebook-convert` and registers the output through `add_format`; polish drives `ebook-polish` into a sibling temp file that atomically replaces the library EPUB only after a clean exit (a timeout or a failed polish leaves the file byte-identical) and re-syncs the size; cover drives cquarry's `set_cover`/`remove_cover`; cover-source runs the issue-#45 cover ladder over every coverless book (the default target; `--search`/`--ids` narrow it, the flush precedent) and writes through `set_cover`: the EPUB's declared cover (`coverfind.declared_epub_cover`), the book's own MOBI-family file's embedded cover (`ebook-meta --get-cover` over the AZW3/MOBI/AZW/PRC formats present, first clean extraction wins, issue #61), a gated PDF page-1 render (`pdftoppm` at 150 DPI; declined when the render is blank by a stdlib PNG modal-color walk, when a document-mill banner marker sits on page 1's text layer, or when it is landscape -- a likely cover spread -- unless `--spread-crop` takes the right half by a second render cropped in RENDER pixels measured from the PNG's IHDR, never the PDF's points; a page-1 BLANK decline retries ONE page-2 render through the same gates (issue #69), and the page-2 win reports the `page2-render` rung), a gated DJVU page-1 render (`ddjvu -page=1 -scale=150 -format=ppm` re-encoded to PNG in stdlib; the same blank and landscape gates, no wrapper gate -- pdftotext cannot read the format, issue #67), the cover of exactly one covered same-author sibling (two or more is a declined ambiguity, none a silent miss), and an explicit `--url ID=URL` (repeatable) that overrides the ladder for that book (image URLs are sniffed directly; an HTML product page's og:image/twitter:image is extracted and fetched in a second request (http/https only on both hops; any other scheme refuses the row); no search API, nothing scraped beyond the URL supplied); the dry run fully EVALUATES the offline ladder (the renders are read-only spawns, the phase-1 ebook-meta precedent) so the plan shows the cover each book would get, declined books are the report's worklist and never failures (exit 1 means failed rows only), and every row names its rung so a wrong write is visible and one `run cover --remove-cover` away; export previews concrete files and refuses destination collisions through cquarry. It copies formats and requested sidecars natively. `--update-metadata` lets Calibre embed current metadata in the exported copies; merge folds a duplicate's unique formats into the keeper and sends the duplicate to cquarry 1.20's trash, any failed move aborting the whole merge instead (the duplicate keeps its row and files behind the failed report, partial registrations roll back, copied bytes are cleaned up, and a same-named keeper file is never overwritten); flush embeds the OPF queue via `calibredb embed_metadata` in chunks, on staged copies under the file-write contract in section 5 (`--preservation-store PATH` appends one `metadata_only` preservation receipt per changed, held or failed file; unchanged files record nothing, #460); backup-metadata regenerates sidecar OPFs natively (`--all` widens to every book; backup required, Calibre closed); restore-database previews recoverable books and OPF errors before rebuilding from stored OPFs and available preferences. Replacing an existing database requires `--force` and preserves the prior file as `metadata_pre_restore.db`; clone copies the schema and preferences into an empty library. create-library initializes the Calibre schema without a source library. Both require a new or empty target; fts-index reports configured preference and progress. `--enable` and `--disable` update the backed-up preference. `--queue-reindex` and `--queue-clear` manage pending pairs and snapshot the sidecar as well as the catalogue. The default action and `--extract-now` invoke Calibre on the queue; catalog-epub uses Calibre's EPUB plugin. catalog-bibtex renders native BibTeX with stable Calibre ID keys and optional metadata fields. Both enforce the output extension and default to all books; customize drives `calibre-customize` (needs no library: `--list-plugins` reads, and `--add-plugin`/`--remove-plugin`/`--enable-plugin`/`--disable-plugin` are dry-run by default with `--apply` behind the closed-Calibre guard, because a live GUI keeps its plugin state in memory and writes its config on exit); debug-tools drives the curated calibre-debug subset (explode/implode/diff/kepubify/un-kepubify/inspect-mobi; the -e/--exec-file surface stays out: arbitrary code execution is not a verb; mutators dry-run by default with --apply behind the closed-Calibre guard; diff and inspect-mobi are reads); device drives the ebook-device USBMS subset (`--device-ls/--device-df/--device-books/--device-cat` read immediately; `--device-mkdir/--device-cp/--device-rm/--device-touch` are dry-run by default with `--apply`; no database involvement, so no closed-Calibre guard; MTP and the wireless Calibre-Companion stack stay excluded from parity); backfill drives `fetch-ebook-metadata` (network only at `--apply`) and applies the requested fields through cquarry writes; trash lists, empties, or expires `.caltrash` and can restore selected books or formats with `--restore` or delete selected entries with `--delete`. Applying a restore requires an out-of-library `--backup-dir`. `--copy-to DIR` previews exporting copies out of the library and publishes them at `--apply`. `--ids` and `--formats` narrow that export. `data-files` lists, adds, renames, or removes supplemental files for one book. `--get NAME --output FILE` streams an outside-library copy and requires `--replace` to overwrite an existing file. `--add --auto-rename` preserves existing files by writing a conflicted copy below a merge conflict directory. `convert` and `polish` support `--save-original` and `--restore-original`. Targets resolve read-only from `--search`/`--ids`; a blank selector or both together exits 2 before the library opens, and unknown ids abort before anything opens writable |
| Run: news | `run news` | Fetch news editions through Calibre's builtin news recipes (`ebook-convert "<Recipe Title>.recipe" out.epub`, the seam upstream's own help documents) into `--dest DIR` (default `./news/<date>/`, one `<title>.epub` per edition). **The default batch is a curated subset, not everything**: the free, subscription-free, automation-tolerant sources in `cquarry_cli/news.py`'s DEFAULT_RECIPES, because the full recipe enumeration (from the installed Calibre version) would be hours of sequential fetches against sites that actively refuse automation; `--recipe TITLE` (exact, repeatable) overrides, `--all` deliberately floods every builtin recipe (colliding titles degrade to skip+warnings there), and `--list` prints the enumeration (one title per line; `--format json` wraps it). **Addressing is by exact recipe title**, the only CLI-documented seam; the handful of titles calibre ships more than once (Deutsche Welle ×7, The Economist ×2, The Wall Street Journal ×2, ...) are refused on an explicit ask naming the collision (upstream's title resolution would silently pick the first match; the GUI scheduler or a custom .recipe file is the escape hatch), and a curated default that went stale across a calibre upgrade degrades to a skip warning, never a dead batch. **Failure isolation**: one dead recipe is one report row (`failed`/`timeout`, its partial output deleted so a resume cannot skip on a half-written file), the batch continues, exit 1 iff anything failed; an interrupt reports the partial batch and keeps the fetched editions. **Resume/skip**: an existing non-empty edition file means `already` unless `--force`; the date-scoped default destination keeps yesterday's editions from shadowing today's. **Anti-bot caveats** (on the verb's help page too): news sites treat scripted fetchers as bots; upstream's recipes fight that war (browser user-agents, and calibre refreshes recipe sources from its own server at fetch time), but some recipes can fail and be retried on the next run; fetches run strictly sequentially (no hammering). Needs no library: no database open, no backup, no closed-Calibre guard (routed headless like device); vet fetched EPUBs before import like any other downloads directory with `run phase1 <dest>`. Network at `--apply` only (plus the recipe-source refresh calibre itself performs); `--timeout SECONDS` bounds each fetch (default 1200: a full edition can be a 100+ MB download) |
| Run: config | `run config` | Report the library a command would open and what chose it, the settings file, plugin folder, registry and approvals, theme, editor and versions (`--format json`: `cquarry-config/1`). Opens no library and writes nothing. Exit 0, also when no library is found |
| Run: edit | `run edit --ids ID[,ID...]`, `--search EXPR` or `--from-pick` | Edit a set of books in `$VISUAL` or `$EDITOR` as a JSON buffer, then show a per-field diff. `--fields` narrows the fields. It needs a terminal. If the saved buffer has a mistake, it can be opened again; cancelling exits 2. Without a terminal, `--export FILE` writes the books with an `original` and an editable copy, and `--plan FILE` previews the edited file on an in-memory copy and prints a plan id. `--expect PLAN_ID` refuses a plan that no longer matches. `--apply` with `--backup-dir` commits every change as one batch. Exit 2 for a bad plan, 1 for a stale plan or a failed write |
| Run: refresh-sizes | `run refresh-sizes` | Set each stored format size to the size of the file on disk. The dry run lists the rows that disagree; `--apply` takes the write rails |
| Run: add | `run add [FILE...]` / `run add --empty` | The direct book-add door (issue #186, calibredb-add parity; no manifest, no stamps, no review step). Files import through cquarry's `add_book`: embedded metadata seeds title/authors/publisher/pubdate/language/tags via `ebook-meta`, and a file with no usable title/authors seed fails its row naming `--title`/`--authors` (filename-derived guesses are never written, the phase-1 ruling; the seed reader mirrors phase 1's `_stamps_from_embedded` rules as a contract-frozen sibling, carrying tags, which phase 1 must never seed). Sources are copy-only. The dry run plans on a private copy of the database, so Calibre may be open (#501). `--tags` (replaces embedded tags), `--series`/`--series-index` (without the index the row lands at 1.0), `--languages`, and `--cover` (JPEG/PNG, sniff-or-raise) apply to every row; the library's new-book defaults stay on (calibredb parity). `--automerge {disabled,ignore,overwrite,new_record,add_missing}` (default disabled) picks the duplicate policy: pre-existing matches ride the engine's `find_identical_books`; within one `--apply` pass, later files also match books that same pass created (exact case-folded identity, the in-pass rule). `ignore` skips the file, `overwrite` replaces the matched book's formats in place, `new_record` adds a new row anyway, and `add_missing` (CalibreQuarry's own, issue #276) merges the incoming formats the matched book lacks through the engine's reuse-only merge while a colliding format skips with its bytes preserved: the dry run projects add versus skip per row, and the apply re-checks the live formats through the write handle, so a format an earlier row of the same pass merged in reads as registered; the engine's enabled policies are reuse-only, so a file with no match imports as a plain add. The dry run renders the engine's own `add_book(dry_run=True)` plan per row (predicted ids sequence across the batch; duplicate-ignore rows stay unnumbered, and rows that join an existing book list their formats in `format_plan` instead; engine refusals such as the byte-identical re-import guard degrade to failed rows, exit 1). `--apply` takes the full rails and commits as ONE `batch()`: one failed file rolls the whole import back (zero rows, zero directories), exit 0/1/2. `--format json` emits `{"plan": rows}` for the dry run and `{"results", "applied", "ignored", "skipped"}` at apply. `--title`/`--authors` (`;` = separator, the `--set-authors` convention) override the seed for exactly one file per pass; `--empty` requires both and refuses files and `--automerge` |
| Run: recover | `run recover` | List cquarry's interrupted-write journals (exit 1 when any exist). `--apply` takes the write rails and a backup, then calls the engine's `recover_interrupted()`, which restores the earlier file or finishes the file work of a committed change. A journal that fits neither state stays `held` until `--acknowledge TX` retires it; the files stay as they are. `--preservation-store PATH` appends one `restoration` preservation receipt per settled book at `--apply`, carrying the journal transaction as the recovery reference (#460). The receipt names the bytes that survived: the old ones when the earlier file was put back, the new ones when the change was committed. A journal that doesn't settle gives an `unknown` receipt that names no file (#492). The path follows the same rule as in phase 2 (#496) |
| Run: maintain | `run maintain` | Vacuum/analyze/integrity-check the library database and its FTS sidecar through cquarry's `maintain()`: `--no-vacuum`, `--no-analyze`, `--integrity-check` (the PRAGMA check at `--apply`), `--no-fts`; defaults vacuum and analyze on, FTS included when the sidecar exists. The dry run is a read-only report over plain `mode=ro` connections (integrity rows, page and free-list counts with the reclaimable bytes, the actions an `--apply` would run), exits 0 with findings as report content. `--apply` takes the full rails (VACUUM rewrites the database file, so the out-of-tree backup is mandatory) and runs OUTSIDE `batch()`: VACUUM cannot run in a transaction and the engine refuses `batch()` for `maintain()` itself, the one recorded deviation from the one-batch rail -- the engine call IS this verb's transaction boundary. `--format json` emits the read-only report plus the engine's outcome dict |
| Run: annotations | `run annotations` | Import, remove, or reindex e-reader annotations (calibredb parity), exactly one action: `--import-book BOOK_ID --import-format FORMAT --import-file FILE` (a collection v1 object validated with the engine's own import validator, or a raw annotation array; `-` reads stdin; the doors refuse a half-specified import, an unknown book, or a malformed payload, exit 2), `--remove-ids ID[,ID...]` (annotation row ids; unknown ids refuse), or `--reindex` (over both FTS tables; without `--ids` the rebuild is library-wide. `--ids BOOK_ID[,ID...]` scopes the work on engines that scope the rebuild themselves (cquarry 2.17+) and always limits the reported count; on older floors the rebuild stays library-wide and `--ids` limits only the count, and the dry-run plan names which shape apply will run). The dry run plans read-only over a `mode=ro` connection; `--apply` takes the full rails and runs ONE engine call (`merge_annotations`/`delete_annotations`/`reindex_annotations`; the engine's typed refusals exit 1) |
| Run: notes | `run notes` | Set or remove one entity note through the native notes seam (4.21.0's `NotesWriteOp` path: the engine dispatches through Calibre's own interpreter behind a whole-tree `.calnotes/` snapshot): `--set-note FIELD ITEM_ID FILE` (`-` reads stdin) or `--remove-note FIELD ITEM_ID` (the engine's empty-doc delete-and-retire), exactly one. The dry run renders the engine's preview rows; `--apply` demands `--backup-dir` at the verb door (the snapshot lands there) behind the closed-Calibre guard; a FORBIDDEN_COLUMNS label refuses at the door, exit 2 |

### 3.0.1 The EPUB quality mode (#374, 5.20.0)

`--epub-quality` reports each scoped book's EPUB technical quality
from Bindery's versioned rubric (bindery >= 1.43.0's
`bindery audit quality`), worst first: grade, score, profile,
confidence, per-dimension evidence, and recommendations. Read-only --
it never writes ratings, tags, comments, taxonomy, virtual libraries,
EPUBs, metadata.db, or custom columns merely to show a grade.

Honesty rules: a missing `bindery` binary degrades every row to
`unavailable (bindery not on PATH)`; an old bindery without the
quality verb or an unreadable report is unavailable too -- never a
clean grade. Reports cache OUTSIDE the book tree
(`<library>/.cq-quality-cache/`), keyed by the EPUB's content SHA-256
plus the report's rubric version, so changed bytes or a rubric bump
invalidate stale results by key (mtime alone is never proof).
`--epub-quality-refresh` ignores the cache; `--epub-quality-details`
adds per-dimension evidence keys and recommendations; `--format json`
emits the stable machine payload. A book without an EPUB format
reports `non-epub`; a missing catalogued file reports `unknown`.

### 3.0.2 The review queue (#374, 5.21.0)

`--epub-quality` grows four modifiers. `--epub-quality-status {all,
graded, unknown, unavailable, non-epub}` filters the report's rows
(the header counts always cover the whole sweep); the payload gains a
`grade_distribution`; graded rows whose structure dimension carries
Bindery's monolith evidence (`monolithic*`, `multi-chapter-docs`) are
marked `suspected_monolith` with the evidence keys -- a candidate for
a human or agent to author a plan against, never an automatic split.

`--epub-quality-plan BOOK_ID [--epub-quality-plan-doc DOC]
[--epub-quality-reviewer NAME]` is the review queue: it drafts
Bindery's UNAPPROVED split plan for one book via `bindery plan draft`
(bindery >= 1.44.0), stores it under `<library>/.cq-quality-work/
plans/book<id>-<sha8>.plan.json`, and prints the reviewed handoff --
the exact `bindery plan check` and `bindery split --output` commands
with a staged candidate path under `.cq-quality-work/candidates/`.
Contract rules: the verb never checks a plan, never approves a
boundary, never splits, and never installs; a plan file is never
overwritten (human boundary edits are protected); a multi-document
EPUB refuses without `--epub-quality-plan-doc` and lists the spine
documents (path listing only; Bindery owns every analyzer, so CQ
never picks the document for you); every refusal is exit 2 with a
stated reason. Installing a candidate remains a separate, gated
decision in the library's own write path, and `--epub-quality-refresh`
re-grades after any such install.

`--epub-quality-csv FILE` refuses a path inside the library, a link that
leads there, and the `--output` file, with exit 2 before any book is read
(#491).

`--id BOOK_ID` narrows the report to one book. An unknown id is exit 2, and so
is `--id` with `--epub-quality-plan`, which names its own book (#498).

### 3.1 Modifiers

| Flag | Effect |
|------|--------|
| `--show-tags` | Show tags instead of ratings in catalogs and `--recent` listings |
| `--show-id` | Prefix books with the Calibre ID in catalogs, `--recent` listings, and text or Markdown search results |
| `--show-custom COL` | Load and display a Calibre custom column (repeatable: each flag adds a column, in flag order) |
| `--primary-only` | Collapse multi-author entries to first author |
| `--show-author-details` | Append author sort keys and link URLs in catalog, all-wing, export, and search output |
| `--format {json,csv,ai,md,text}` | `--export` accepts `json`, `csv`, and `ai` (default `json`). `--search` supports those formats and `md` (default text listing). Markdown is also available for `--catalog`, `--all-wings`, `--all-saved-searches`, and standalone `--wing`. `--facets`, `--categories`, `--vl-report` and `--vl-compare` take `json` or `csv`; `--vl-export` writes `json`. Annotation exports support `json`, `md`, and `text`. Use `--output` where the mode accepts a file destination. |
| `--duplicate-key KEY` | With `--audit`, select `title_author`, `fuzzy_title_author`, `isbn`, or `format_hash`. Repeat the flag for several rules. The CSV identifies the rule and canonical book ID, with members ranked best first by cquarry. Format hashing reads candidate files that share a stored size. |
| `--plugin-data NAME` | Append a `books_plugin_data` value (e.g. `goodreads_id` or `wordcount`) to book lines from `--catalog`, `--search`, `--all-wings`, `--all-saved-searches`, and standalone `--wing`. |
| `--output PATH` | Write to a file instead of stdout |
| `--quiet` | Suppress decorative output. On `run` verbs that covers plans and summaries; requested data, JSON and errors still print, and failed rows go to stderr |
| `--theme {default,hacker}` | Terminal color and TUI theme preset (overrides `VIR_TUI_THEME`; via `vir-tui >= 2.10.0`) |
| `--restrict SEARCH` | Scope every read mode to the books matching a search expression (see §3.4) |

`--wing NAME` generates a catalog of that virtual library, either on its
own or with `--catalog`. To scope another read mode, use `--restrict` with
a virtual-library expression. Read modes, write operations, and subcommands
cannot be mixed. Flag names that a subcommand itself accepts still work
after that subcommand.

`--exportlt --search QUERY` filters LibraryThing exports. A shelf with no
matching books produces no CSV. Empty search, untagged, and annotation
JSON exports write `[]` to their selected destination. Plain
`--search --ids-only` writes an empty file if requested and sorts by book
ID even with `--desc`. To find the highest ID in scope, use `--search '' --sort-by=-id --limit 1 --format json --fields id`.
Markdown search output follows the requested sort
and streams to stdout if `--output` is omitted. Wing and saved-search
sweeps discard an old generated catalog when its scope becomes empty.

### 3.2 Writes (opt-in)

`--set-from-opf ID FILE` previews importing a Calibre OPF. Apply with
`--apply --backup-dir DIR` and Calibre closed. The import preserves the
destination UUID, requires an existing book, and refuses OPFs that name
protected columns.

Repeat `--batch-set-column`, `--batch-clear-column`,
`--batch-set-identifier`, and `--batch-clear-identifier` to plan several
edits in one pass. Each occurrence is validated before a backup is taken.
An error from the Calibre process check names the probe failure and refuses
the write. EOF during phase 3 review exits 2 before the writer opens.

Use `--remove-entity KIND NAME` to remove an entity and its book links
through the guarded writer.

Book IDs must be integers, author edits require at least one nonblank name,
and `--confirm-remove` requires `--remove-book`. A file I/O error exits 1.
With `--commit-per-book`, a failed book transaction leaves earlier
commits in place and includes their results in the report.

Single-book verbs: `--set-title`, `--set-authors`, `--set-rating` (0 remaps
to a true clear since 3.29.0), `--set-pubdate`/`--clear-pubdate`,
`--set-comments`/`--clear-comments`,
`--set-column`/`--clear-column`, `--add-tag`/`--remove-tag`,
`--set-identifier`/`--clear-identifier`, `--set-series`
(+`--series-index`)/`--clear-series`, `--set-publisher`/`--clear-publisher`,
`--set-tags` (full replace, comma-separated, the complement of
`--add-tag`/`--remove-tag`), `--set-timestamp` (the addition date),
`--set-series-index` (the bare index setter; the book must already belong
to a series), `--set-custom-series-index BOOK_ID LABEL NUM` (a custom
series column's index; NON-NEGOTIABLES labels refused at the door,
issue #186), `--set-languages`/`--clear-languages`, `--add-format`/`--remove-format`,
`--add-format-file BOOK_ID FORMAT FILE` (installs the real file atomically
through the engine; an existing format is refused unless `--replace-format`
replaces it in place; the source is copied, never moved; issue #186),
`--set-cover`, guarded `--remove-book` (dry-run until
`--confirm-remove`), the curation verbs `--rename-entity KIND OLD NEW`
(everywhere, merging into an existing row; `--remove-entity KIND NAME`
is repeatable for several entities in one pass) and `--set-author-sort` /
`--set-title-sort BOOK SORT` (verbatim passthroughs a later
`--set-authors`/`--set-title` recomputes over). Since issue #186 slice E
KIND also accepts a `#label` custom column (the NON-NEGOTIABLES labels
refused at the door), both entity verbs scope through `--entity-ids
ID[,ID...]` (validated against the catalogue; unknown ids abort) or
`--entity-search EXPR` (resolved read-only; exactly one scope, the flags
refuse to travel alone). A blank explicit scope exits 2 before writing.
`--rename-entity` takes `--entity-split`
(the engine's custom-item/tag split) and `--entity-series-preference`
(index assignment on series splits and merges). `--set-author-sort-name
NAME SORT` writes the AUTHOR ROW's sort key (recomputing every linked
book's `author_sort`) and `--set-link-map KIND VALUE=LINK[,VALUE=LINK...]`
writes entity links (an empty LINK clears; unknown values raise). `--remove-format` takes a
disposition: `--format-trash` moves the file into `.caltrash` (restorable
through `run trash --restore`), `--format-permanent` deletes it outright
(the CLI operator's own consent; the plugin gate refuses permanent
deletion exactly like `plan_remove_book`), and the default stays the
historical row-drop with the file untouched. The disposition flags refuse
to travel alone or together (the `--confirm-remove` door, exit 2). Several verbs in one invocation share one `batch()`
transaction. Single-book CLI and TUI mutations exit 1 if Calibre is
running. The unconfirmed remove-book preview remains read-only.

Set mode: exactly one target source per invocation (`--ids`,
`--from-search` resolved read-only, `--from-untagged`, `--from-manifest`,
`--from-pick`;
hand-supplied ids are validated against the library and unknown ids abort
before anything opens writable) feeds any number of id-less `--batch-*`
verbs (`add`/`remove`/`clear`/`set` tags (set = full replace),
`clear` rating, set/clear column, add-column-value, set/clear pubdate,
set title/authors/publisher/languages/series, set series index verbatim,
set a custom series column's index, set timestamp, set/clear identifier,
set cover, remove format; issue #186). Deletion has no
set form. Dry-run by default; `--apply` requires a closed Calibre and a
`--backup-dir` outside the library directory, then runs as ONE
`batch()` transaction. `--commit-per-book` is the non-default escape
hatch and is real: each book is its own outermost transaction, a book
whose verbs failed rolls back alone (its entries report `rolled_back`,
`book_committed: false`), and the pass continues. Backups are
timestamped and the name is reserved atomically before any SQLite work,
so neither a second run nor two concurrent writers can destroy or share
a restore point. Empty-string flag values are refused arguments (exit
2): clearing has its own explicit `--batch-clear-*` verbs, and a blank
`--from-search` expression is refused at the same door before backup or
mutation (the engine strips it into an all-books read, so an
intentional whole-library write needs a meaningful selector).
`--batch-clear-rating` is
legal ONLY with `--from-manifest` naming a VALID, SEALED batch manifest,
and only for the ids that manifest records as imported (the library
NON-NEGOTIABLES bulk-ratings ban, mechanically encoded). The
`#reading_status`/`status`/`date_read` refusal is a shared chokepoint in
the writeops action builders, so the single-book verbs and the TUI are
closed by the same check as set mode. Reporting is per-verb
applied/already-so/failed plus a per-id failure list (it survives
`--quiet` on stderr); `--format json` emits `{target, ids, verbs,
results, committed, dry_run}`. Exit 0 committed/dry-run, 1 failures or
lock, 2 usage.

`--preview` upgrades the set dry run (#214): the same action closures
execute against cquarry's isolated in-memory snapshot
(`WritableCalibreDB.dry_run()`), so the report carries the structured
ChangePlan: per-book old/new field diffs (including engine-computed
fields and the catalogued-path relayout), set added/removed with both
orders, cascaded book ids (changed without being directly targeted),
and the engine's deferred file operations. Calibre must be closed (the
same anchored probe as `--apply`; no backup, because nothing is
written), and the engine refuses an uncheckpointed WAL or a catalogue
that changes mid-pass. Operations outside the engine's preview
whitelist report the typed `unsupported` status; any other row failure
reports `failed`. Exit 0 when every previewed row would apply clean, 1
when a row failed or is unsupported (or a guard refused), 2 usage; the
combination with `--apply` is a usage error. In JSON the `results` rows
carry the snapshot statuses and a `preview` key carries the plan
(`books` keyed by string id, `preferences`/`custom_columns` present and
empty when nothing changed, `file_ops`, `cascade_book_ids`); without
the flag the dry-run text and JSON are unchanged.

`--ids -` reads ids from standard input, separated by lines, spaces or
commas; empty or invalid input exits 2. The same `-` works for `--book` and
for `--ids` on every run verb. `--from-pick` opens the `--pick` screen before
anything is written. Without a terminal it exits 2, and Esc exits 0 with
nothing written (#454).

`--select` needs `--apply` and a terminal. The write rails are checked
first, then the edit runs on the preview copy, and each book it would change
is shown with the question whether to change it. Questions go to standard
error. The edit is then worked out again for the books that were kept. If a
left-out book would still change, it exits 1; if a kept book's changes are
different now, it asks once more. Only then is the backup made and the batch
written. The end of input, `q`, or no kept book exits 0 with nothing
written. JSON gains `left_out` (#448).

Text diffs in `--preview` and `run edit` show added and removed list items,
cut long text around the change, and color the changed part on a terminal.
The JSON plan holds the full values.

### 3.2.1 Library-schema writes (saved searches, custom-column CRUD)

Saved search delete and rename dry runs check that the source exists.
Rename also checks that the destination name is available.
`--column-is-multiple` is valid with `text` and `composite` only.

`--saved-search-add NAME EXPR` / `--saved-search-delete NAME` /
`--saved-search-rename OLD NEW` manage the saved searches Calibre's GUI reads,
riding cquarry 1.24's typed `set_preference` writer (one `preferences` row,
payload validated by key before anything lands).
`--add-custom-column LABEL NAME DATATYPE` (with `--column-is-multiple` for
text and composite) and `--remove-custom-column LABEL` are the calibredb
schema-CRUD parity verbs over cquarry's column DDL: creation mirrors
upstream's `create_custom_column` DDL-for-DDL and sets Calibre's
`update_all_last_mod_dates_on_start` (the next GUI start refreshes every
book's last_modified), and deletion only FLAGS the column
(`mark_for_delete`) for the purge Calibre runs at its next start. A label
ending in `_index` is refused at the argument door: Calibre reserves that
suffix for a series column's index.
`--vl-add NAME EXPR` and `--vl-edit NAME EXPR`
manage virtual-library expressions through the engine's typed
`virtual_library_add` wrapper: the expression is validated
upfront -- the dry run compiles it against the real library and the
engine revalidates against the candidate table at apply/preview -- the
`*`-prefix reserved for temporary GUI virtual libraries is refused, and
`virtual_lib_on_startup`, `virt_libs_order`, and `virt_libs_hidden` sync
inside the engine's transaction on add-over-rename, rename, and delete.
`--vl-replace` opts into overwriting an existing name (the door refuses
the modifier alone).
`--vl-rename OLD NEW`, `--vl-delete NAME ...`, the layout verbs
(`--vl-hide`, `--vl-unhide`, `--vl-order`, `--vl-startup`,
`--vl-startup-clear`, `--vl-layout-reset`), and `--vl-import FILE` run the
engine's `plan_virtual_library_changes` / `apply_virtual_library_plan` pair.
A rename rewrites every `vl:` reference in other definitions and saved
searches. A delete is refused while something outside the same command uses
the library, and it never removes a book. An import file is a `--vl-export`
file, optionally with `rename` and `delete`; `--vl-mode {merge,replace}` and
`--vl-conflict {error,keep,overwrite}` set the policy, the resulting set must
be valid as a whole, and it applies in one transaction or not at all. Every
`--vl-*` dry run and receipt lists the definition, membership, and layout
changes (`changes` in JSON) with a plan id, and a nonblank `--vl-expect PLAN_ID` refuses
a change whose id differs from the one reviewed. A name that starts or ends
with a quote is outside the planner's rules, so its rename or delete uses the
one-definition writer, and only while nothing refers to it.
`--hierarchy-add CATEGORY`,
`--hierarchy-remove CATEGORY`, and `--hierarchy-separator CATEGORY SEP`
manage Calibre's hierarchical categories (the `categories_using_hierarchy`
and `categories_hierarchy_separators` rows); the separator must come from
Calibre's own vocabulary, setting it names a category that is not yet
hierarchical too, and `.` removes a stored override because it is the
default. A hierarchy preference row that is not a list of category
names or a category-to-separator map is refused (exit 1) rather than
coerced, and removing a category that is not hierarchical refuses at
`--apply` as it does at the dry run. Each library-wide invocation runs
one schema or preference write (both hierarchy rows for
`--hierarchy-remove` and `--hierarchy-separator`, in one batch).
`--set-column-meta LABEL` updates a custom column's schema metadata
(at least one of `--meta-name`, `--meta-editable YES/NO`,
`--meta-display JSON`; the NON-NEGOTIABLES labels are refused at the
door; issue #186 slice D). `--user-category-add NAME` with repeatable
`--user-category-member 'SEARCH@LOCATION'` and `--user-category-remove
NAME` manage Calibre's user categories, and `--grouped-term-add NAME
LOC[,LOC...]` / `--grouped-term-remove NAME` manage grouped search
terms; all four ride the engine's typed `set_preference` validation
(a malformed row is refused, never coerced) and the same rails.
Combining it with a book verb or set-mode
source is a usage error. The write rails apply (dry-run by default, `--apply` with the closed-Calibre
guard and an out-of-tree timestamped backup, exit 0/1/2). `--preview`
(#214) runs the schema verb against the same isolated engine snapshot as
the set dry run and renders the plan's preference and custom-column
diffs. `--format json` works for the dry run, `--preview` and `--apply`. The
closed-Calibre probe applies, nothing is written, an engine-time
refusal such as a duplicate column label reports the typed failed row
(exit 1), and `--preview` refuses `--apply` (exit 2). The rename resolves
the old name exactly then case-insensitively and refuses to overwrite an
existing name, where upstream's `saved_searches add` silently replaces; the
column doors refuse the NON-NEGOTIABLES labels (`#reading_status`, `status`,
`date_read`) at the argument layer, because deleting the column is the
biggest write to it there is. The shared check ignores surrounding
whitespace, a leading `#`, and letter case. An empty removal label is a
usage error.

### 3.3 Read-surface output guard

File output for `--export`, `--search`, `--catalog`, standalone `--wing`,
`--audit`, `--export-annotations`, `--search-annotations`, `--notes-show`, `--notes-search`, `--exportlt`,
`--facets`, `--categories`, `--vl-report`, `--vl-compare`, `--vl-export`,
`--show-card`, and `--fts` goes through `cquarry_cli/output.py`. The same guard applies to
the JSON file output of `--stats`, `--analytics`, `--format-stats`,
`--health`, `--recent`, `--series`, `--fts-status`, `--identifierless`,
`--trash`, `--wings`, `--vl-info`, `--tags`, `--notes`, `--book`, `--entities`, `--reading-progress`,
`--columns`, and `--info`. The database path and its SQLite sidecars
(`-wal`, `-shm`, `-journal`) are refused before anything opens, with
symlinks resolved on both sides, so a link that lands on the database
or a sidecar refuses exactly like the real file. The directory-target
exporters additionally refuse the library tree: the root and anything
inside it, again with symlinks resolved on both sides and the refusal
fired before any directory is created (their stale-file sweep would
write and delete inside the library; a sibling whose name merely shares
a string prefix stays legal, containment compares path components). A
refusal is an argument error: exit 2, nothing written. `run export` and
`run catalog-epub` / `run catalog-bibtex` apply the same library-tree
rule during planning. A catalog selection with zero matches exits 0: with an `--output`,
the destination is validated (a refused target still exits 2, nothing
written) and any existing file is replaced with the empty header-only
catalog, so a stale report never outlives its query; without an
`--output`, stderr carries the no-books notice and nothing is written. Empty search and annotation reports still
use the destination guard. Empty CSV search output includes its header.
Regular file outputs use a unique temporary file and replace the destination
only after the writer closes cleanly. The null device can discard a report. This is
the last mile of the §4 read-only guarantee: the SQL layer opens
`mode=ro`, and the output layer can no longer clobber the database from
the write side of a report.

### 3.4 The restrict view (Phase 19)

`--restrict SEARCH` resolves once, read-only, through the search engine
(virtual libraries compose as `vl:Name`), and every read mode then
computes over that id set only. Mechanically it is a `RestrictedView`
(a read-only `CalibreDB` subclass sharing the open connection) whose
collection methods filter: analytics functions, integrity predicates,
and the series rollup run unchanged over the restricted universe, so
cquarry still derives every stat and the frontend only scopes inputs.
The two SQL-level aggregations (entity counts, format stats) are
recounted from the scoped rows and merged with the real rows'
secondary columns. Book-level audit classes and the FTS staleness
report follow the restriction; library-shape classes (orphan dirs,
malformed paths, root strays) always report globally against the
origin database, since they belong to no restriction. `--restrict`
with write verbs, the run verbs, `--book`, `--show-card`, `--id`, or the notes modes
(`--notes`/`--notes-show`/`--notes-search`: entity notes hang off
fields, not books), `--relations` (the catalogue covers the whole library), or `--vl-export` (definitions belong to the whole library) is refused (exit 2): write targets are chosen by
`--ids`/`--from-search`, and explicit ids are not a set to narrow.
The annotations search composes: `RestrictedView.search_annotations`
intersects the engine's `book_ids` with the view. The refusal covers the run
subcommand specifically because its dispatch precedes the read-
surface refusal gate in `main()`. An unparseable expression exits 1, matching
`--search`; an empty result is a valid (empty) universe, not an error.

### 3.5 Full-text content search (Phase 19)

`--fts QUERY` searches the extracted plain text Calibre keeps in the
`full-text-search.db` sidecar (the plain `books_text` table; the FTS5
index tables are unqueryable outside Calibre). The match goes through
cquarry's `search_book_text` (case- and accent-folded substring
semantics, one hit per book naming its matching formats). `--fts-status`
and the tail of every `--fts` run report index staleness in separate
classes: never indexed (a text-capable format with no `books_text`
row), indexed empty (zero extracted text, no error), extraction errors
(`err_msg`), and stale-queued (the sidecar's `dirtied_formats` queue).
The extractor format set is deliberately conservative: formats outside
it are never reported as never indexed. A missing sidecar is the
"never indexed everything" case with a prose note, never an error.


### 3.6 Acquisition and integration behavior

`run add --empty` reports an engine plan refusal, such as an occupied
book directory, with exit 1. JSON previews carry a failed plan row with
the engine's explanation.

Phase 1 skips reserved directories below the acquisition root and checks
`--bindery-report` against the database and its sidecars. Phase 2 records a
staged repair as applied only after its file is in place. A matching
`#source` default still satisfies the import when the provenance stamp can
be confirmed. Phase 3 validates answer types before opening the writer,
including a non-empty list of strings for `fixes.authors`.

If a consented EPUB is already clean when phase 2 rechecks it, the
manifest records the repair as satisfied before removing the consent.
The import can resume after a later database failure.

Phase 2 downloads metadata after commit for approved imports that have a
stamped ISBN and no recorded download outcome, provided Calibre is closed.
Pass `--no-download` to defer every pending download. A signed
`metadata_download` decision with `detail: deferred_to_phase3` defers
that file and is linked to its imported book ID. The recorded outcomes
keep completed work from repeating on resume.

Metadata downloads and backfill accept unroled creators and creators with
the author role (`aut`). An OPF with only non-author contributors leaves
the existing authors in place.

Database restore uses the explicit target's metadata sidecars and can plan
or apply when its database is corrupt or missing. Apply requires Calibre
closed. When cquarry reports conflicting entity links, preview and apply
name the values, their first carrying book IDs, and the engine's selection.
Data-file add and rename conflicts return exit 1 and include
`plan`, `result`, and `detail` in JSON mode.

Headless verbs report tool timeouts as runtime failures. Convert,
polish, backfill, and FTS enable check required executables before
backing up the database. Polish skips unsupported books. Empty OPF
queues still produce JSON when requested. News requires a positive
timeout and installs an edition only after its fetch completes. FTS reindex
passes at most 100 queued book and format pairs to Calibre per call and
reports the failed span if a call fails.

---

### 3.7 Operation descriptions and scoped reads (5.13.0)

`cquarry --help operations` prints `cquarry-operations/1`: every read mode, write
flag, `run` verb, intake command and scoped operation with an ID, version,
summary, effects, input schema and result contract. The `cli` entries are
derived from the parsers and dispatch tables, promise nothing about results
beyond exit codes, and describe the most an operation can touch. Printing them
opens no library, reads no plugin and has no side effects.

`cquarry_cli.scoped.ScopedLibrary` answers `scope.describe`, `books.list` and
`books.get` for books its owner chose by UUID, ID, search or virtual library.
Requests and answers follow the published schemas; an answer is a
`cquarry-outcome/1` object with `operation`, `version`, `status`, `data` and
`problems`. Rules:

- Exactly one selector, never blank, unknown or empty. `metadata.db` must be a
  regular file, not a link, and the library must have an identity.
- Before every read the scope is checked against the database. After a change
  the selection is made again and intersected with the original books by ID and
  UUID, so it never grows. A different library ends the scope.
- Handles are random, belong to one scope, and never contain an ID or UUID.
- No path, ID, search expression, SQL or `CalibreDB` object is reachable by
  name, and errors carry only the exception's type.
- It has no command-line door and no server, and doesn't isolate code in the
  same process.

## 4. What CalibreQuarry Is Not

- **Library management.** Calibre remains the full library manager. CalibreQuarry provides terminal reports and explicit maintenance commands.
- **Read-only by default; writes are explicit, opt-in verbs only.** Every read mode (`--catalog`, `--stats`, `--search`, `--export`, …) opens `metadata.db` strictly `mode=ro`. Single-book edits, set mode, schema changes, and native library writes route through cquarry's separate `WritableCalibreDB` module. Acquisition, integrations, intake commands, and approved plugins have their own gates described in §3, §5, and §6.
- **File conversion and editing.** `run convert` drives `ebook-convert` and
  registers the output through cquarry. `run polish` drives `ebook-polish`.
  The intake commands in §5 handle package, navigation, and metadata
  edits for acquisition.
- **Not a server.** It has no web interface, and the read surface has no network access. Four verbs touch the network: `run backfill` at `--apply` and `run phase2` after commit when downloads are enabled (both drive the external Calibre tool `fetch-ebook-metadata` per book), `run news` at `--apply` (its `ebook-convert` recipe fetches; the anti-bot caveats are on the verb's help page), and `run cover-source` at `--apply` (only the URLs the caller supplied via `--url`; no search API). The fifth in-package fetch seam is the plugin host's declared `network` capability (`plugin run` on a network-capable plugin): §6's gate, every fetch http/https-only and logged, never a search surface. Everything else runs entirely offline.

Intake commands follow the read and apply contracts in §5.

---

## 5. Intake and integrity commands

`cquarry validate --db PATH` and `cquarry reconcile --db PATH` accept the
same database argument as the top-level forms. Reconcile requires
`ebook-meta`, `exiftool`, and `djvused` for reads. Apply also requires
`calibredb`. A reconciliation scan reads book metadata, comments, and format paths through cquarry's read APIs. The deprecated `reconcile --force` option is accepted for existing scripts and warns on stderr.

Recursive DRM and PDF scans inspect files. Leading hyphens in file names
and stamp values pass through to the file and metadata tools. EPUB
normalization accepts prefixed package, manifest-item, and spine elements,
and accepts either quote style for the Dublin Core namespace binding.
Stamp evidence reads the package declared by the EPUB container.
`stamp intake` and `stamp drive` take either a folder or `--staged RECEIPT`,
and record the files they stamped in that receipt.
`stamp drive --results` and `stamp intake --results` require an out-of-tree
file path and create its parent directories. An unusable destination discovered before
stamping exits 2. A failed report write after stamping exits 1.
`validate` requires a JSON object when it loads a taxonomy.

Reconcile and `run flush` share one file-write contract (`stagedwrite.py`,
#386). External tools never open a library file for writing. Each file is
copied into a stand-in library inside `--backup-dir`, edited there, and
compared with its original by `content_proof.prove()`:

- EPUB: every member except the package document, NCX and declared cover must
  be identical. The manifest, spine and guide must match, and the NCX apart
  from its book id.
- MOBI, AZW3, AZW, AZW4 and PRC: every record except the header's metadata
  block and the cover images must be identical.
- PDF: the `check pdf-pair` result must be `identical` or `preserved`.
- DOCX, ODT, HTMLZ and TXTZ: only the metadata member and cover may differ.
- DJVU: page data must be identical, and annotations apart from the metadata.

A copy that fails the comparison, or a format without one, is `held`. A tool
or install failure is `failed`. Neither changes the library file. A proven
copy is installed by the engine's `replace_format_file` with both digests
checked, one transaction per file, after checking again that Calibre is
closed. If the embedded cover would become smaller, or only recompressed, the
file keeps its own. The `file-write/1` receipt records each file's result,
digests, proof and kept original, and is saved after every group.

Reconcile normalizes and verifies sibling EPUBs of drifted MOBI-family files.
After embedding, reconcile and `run flush` normalize dates, identifiers,
and NCX UIDs in one archive pass per EPUB. Commented markup is ignored,
and a rewrite keeps one member per ZIP name using the last entry's
contents. A changed archive is replaced atomically with its permission
bits preserved. An already-canonical archive needs no normalization write.
PDF repair verifies the page count before accepting a rebuilt file.
The stampers reserve separate backups and restore an original if its
stamping or read-back tool times out.

These commands ship in the `calibrequarry` wheel. The acquisition phases
and stamp driver call their implementations directly. They still use the
external tools listed in the [command reference](docs/companion-scripts.md).
Each command exposes its flags and exit codes via `--help`; machine help
lists the same flags and exit contracts under `intake`. EPUB metadata writers
hold files with protection or signatures, ambiguous member or package identities,
or archives beyond inspection limits. Reconcile and `run flush` hold the book-level
embed if its EPUB sibling is unsafe to rewrite. Flush JSON includes a `held`
list with `book_id`, `format`, `reason`, and `detail` when files are held, a
`files` list with every result, `still_differs` for fields the read-back found
unchanged, and the `receipt` path.
Reconcile and the
stamp commands reject explicitly blank `--backup-dir` values with exit 2.
An omitted reconcile backup path uses its state directory default.

| Command | Contract |
|---------|----------|
| `audit drm` | Read a library or directory and classify protection, benign encryption, residue, and unreadable files. Active Standard encryption that qpdf cannot classify and inconsistent or unverifiable EPUB encryption declarations are `UNVERIFIED`, exit 1, and exclude the file from phase-1 approval. Font obfuscation is benign only when a recognized scheme names an existing resource that the package declares as a font. Optional CSV. |
| `check pdf` | Run the PDF/DJVU battery. Keep valid PDF page counts from qpdf warning exits and use them to sample the text layer. Optional JSON. |
| `check pdf-pair` | Compare a source PDF with a candidate, read-only. Page objects come from `qpdf --json`; Flate streams are hashed decompressed and object numbers are ignored, so a rebuild without content changes matches. Also compares catalog entries (bookmarks, forms, page labels), text from `pdftotext`, and pages rendered by `pdftoppm`. Info and XMP metadata are reported apart. The result is `identical`, `preserved`, `changed` or `unproven`; only the first two exit 0. Without page structure for both files the result is never better than `unproven`, whatever the text and renders show. The `pdf-comparison/1` receipt holds both SHA-256 digests, tool versions, coverage limits and its own digest. |
| `screen` | Check files for library duplicates, batch duplicates, and related-title advisories. Optional JSON. |
| `reconcile` | Compare the database to embedded metadata. Apply rewrites actionable drift, reports format-limited AZW3/MOBI fields, normalizes EPUB dates, identifiers and NCX UIDs, verifies read-back, and corrects stored format sizes. Requires Calibre closed. Files are edited on copies and replaced one at a time once proven. A database backup is taken before writes, under `$XDG_STATE_HOME/calibrequarry/backups` (default `~/.local/state/calibrequarry/backups`) or an out-of-library `--backup-dir`. |
| `validate` | Check database integrity and flag stored placeholder ISBN-10s as `INVALID_ISBN`. Taxonomy and strict identifier checks are optional. `--format json` emits `db`, `taxonomy`, `errors`, `warnings` and `passed`. Findings have `code` and `message`, plus a `suggestion` when requested and available. `--output PATH` uses the report guard. Phase 3 looks for the taxonomy beside the target database. |
| `stage plan DIR...` | Inventory download folders, read-only. Writes `intake-plan/1`: each ready file's path, format, size, SHA-256 and staged name, the held files with a reason (`partial`, `active`, `empty`, `incomplete`, `symlink`, `unreadable`, `name`), and the excluded paths. Folders inside a Calibre library, overlapping folders, and a workspace inside a searched folder are refused. `_quarantine`, `_stamp_backups` and `completed` folders are skipped, as in phase 1. Exits 1 when files are held. |
| `stage apply PLAN` | Copy the planned files into `WORKSPACE/DATE-intake/files` and write `intake-receipt/1` beside it. Each copy is verified; a source that no longer matches the plan fails, and an existing name is never replaced. Resumable. `--relocate` also archives the originals. |
| `stage check RECEIPT` | Compare the batch with its receipt; exits 1 on a changed, missing or extra file. `--accept` records changed files only. |
| `stage archive RECEIPT` | Preview, or with `--apply` perform, the move of verified originals into `originals/N/` in the batch. `--manifest FILE` limits it to files covered by that manifest's import receipt. |
| `stamp evidence` | Extract read-only metadata and evidence. If the front yields no ISBN, scan the last two unread EPUB spine documents or PDF pages. PDF tail discovery uses `pdfinfo` when installed. Known placeholder ISBN-10s are omitted from snippets. ISBN snippets normalize typographic dashes and spaces while preserving the original excerpt. Each row also has `labeled_isbns`, a list of `{label, raw}` pairs in scan order. The values preserve the printed label and ISBN spelling, including equivalent values printed under different labels. Format-prefixed labels (EPUB/PDF/Print/Electronic/Hardcover/Paperback/Trade Paperback/Kindle ISBN) keep their format word, and parenthetical qualifiers (ISBN (EPUB), ISBN (13), ISBN (pbk.)) stay inside the label (issue #322). The field is empty when the scan finds no labeled ISBN and makes no edition or validity decision. `--copyright-doc` also reads every EPUB spine document whose file name says copyright (`copy` or `crt`) and lists them in the row's `copyright_docs`; a named document missing from the archive is skipped, and a document is listed once. When the scans still come back empty, one widen arm reads EPUB spine documents whose file name carries a split-numbered fragment (a `dummy_split_NNN` conversion artifact that can carry the copyright page's ISBN block while sitting outside every named window, issue #280) and lists them in the row's `split_docs`. If an EPUB still has no evidence, the unread spine documents and then the archive's other HTML files are checked by their text, and recognized copyright pages are listed in `copyright_scan_docs` (issue #361). A PDF with no evidence reads its last six unread pages. `front_alts` lists the image alt texts of an EPUB's front documents (issue #343). |
| `stamp epub` and `stamp pdf` | Preview or apply metadata stamps and verify the result. Apply requires an out-of-tree backup directory. EPUB stamping verifies a staged candidate before replacing the original. PDF stamping puts the backup back when the write or its verification fails. |
| `stamp drive` | Validate a stamps map (coverage, blank values, ISBN check digits) before any stamp, run each format's stamp command and write a result ledger outside the target directory. The ledger is one envelope: `stamps_file`, `target_dir`, `backup_dir`, `apply`, `format_filter`, `loaded`, and the `done` (file names), `failed` (`{file, detail}`), and `skipped` (`{file, reason}`) lists. |
| `stamp intake DIR` | Preview embedded title and author stamps for top-level EPUBs and PDFs. The files' metadata must corroborate the seeds from `ebook-meta`. EPUB ISBNs come only from the package identifiers. Check digits and the ISBN-13 978/979 prefix are required. Equivalent ISBN-10 and ISBN-13 spellings count as one edition and prefer the embedded ISBN-13. Distinct editions leave the ISBN field alone and appear in `findings`. Apply requires an out-of-tree `--backup-dir`; a file changed since its seed read fails its row. The rail and tool checks (missing `ebook-meta`, or `exiftool` when PDFs are present) run before the scan, so a mis-flagged invocation is an immediate setup refusal (issue #322), and stderr carries `[i/N]` scan progress. The out-of-tree ledger uses the drive fields with `stamps_file: null` and adds `findings` (`{file, detail}`). Exit 0 for completion, 1 for read or stamp failure, 2 for setup errors. |

The [migration guide](docs/companion-scripts.md) maps the retired paths to
these commands and to cquarry-plugins.

## 6. The plugin system (3.94.0)

Machine help lists each plugin command's arguments in
`plugin.verb_details`. `plugin.verbs` remains the list of verb names.

`cquarry plugin` manages git-sourced plugins over a registry. A plugin
declares itself in a `cquarry-plugin.toml` manifest: schema 1; a name equal
to its directory; an X.Y.Z version; an api_version targeting this host's
plugin-API contract (integer, currently 4; backwards-compatible with 1-3); a license; capabilities a
non-empty subset of `read`/`write`/`network`; a `module:function` entry
resolved under the plugin directory: a single file, or, since 3.96.0, a
package root (`submodule_search_locations` is the plugin directory, so
`from . import sibling` resolves against it; single-file plugins are
unchanged); a description; `[requires]` floors for cquarry and calibrequarry
(each `>=X.Y.Z`); and an `[upstream]` provenance block. A source with one
manifest at its root is a single-plugin source; several manifests one level
deep make a multi-plugin source. Classification is by discovery, never by
configuration.

- A manifest may describe its verbs (host 5.12.0). `[verbs.NAME]` needs a
  `summary` and `effects`, a list from `library_read`, `library_write`,
  `network`, `file_write` and `config_write`; the first three need the matching
  capability. `scope` is `none` (default), `optional` or `required`.
  `[verbs.NAME.input]` is an object schema with `properties` and `required`.
  A property has a `type` (`string`, `integer`, `number`, `boolean` or
  `array`), and may have `description`, `default`, `enum`, `minimum`,
  `maximum`, `items`, `flag` (default: the name with `--`), `separator` (one
  joined value instead of a repeated flag) and `selects` (`ids` or `search`,
  the option that chooses the books). Unknown keys and values that don't fit are
  refused with the manifest. Reading a declaration never loads the plugin.
  Since 5.13.0 a verb may also have a `version` (whole number, default 1) and an
  `output` schema. A declared verb runs with the capabilities of its effects
  only, an undeclared one next to it can only read, and verification fails when
  declared and registered verbs differ.
- The registry (`~/.config/cquarry/plugins.json`) and the approvals ledger
  (`~/.config/cquarry/plugin-approvals.json`) are the durable records; the
  clone cache lives under `~/.config/cquarry/cache/`. Invalid stores and
  missing installed manifests produce an error. Removing a registered Git
  source also removes its verified cache clone. The base
  directory moves with `CQUARRY_PLUGIN_HOME` (the suite's isolation seam).
- Verification accepts a JSON object with a `probes` array of command
  strings. Quoted arguments remain together. Each probe runs against a
  fresh scratch library. Registration and each probe use temporary plugin
  configuration and cache directories. The host records the probe's
  exit status and removes its scratch files when verification ends.
- With no registered sources, `plugin update --all` prints how to add
  one and exits 0.
- Plugin payloads must use regular files and directories. Replace
  symbolic links in a plugin payload with regular files before
  verifying, installing, or running it.
- Refreshing a registered Git source with `plugin add --force` or
  `plugin update` restores its previous checkout if discovery or
  an installed plugin's approval fails, or if an installed plugin
  has disappeared upstream. Remove an obsolete plugin explicitly
  before retrying a refresh that removes it.
- Three version gates check fail-closed at add, install, update, verify,
  and run, each naming the version found, the floor required, and the fix:
  `api_version` against the host contract, `requires.cquarry` against the
  engine the process actually imported (its `__version__` or `VERSION`), and `requires.calibrequarry`
  against this host.
- Write-capable plugins install, update, and run `--apply` only on a
  recorded approval whose payload sha256 matches the live payload (any
  change re-gates; no flag bypasses it). `plugin verify` is the test run:
  manifest checks, floor gates, load, and the manifest's `[verify]` probes
  plus any `--spec` JSON probes, each a dry run against a scratch library
  built from the canonical schema without calibre binaries.
- Plugin writes ride the same seams as this CLI's own verbs (the WriteGate
  over the writeops action factories and `run_write_batch`: dry-run
  default, backups, the closed-Calibre guard, FORBIDDEN_COLUMNS refused by
  label). Contract 4 expands `PlanGate` to cover the full `writeops`
  factory set plus `delete_files="trash"` on `plan_remove_book` (refusing
  permanent deletion at the plugin gate). Reads get the context-managed
  read-only database, the library root, `library_key()` (UUID first,
  path-hash fallback), `cache_dir()`, `open_output()` (guarded against
  overwriting `metadata.db`), host `vir-tui` `progress()`/`page()` hooks,
  and `format_paths(book_id)`, which maps formats to paths from the engine's
  `get_formats(book_id)` records. `config_path()`, `load_config()`, and
  `save_config()` manage per-plugin JSON settings. Network is declared and logged. The
  trust boundary is procedural, not a sandbox (Python plugins load
  in-process); the gates make accidents hard and the records complete.
- Plugin API 4 on host 3.103.0 adds planning actions for format replacement,
  native page counts, custom series with an index, and empty series books.
  These commit through the usual WriteGate backup and closed-Calibre checks.
  `network.fetch_bytes` reads raw response bytes with a caller-supplied limit
  and timeout through the same logged network capability gate.
  `network.fetch` returns text and refuses a response over 10 MiB unless the
  caller passes another `max_bytes` (5.0.3).
- Host 4.1.0 adds `PlanGate.plan_update_path(book_id)` for repairing a
  library path through the standard write gates. Plan factories that
  emit progress accept `quiet=True` to suppress their action messages.
  Use this with `WriteGate.apply(quiet=True)` for JSON reports.
- `plugin list --format json` includes `live_payload_sha256`, `re_gated`,
  and `floor_error` alongside the registry and approval fields for each
  readable installed plugin. `floor_error` is null when requirements are met.
  `operations` lists the verbs with typed input and output, or is empty with
  the reason in `operations_unavailable`. No plugin code is loaded for it.
- `plugin run` requires an installed plugin. Registered source plugins can
  still be verified and installed by name. Different sources with the same
  cache name are refused, including during forced rediscovery.
- Host 4.1.2 accepts `quiet=True` on every planning factory. Plugin and
  cover-source fetches follow only HTTP and HTTPS redirects. Runtime
  version floors compare zero-padded release numbers and recognize
  pre-release, development, and post-release versions.
- Host 4.1.8 accepts `restrict_to_book_ids` on
  `PlanGate.plan_rename_entity`. A list limits the rename to those books
  and requires cquarry 2.0.0 or newer. An empty list selects no books.
  Omit the argument or pass `None` for a whole-library rename.
- Host 4.21.0 adds the notes sidecar seam (issue #113 seam 3, cquarry
  >= 2.15.0): `PlanGate.plan_notes(normalize_colnames, nfc_normalize_docs,
  set_notes, repoints, gc_resources)` returns the `writeops.NotesWriteOp`,
  NOT a (label, action) pair -- the notes lifecycle dispatches through
  Calibre's own interpreter (a shipped `calibre-debug` runner; the
  `notes_fts` triggers need Calibre's compiled tokenizer) outside
  `WritableCalibreDB`, so `WriteGate.apply()` refuses the op and
  `WriteGate.apply_notes(db_path, op, backup_dir=...)` executes it behind
  the rails: the out-of-tree backup directory receives the engine's
  timestamped `.calnotes` snapshot (the transaction boundary for this
  surface), the closed-Calibre guard holds, exit 0/1/2, and a read-back
  verification mismatch exits 1 with the retained snapshot's
  `NotesWriter.restore()` path. `WriteGate.dry_run_notes(db_path, op)`
  previews per-op rows with no rails (a read); it rides the write gate
  (an `--apply` pass), so a plugin's own dry-run report previews through
  its read seam instead (the engine's `NotesWriter` over `context.db`).
  The door refuses explicit
  `set_notes`/`repoints` directives naming the FORBIDDEN_COLUMNS labels
  and an empty op; the whole-sidecar maintenance passes (NFC rewrites,
  colname renames, resource GC) are exempt, since they never write a
  column value. Additive methods, no api_version bump: a plugin
  requiring the seam floors `requires.calibrequarry >= 4.21.0`.
- Host 4.20.0 adds `restrict_to_book_ids` on `PlanGate.plan_remove_entity`
  (mirroring `plan_rename_entity`); a `#label` custom column is a valid
  entity kind at the gate, and the slice-E leftovers land as CLI verbs
  (`--set-author-sort-name`, `--set-link-map`) plus `run refresh-sizes`
  (the stored-size resync, dry run counting the rows that disagree with
  the disk). Additive, no api_version bump.
- Host 4.18.0 adds `PlanGate.plan_set_tags` (full replace),
  `plan_set_timestamp`, `plan_set_series_index`, `plan_set_cover_image`
  (the real-image writer the boolean `plan_set_cover` flag complements),
  and `plan_remove_cover` (issue #186 slice C). Additive methods, no
  api_version bump.
- Host 4.16.0 adds `PlanGate.plan_add_format_file(book_id, fmt, source,
  replace=True)` (the real-file install the engine copies atomically) and
  `delete_files="trash"` on `PlanGate.plan_remove_format`, the same
  recovery-only disposition `plan_remove_book` carries (permanent
  deletion is refused at the gate; the CLI flag is the operator's own
  consent). Additive methods, no api_version bump: a plugin requiring
  them floors `requires.calibrequarry >= 4.16.0`.
- Exit contract: 0 clean; 1 a refused gate (an unapproved or re-gated write
  plugin, a floor block, a failed verify or probe, a dead source); 2 usage.
  The proof-of-concept ports live in the GPL-3 `cquarry-plugins`
  repository, which this MIT host never imports (the Phase 21 lane law).
