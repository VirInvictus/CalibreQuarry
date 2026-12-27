# CalibreQuarry Roadmap

What's done, what's next. Updated as of v5.14.0.

**Minimized 2026-09-29 (the cquarry precedent), re-applied 2026-11-24.** Phases
1-19, the maintenance sweeps, and every audit wave are shipped; their full
findings-ledger text is preserved in git at the tree of commit 0d9b45f (the
last full ledger) and the release-by-release record is `patchnotes.md`. The
Phase 20 and Phase 21 blocks were collapsed into the ledger on 2026-11-24;
their full text is preserved in git at the tree of b8c89bb (the last full
phase blocks). This file keeps the ledger and the open work; the decisions
and standing rulings live in the [programmer contracts](docs/programmer-contracts.md#decisions).

Standing rules, unchanged:

- **Version sync is test-guarded** (`tests/test_version.py`): VERSION ==
  pyproject == `__init__`, the spec's cquarry floor line, the newest patchnotes
  heading, and this file's "Updated as of" stamp all move together.
- **Frontend-only split.** Shared database APIs belong to cquarry.
  Database write verbs use `cquarry.write`. The separate `compress_pdf`
  plugin uses the host's guarded format replacement action.
- **The NON-NEGOTIABLES hold at every door:** `#reading_status`, `status`, and
  `date_read` are refused by label in single-book, set, and run verbs
  (`writeops.FORBIDDEN_COLUMNS`).
- **The write rails:** closed-Calibre guard (anchored `pgrep ^calibre`,
  fail-closed on probe trouble), mandatory out-of-tree timestamped backups,
  dry-run default, exit 0/1/2 (argparse misuse is 2 before validation), one
  `batch()` per pass, HMAC-sealed acquisition manifests.
- **Skill sync is floor-not-ceiling:** the phase-1/phase-3 skills (in
  `~/docs/Calibre Library/.claude/skills/`) are synced in the same release as
  any behavior change they touch, predicted or not.

## Completed phases (ledger)

- [x] **Crash recovery for every file change (v5.14.0, 2026-12-27)**. The engine floor rises to cquarry 3.5.0, every write door names `run recover`, `--quiet` is consistent across the run verbs, and `run add` opens the library once (#444, #446, #459).

- [x] **Honest reports (v5.13.3, 2026-12-27)**. Refused virtual-library reports keep the old output file, audits name the checks they skipped, full-text evidence lists its matches, and `--stats` follows the library's tag separator (#430, #431, #437, #438, #440, #443).

- [x] **Files and paths (v5.13.2, 2026-12-27)**. A failed PDF stamp puts the original back, stamp lists are checked whole before the first write, `run refresh-sizes` stays inside the library, and the plugin gate writes generators and refuses self-editing plugins (#432, #434, #439, #441, #442, #447).

- [x] **Exact selections (v5.13.1, 2026-12-27)**. Blank selectors and plan ids are refused, and an edit plan keeps series numbers it doesn't mention (#427, #429, #433, #435, #445).

- [x] **Scoped reads and typed operations (v5.13.0, 2026-12-27)**. `ScopedLibrary` answers typed reads for a fixed set of books, `--help operations` describes every command in one form, and plugin verbs can declare their output and are held to their effects (#399, #402, #404).

- [x] **Batches and plugins in the TUI (v5.12.0, 2026-12-27)**. The menu's Workflows section takes an intake batch through review, signing, import, curation and phase 3, and previews and applies plugins, all through the existing commands (#381, #382).

- [x] **Book card (v5.11.0, 2026-12-27)**. `--show-card` shows one book with its formatted description, and the `book_card` settings choose its other fields. Covers wait for image support in vir-tui (#362 stays open).

- [x] **Batch status and resume (v5.10.0, 2026-12-27)**. `run status` reports every stage of an intake batch and the next step without writing. `run phase3 --resume` repeats only results that no longer hold (#379).

- [x] **Curation plans for phase 3 (v5.9.0, 2026-12-27)**. `run phase3 --export-plan` and `--plan` turn a batch's curation into explicit decisions that are previewed, applied in one transaction and kept in the receipt (#378).

- [x] **Staged intake folders (v5.8.0, 2026-12-27)**. `stage plan`, `apply`, `check` and `archive` turn download folders into a checked batch with a receipt, and phase 1 and the stampers take that batch with `--staged` (#377).

- [x] **Staged reconcile and flush writes (v5.7.0, 2026-12-27)**. External metadata writers edit copies, each copy is compared with its original before the library changes, and every file gets a receipt. `run recover` settles interrupted writes, and the engine floor rises to 3.4.0 (#386).

- [x] **PDF comparison (v5.6.0, 2026-12-27)**. `check pdf-pair` compares a source PDF with a rewritten copy page by page and writes a receipt bound to both files (#380).

- [x] **cquarry 3.0.0 adoption and the FTS coverage check (v5.5.0, 2026-12-26)**. The engine floor rises to 3.0.0 and the genre report drops its migration-window filter (#421); `--fts --fts-evidence` reports whether a no-matches answer can be trusted, capped by `--fts-max-books` (#422); intake requires Bindery 1.36.1 and the lossy mirror keeps `inline_dead_font_faces_stripped` structural (#423).

- [x] **Edit many books from a plan file (v5.4.0, 2026-12-26)**. Export books as JSON, preview per-book edits on the engine's snapshot, and apply them in one transaction without an editor (#373).

- [x] **Inspect, compare and manage virtual libraries (v5.3.0, 2026-12-26)**. List and inspect definitions, report coverage and overlap, manage definitions and layout under the write rails, and work inside one library in the TUI (#369, #370, #371, #372).

- [x] **Read modes in JSON help and an automation quickstart (v5.2.0, 2026-12-26)**. Describe each read mode for programs, document scripting with tested commands, and refresh the PyPI page (#363, #364, #365).

- [x] **Seal checks and wider stamp evidence (v5.1.0, 2026-12-26)**. Check a manifest's seal, hold Bindery to the reviewed repair bytes, and find copyright pages by their text (#341, #343, #344, #361, #413).

- [x] **Stamp and batch safety (v5.0.3, 2026-12-26)**. Keep covers and originals through stamping, follow the library's `.agents/` layout, and finish batches after one failure (#342, #356, #357, #358, #360, #366, #368).

- [x] **Blank arguments and machine output (v5.0.2, 2026-12-26)**. Refuse blank and unreadable values early, keep JSON to one document, and stop unrun checks from reading as clean (#345, #347, #348, #349, #350, #351, #353, #359).

- [x] **Phase 3 reconcile evidence (v5.0.1, 2026-12-26)**. Accept Calibre's trash timestamp during reconcile, recover a stranded receipt, and test the declared cquarry minimum in CI (#408, #412).

- [x] **Acquisition approvals and receipts (v5.0.0, 2026-12-26)**. Bind reviewed input bytes, record committed imports, and verify and back up the full curation scope (#375, #376).

- [x] **EPUB preservation (v4.31.4, 2026-12-26)**. Validate archive identity, protect publication IDs, verify obfuscation declarations and preserve namespace bindings (#367, #383, #384, #385).

- [x] **Write arguments and intake paths (v4.31.3, 2026-12-26)**. Blank entity scopes and backup paths refuse early. Bindery decisions survive symlinked temporary directories (#352, #354, #355).

- [x] **Modifier ownership follow-up (v4.31.2, 2026-12-25)**.
  Explicit falsy values and misplaced `--check` and `--sort-by` refuse
  with exit 2; analytics refusals name real modes (#346, #406).

- [x] **Docs reconciliation (v4.31.1, 2026-12-22)**. The six cross-doc
  contradictions closed (#323) and the contracts file reordered,
  em-dash-free, and pruned of stale notes (#325).

- [x] **Machine output everywhere and modifier ownership (v4.31.0,
  2026-12-22)**. The run verbs emit JSON through one shared emitter
  (#326's run half); mode-specific modifiers refuse on non-owning modes
  with argv-presence gating for truthy defaults (#329); the schema
  preference verbs read at dispatch and close over values, and the
  preview summary counts are one shared helper.

- [x] **The TUI catch-up and the editor verb (v4.30.0, 2026-12-22)**.
  The TUI exposes the v4.9-v4.22 read modifiers and the recent write
  verbs through new op_* executors (#324); `run edit` curates a target
  set in $EDITOR behind the write rails (#330); schema writes speak
  JSON on every mode (#326's schema half); the pre-#153 dead code and
  dead helpers are cut (#328); and --health/--audit take selective
  --check families with checks_run in the JSON (#331).

- [x] **Adopt cquarry 2.20.0 (v4.29.0, 2026-12-22)**. The floor moves
  to 2.20.0 (#333, absorbing #332) with uv.lock relocked; the OPF
  diagnostics surface in the sidecar drift and the restore report
  (#334); restriction and search compose at the AST level (#335);
  stamp intake validates before the scan and labeled_isbns keeps
  format-prefix and parenthetical labels (#322); the write-flow fixture
  stops leaking into $TMPDIR (#312); and the #321 test gaps are pinned.

- [x] **The 2026-12-22 audit fix wave (v4.28.1, 2026-12-22)**.
  Twenty findings closed: the write rails at every door (#304, #305,
  #308), the manifest seal's verdict/format coverage (#310), honest
  phase failures (#320, #299), truthful run-add plans (#303), parseable
  machine output (#307, #306, #301), the 0-match catalog's stale-output
  rule and the help-intercept fixes (#316), and the intake/export/plugin
  hardening cluster (#302, #314, #311, #313, #315, #309, #317, #318,
  #319).

- [x] **Preserve labeled ISBN evidence (v4.28.0, 2026-12-21)**.
  `stamp evidence` keeps printed labels and ISBN spellings together for
  the stamp review (#298).

- [x] **Add embedded-metadata intake stamping (v4.27.0,
  2026-12-21)**. `stamp intake` previews and applies stamps with the shared
  driver, verifies coverage, and leaves ambiguous ISBNs for review (#287).

- [x] **Clarify reports and handle occupied add paths (v4.26.0,
  2026-12-20)**. Explicit WeLib provenance (#288), readable book totals
  and ID lookup guidance (#289), clean empty-add refusals (#291), recovery
  link findings (#292), and empty category expression guidance (#293).

- [x] **Protect reviewed metadata during phase 2 imports (v4.25.0,
  2026-12-20)**. `run phase2 --no-download` and signed per-file deferrals
  preserve reviewed metadata through import and record the phase 3 handoff
  (#290).

- [x] **Annotation read coherence and the add_missing policy
  (v4.24.0, 2026-12-20)**. The one request resolver (#277), the
  focused-read hydration shape (#273), `run add`'s add_missing policy
  (#276), the stamp-evidence split-fragment widen arm (#280), and the
  `parse_opf` drift fold with the read-side calibre_id finding (the
  bindery sweep's fold into #283 item 4, closing #283).

- [x] **cquarry 2.18 adoption (v4.23.0, 2026-12-20)**. Floor bump
  `>=2.18.0` (issues #282/#283): the genre breakdown's separator-aware
  depth and the honest untagged render, the gap-runs display (JSON
  `missing_runs` + compact text), the restricted annotation count
  override, the `--set-from-opf` stamped-id note, and the BibTeX
  angle-bracket escapes; the ride-along engine changes recorded in
  spec.md's floor history.

- [x] **The audit fix wave (v4.22.1, 2026-12-20)**. The 2026-12-20
  tracker sweep: annotation read scoping (#265/#272), the URI-punctuated
  native reads (#266), the honest reindex plan (#267), the set-note
  empty-doc and decode doors (#269), the maintain `--no-fts` exclusion
  plus the sidecar backup (#270), the import timestamp pre-check (#271),
  the finite series-index doors (#275), the `--recent` content
  modifiers (#278), `stamp evidence --db` (#279), the sign-door
  lossy-consent gate (#281), and the #268/#274 docs.

- [x] **Native annotations and notes surfaces (v4.22.0, 2026-12-19)**.
  The issue #188 wave: `--search-annotations` (FTS5, restrict- and
  search-scoped), the `--export-annotations` deepening (discovery
  dumps, collection-v1 export, `--user-type`, `--search` scoping),
  the notes reads (`--notes`, `--notes-show`, `--notes-search`;
  library-shape), and the guarded `run annotations`
  (import/remove/reindex) and `run notes` (set/remove) verbs riding
  the shipped engine tiers, plus the TUI entries. CLOSES #188. The
  4.21.0 notes seam entry below stays as the engine-tier record.

- [x] **Notes.db write seam (v4.21.0, 2026-12-19)**.
  `PlanGate.plan_notes` + `WriteGate.dry_run_notes`/`apply_notes` expose
  cquarry 2.15.0's `cquarry.writenotes` tier behind the rails (issue #113
  seam 3): the out-of-tree `.calnotes` snapshot as the backup, the
  closed-Calibre guard, FORBIDDEN_COLUMNS by label on explicit
  directives, the honest no-op, exit 0/1/2. Floor bump to
  `cquarry>=2.15.0`. #188's user-facing notes/annotations surfaces ride
  this seam when they land.

- [x] **Staging-move preemption notes (v4.20.1, 2026-12-18)**.
  The `#19` preemption-note mirror matches moved files by unambiguous
  basename across the vetting/completed staging move (issue #260), and
  the bindery marker-mirror comment names `_repair_options.py`
  (issue #250).

- [x] **Entity scoping + slice-E leftovers (v4.20.0, 2026-12-18)**.
  `#label` entity kinds, `--entity-ids`/`--entity-search` scoping on
  rename/remove, `--entity-split`/`--entity-series-preference`,
  repeatable `--remove-entity`, `--set-author-sort-name`,
  `--set-link-map`, `run refresh-sizes`, and the
  `plan_remove_entity` scope. CLOSES #186 (all five direction items
  shipped across v4.16.0-v4.20.0).

- [x] **VL CRUD on the engine wrappers + schema completion (v4.19.0, 2026-12-18)**.
  `--vl-*` migrated to the typed `virtual_library_*` wrappers (upfront
  validation, UI-pref sync, `--vl-replace`), plus `--set-column-meta`,
  `--user-category-add/remove`, `--grouped-term-add/remove`. Issue #186
  slice D.

- [x] **Metadata setters on the write and set doors (v4.18.0, 2026-12-18)**.
  `--set-tags`/`--set-timestamp`/`--set-series-index`/
  `--set-custom-series-index` single-book and `--batch-set-*` set-mode
  counterparts (#214 previews free), plus gate factories `plan_set_tags`,
  `plan_set_timestamp`, `plan_set_series_index`, `plan_set_cover_image`,
  `plan_remove_cover`. Issue #186 slice C.

- [x] **Format-file verbs on the write door (v4.17.0, 2026-12-18)**.
  `--add-format-file BOOK_ID FORMAT FILE` (real-file install, `--replace-format`
  escape) and `--remove-format --format-trash|--format-permanent`
  (default row-drop byte-identical), plus the PlanGate factories
  `plan_add_format_file` and `delete_files=` on `plan_remove_format`
  (permanent refused at the gate, no api_version bump). Issue #186 slice B.

- [x] **Native run add and run maintain (v4.16.0, 2026-12-18)**. The
  calibredb-add parity door (issue #186 slice A): `run add` imports book
  files (or one `--empty` record) through `add_book` with ebook-meta
  seeding, `--automerge` duplicate policies (plan-time
  `find_identical_books` plus the in-pass identity match), the engine's
  own dry-run plan, and the full rails in one `batch()`; `run maintain`
  drives the engine's vacuum/analyze/integrity pass with a read-only dry
  report, outside `batch()` (VACUUM's own boundary). 34 new tests; no
  floor change (#186).

- [x] **Decompose run.py into acquisition-phase modules (v4.15.0, 2026-12-18)**.
  The phase bodies move to `run_phases/` (`phase1`, `phase2`, `phase3`,
  `sealing`); `run.py` stays the facade (`dispatch_run`, `_run`, a lazy
  `__getattr__` over every historical name, and the `run.<name>` seam rule
  keeping the acquisition test mocks intercepting), pinned by the
  `tests/test_refactor_153.py` AST tripwire; byte-identical behavior (#153).

- [x] **Split cli.py onto a declarative read-mode table (v4.14.0, 2026-12-18)**.
  Parser construction moves to `cli_parser.py` (`build_parser` re-exported),
  and the four parallel read-mode registries collapse onto one
  `_READ_MODE_SPECS` table driving detection, the format/output contract,
  and dispatch, with the modifier-owner checks in `_MODIFIER_RULES`;
  byte-identical behavior, pinned by `tests/test_refactor_153.py` (#153).

- [x] **Structured write previews for set and schema dry runs (v4.13.0, 2026-12-18)**.
  Add `--preview`: the same action closures execute against cquarry's
  isolated in-memory snapshot and the dry-run report gains the structured
  ChangePlan (per-book old/new diffs, set added/removed, cascaded ids,
  deferred file operations), for the `--batch-*` set verbs and the schema
  writes alike; typed `unsupported`/`failed` rows, closed-Calibre guard,
  exit 1 on a failed preview, JSON `preview` key, nothing written (#214).

- [x] **Bulk the catalogue-integrity OPF path reads (v4.12.0, 2026-12-18)**.
  Read every sidecar OPF path through one cquarry 2.13 `backup_path_index()`
  query and stream the bytes, replacing the per-book `read_backup` in the
  audit and health lanes; the drift compare splits to take bytes directly
  (#248).
- [x] **Exclude non-book files from intake and name the no-change refusal (v4.11.0, 2026-12-18)**.
  Add `--exclude-dir` and `--exclude` to `run phase1`, read copyright-named
  spine documents under `stamp evidence --copyright-doc`, document the
  `stamp drive` results envelope, and name the nochange-with-measured-errors
  refusal class in phase 2 (#230, #231, #232, #233).
- [x] **Adopt cquarry 2.12 with hierarchy settings, catalogue guards, and search comments (v4.10.0, 2026-12-18)**.
  Split the tag tree on the library's configured separator, add the hierarchy
  schema verbs, read audit format sizes in bulk with a catalogue-integrity lane,
  refuse `_index` column labels at the door with a heal hint for clone and restore,
  and accept `comments` in `--search --fields` (#241, #242, #145, #244, #240, #243, #235).

- [x] **Read embedded comments correctly and require Bindery 1.9.8 (v4.9.1, 2026-12-18)**.
  End the reconcile comment read-back at the next ebook-meta field line, accept repeated
  `--show-custom` flags, honor `--show-id` under `--recent`, hold accepted repairs with
  residual errors, and pin the Calibre 9.21 search shapes (#237, #239, #234, #222, #238).

- [x] **Expand library browsing and file recovery (v4.9.0, 2026-12-17)**.
  Expand scoped health and FTS reports, add copy-out paths for trash and supplemental files, and bring the new browse actions into the TUI (#189).

- [x] **Use native library maintenance and exports (v4.8.0, 2026-12-17)**.
  Adopt native OPF, export, library lifecycle, BibTeX and FTS queue APIs and verify plugins on an authentic schema (#187).

- [x] **Pick books in the terminal and page reports (v4.7.0, 2026-12-16)**.
  Add the pipeline-friendly book picker, page interactive reports in place, and show compact help on a no-mode invocation (#151, #208).

- [x] **Make validation and health findings actionable (v4.6.0, 2026-12-16)**.
  Expose phase-3 and plugin diagnostics, add validation JSON and remediation previews, and recognize Unicode ISBN separators (#207, #209, #210).

- [x] **Batch library reads and consolidate intake helpers (v4.5.1, 2026-12-16)**.
  Moved reconciliation reads to the engine, bounded FTS reindex calls, reduced duplicate work, and warned on the legacy reconcile force flag. (#145, #154, #206, #211, #212).

- [x] **Compile searches early and add audit duplicate rules (v4.5.0, 2026-12-16)**.
  Adopted cquarry 2.9.1, validated search expressions early, and added optional duplicate-group rules to the audit. (#190, #213).

- [x] **Refresh the intake and maintenance documentation (v4.4.10, 2026-12-16)**.
  Reconciled the reference guides and CLI contract, removed the obsolete YAML taxonomy example, and collapsed completed roadmap entries. (#192, #193).

- [x] **Keep intake checks and metadata writes reliable (v4.4.9, 2026-12-16)**.
  Fixed reconcile write selection, fail-closed DRM classification, taxonomy and report validation, and stamp read-back. (#200, #201, #202).

- [x] **Scope acquisition scans and resume committed imports (v4.4.8, 2026-12-16)**.
  Scoped Bindery to the intake inventory, gave each batch a distinct manifest, and resumed interrupted metadata work. (#185, #199).

- [x] **Keep plugin manifests and write checks reliable (v4.4.7, 2026-12-16)**.
  Validated plugin manifests and stores, kept runtime logs on failure, and exercised plugin apply against isolated Calibre fixtures. (#197, #205).

- [x] **CLI output and terminal guards (v4.4.6, 2026-12-16)**.
  Validate empty reports and mode flags, handle closed pipes and database
  errors, and gate the removal prompt on a successful preview (#191,
  #203, #204).

- [x] **Plugin verification and source refresh (v4.4.5, 2026-12-16)**.
  Refuse symbolic links in plugin payloads, isolate verification state,
  and restore the previous source when a refresh fails (#196).

- [x] **EPUB metadata preservation (v4.4.4, 2026-12-16)**.
  Preserve sibling metadata and quoted attributes, skip commented markup,
  and collapse duplicate archive members on rewrite (#194).

- [x] **Calibre arguments and destination guards (v4.4.3, 2026-12-16)**.
  Guard catalog and export destinations and validate write plans before
  checking whether Calibre is open (#195, #198).

- [x] **Plugin update feedback and PDF page counts (v4.4.2, 2026-12-15)**.
  Explain empty plugin updates and keep page counts from qpdf warning
  exits (#182, #183).

- [x] **JPEG cover audit accuracy (v4.4.1, 2026-12-13)**. Adopt
  cquarry 2.1.1 so malformed JPEG headers cannot produce false
  low-resolution cover entries (#180).

- [x] **EPUB normalization and ISBN evidence (v4.4.0, 2026-12-13)**.
  Normalize EPUB metadata in one archive pass, scan back matter on an
  ISBN miss, and flag placeholder ISBN-10s (#150, #152).

- [x] **Repeatable set edits and CLI help (v4.3.0, 2026-12-12)**. Accept
  several column and identifier edits, document plugin arguments in
  machine help, and remove unused validation paths (#146, #155).

- [x] **Interactive and headless command fixes (v4.2.5, 2026-12-12)**.
  Correct menu cancellation, empty reports, timeout handling, and
  interrupted news fetches (#133, #134, #135).

- [x] **Plugin lifecycle and verification (v4.2.4, 2026-12-12)**. Clean
  up failed clones and scratch libraries, report invalid manifests and
  stores, and exercise the real plugin loader and gates (#126, #132).

- [x] **Intake file and report handling (v4.2.3, 2026-12-12)**. Fix PDF
  scan classification, prefixed EPUB package handling, stamp options,
  and taxonomy validation (#131, #137, #138).

- [x] **Read and export contracts (v4.2.2, 2026-12-12)**. Restore filtered
  LibraryThing exports, restricted reads, empty output, and accurate
  reports. Validate empty set arguments and manifest paths (#124, #125,
  #128, #130, #142).

- [x] **Resumable acquisition and write validation (v4.2.1, 2026-12-12)**.
  Record satisfied repairs before import, honor OPF author roles, and
  report validation and partial-write failures (#122, #136, #144).

- [x] **Search sorting and language parity (v4.2.0, 2026-12-12)**.
  Adopt cquarry 2.1.0 and pin the CLI search and language fixes (#168).

- [x] **Selected-book entity renames (v4.1.8, 2026-12-12)**. Pass plugin
  selections to the guarded rename action on cquarry 2.0.0 or newer
  (cquarry-plugins #45).

- [x] **Duplicate screening (v4.1.7, 2026-12-12)**. Deduplicate input paths,
  escape search values, and fail closed on incomplete metadata reads (#129).

- [x] **cquarry write safety (v4.1.6, 2026-12-10)**. Require cquarry 1.34.3
  and use the engine's atomic backup API (#158).

- [x] **Intake file integrity (v4.1.5, 2026-12-10)**. Verify EPUB siblings,
  preserve PDF page counts, and protect originals during stamping (#123, #127).

- [x] **Command and recovery fixes (v4.1.4, 2026-12-10)**. Validate command
  combinations and output paths, recover databases from sidecars, and report
  data-file conflicts in JSON (#139, #141).

- [x] **Acquisition checks (v4.1.3, 2026-12-10)**. Guard report output and
  repair copy-back, validate curation answers, and handle matching source
  defaults (#140, #156).

- [x] **Plugin host fixes (v4.1.2, 2026-12-10)**. Complete quiet planning
  support and enforce the source, redirect, and version checks (#143).

- [x] **Write and plugin guards (v4.1.1, 2026-12-10)**. Share protected-label
  checks, require plugin installation to run, and refuse edits while
  Calibre is running (#119, #120, #121).

- [x] **Quality Check host support (v4.1.0)**: add gated path repair
  and quiet action planning (#113). Category-note normalization remains open.

- [x] **Installed intake tools (v4.0.0)**: package the acquisition tools,
  retire the standalone script entry points, and document the nine plugin
  replacements (#101).

- [x] **Reconcile correctness (v3.103.1)**: accept single-quoted container paths and prefixed OPF metadata, and synchronize stored format sizes under the database write rails (#114, #115).
- [x] **Plugin migration APIs (v3.103.0)**: bounded logged network reads and
  WriteGate actions for format replacement, native page counts, custom series,
  and new empty books.


| Phase | Scope | Closed | Releases |
|---|---|---|---|
| 1 | Core engine: read-only `?mode=ro` access, db auto-detection, hierarchical tags, VL search parser, cached reads | early | pre-v3.0.0 |
| 2 | Display and export: author catalogs, all-wings batch, stats, audit, recent, series, JSON/CSV export, VL listing | early | pre-v3.0.0 |
| 3 | Interactive TUI: curses menu and pager, display modifiers, persistent config, package extraction (`src/cquarry_cli/`, `cquarry` console script) | early | pre-v3.0.0 |
| 4 | Extended reads: search export, AI export, tag tree, pace stats, duplicates, custom columns, cover quality, author stats, wing overlap, genre share (+`--genre-depth`, 3.28.0), format migration, color, tag dump | early (+3.28.0) | pre-v3.0.0 |
| 5 | Search-parity engine rewrite + first companion scripts (`compress_pdf.py`, `audit_epub_content.py`); stdlib-only contract; floor 3.14 | 2026-06/07 | v3.0.0 |
| 6 | Companion scripts: validate_metadata, reconcile_file_metadata (+`--repair-pdf`), audit_epub pagenumbers, audit_drm, audit_epub ocr | 2026-06..07 | v3.0-v3.6 |
| 7 | Judgement and external catalogue: spot_check correctness + `--review`, fetch_library_codes (LoC SRU), reconcile identifier-space fix | 2026-07 | v3.7.0-v3.8.0 |
| Sweeps | Full-repo maintenance passes (2026-06-09, 2026-08-07, 2026-08-09): URI encoding, `--tag` scoping, snapshot fallbacks, timeouts, exit codes, doc truth | 2026-06..08 | v3.8.1, v3.9.2 |
| Lattice port | The shared curses skeleton's audit findings ported from Lattice (H6/H7/T2/T4/T6/T7 + generated fallback menu) | 2026-07-02 | pre-v3.2 |
| 12 | Codebase sweep: raw-SQL decoupling, lock fallbacks, crash fixes, thread pools, import cleanup, docs sync | 2026-08-23 | v3.13.0 era |
| 13 | Extraction: vir-tui standalone + its Phase-3 primitives adopted, scaffolding deleted | 2026-08-23 | v3.22.0 |
| 14 | Pre-import screen: `screen_duplicate.py`, `stamp_pdf.py`, the version/docs re-sync + patchnotes heading pin, skill sync | 2026-08-27..09-08 | v3.23.1-v3.25.0 |
| 15 | Phase-3 dossier: `--book` batch forms, pubdate in the dossier, `--set-pubdate`/`--clear-pubdate` (+ multi-verb single-`batch()` writes), fetch_library_codes guard + `--all-codes` + `--misses-file`, dossier consumption through cquarry Phase 9 | 2026-08-28..09-02 | v3.23.0-v3.26.0 |
| 16 | Set-oriented writes: target-set sources (`--ids`/`--from-search`/`--from-untagged`/`--from-manifest`), 21 `--batch-*` verbs over shared builders, dry-run/apply rails, the rating carve-out, changed-return threading, cquarry 1.13 floor | 2026-09-06 | v3.29.0 |
| 17 | The acquisition run: `acquisition-manifest/1`, `run phase1/phase2/phase3`, `--book --format json`, `comments_census.py`, `check_pdf.py`; the pathway amendment landed verbatim in the library `CLAUDE.md` | 2026-09-06 | v3.30.0 |
| 18 | Hardening from the 2026-09-08 five-agent sweep: the phase-1 seams, the HMAC manifest seal, quarantine consent, phase-2 accounting, phase-3 rails, the output-path guard, TUI degradation, real instrument tests, run_tests.sh, README/spec truth | 2026-09-09..10 | v3.32.0-v3.36.0 |
| 19 | Upstream comparison + FTS + scoping + tree audit + integrations: `--fts`/`--fts-status`, `--restrict` (RestrictedView), the CQ-native tree audit, `--analytics reading`, `--all-saved-searches`, simhash content duplicates, truncation/author-sort/ISBN/cover-aspect/FTS-coverage/PDF-depth/copyright audits, `run convert/polish/cover/export/merge/flush/backfill` | 2026-09-12..13 | v3.37.0-v3.39.0 |
| Wave 14 | Six-lens full-audit fixes: flush id-ranges, `_fetch_metadata -o`, convert overwrite skip, integration-verb hardening, the routed metadata-quality rows, `--health`, the reading-analytics era cut, the Markdown emitter, TUI adoption | 2026-09-13 | v3.41.0-v3.42.0 |
| Final audit | NEW findings batch: manifest uniquification, restricted ratings recount (with the misdiagnosis correction), TUI notice survival, exit-code discipline, precedent_tags promotion to cquarry 1.22, comment/header truth, publish hardening (SHA pins, concurrency, pinned ruff; the pypi REST policy probed and REVERTED), docs truth, housekeeping, the code tail, the prose pass | 2026-09-13..16 | v3.43.0-v3.48.0 |
| Field waves | Provenance seeder `Z-Lib`, the lossy mirror, screen_duplicate volume-token collapse + `classify_titles`, the pubdate truncation, `stamp_epub.py`, the multi-author seed split, stamp_pdf's parse-crash recovery, the cc6 in-batch verification | 2026-09-14..26 | v3.49.0-v3.54.0 |
| Triage waves | The issue-driven batches (#5-#70): the duplicate-screen vocabulary (editions, ASIN/ISBN cross-notation, junk seeds, placeholders, corroboration), stamp evidence + self-heals (predictor, xref, DRM residue, the EPUB NCX pass), the printed-ISBN scan doctrine, the cover ladder + `run cover-source` + the cover.jpg contract, reconcile convergence (identifiers, dates, NCX), the three-valued DRM battery, the cquarry floor parity pins, the CLI-surface batch | 2026-09-21..11-17 | v3.50.0-v3.93.0 |
| Phase 20 | Calibre-automation parity lane: every unwired headless Calibre verb as a `run` verb (backup-metadata, restore-database, clone, fts-index, catalog-epub/bibtex, customize, debug-tools, device, news, trash lifecycle, merge review) over Calibre's own binaries, behind the standing rails | 2026-10-02..11-21 | v3.55.0-v3.93.0 |
| Phase 21 | The CQ plugin system: host core (manifests, git registry, capability gates, the payload-hash approval harness, WriteGate contracts 1-3, the package loader) + the POC trio ported as GPL-3 plugins in VirInvictus/cquarry-plugins (extract_isbn, find_duplicates, quality_check) | 2026-11-21..24 | v3.94.0-v3.96.1 |

## Open work

- [ ] **Category-note normalization for Quality Check** (the cquarry-plugins crosswalk row): the writer now exists (CalibreQuarry 4.21.0's notes seam over engine cquarry.writenotes >= 2.15.0; the closed-Calibre guard, the out-of-tree `.calnotes` snapshot as the backup); the remaining work is cquarry-plugins' `fix_normalize_notes` implementation and its `requires.calibrequarry >= 4.21.0` floor.
- [ ] **bindery as a calibre plugin and a CQ plugin** (Brandon's 2026-11-21
      note): the host API is the surface it would ride; sequenced after the
      POC trio proved the system.
- [ ] **Upstream sync cadence for cquarry-plugins**: watch
      kiwidude68/calibre_plugins releases per plugin (the upstream-triage
      shape); the GPL obligation is carrying upstream changes cleanly or
      recording the divergence in the derived plugin's provenance note.

## Records

The decisions and standing rulings (the plugin-lane rulings, the stamp
convention, the acquisition policy answers, the lossy records, the screener
classification, and phase non-goals) live in [the programmer contracts](docs/programmer-contracts.md#decisions). The [Phase 19 comparison report](https://github.com/VirInvictus/CalibreQuarry/blob/3f566727dcbe00c675b2278e69bc2be869fd4d54/docs/REPORT-12-Sept.md) is preserved in Git history.
