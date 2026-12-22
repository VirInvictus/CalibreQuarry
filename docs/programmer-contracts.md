# CalibreQuarry programmer contracts

Start with [AGENTS.md](../AGENTS.md) for the rules required in every session. This reference keeps the detailed contracts and recorded decisions. Paths mentioned in the notes are relative to the repository root.

## Current programmer contracts (4.x)

See [the archive](contract-notes.md) for earlier release contracts.

- **The 2026-12-20 sweep's coherence batch (4.24.0, #273/#276/#277/#280 +
  the bindery fold).** The annotation read doors resolve their request
  through ONE side-effect-free resolver (`modes/annotations.py`
  `resolve_annotation_request`: the `--user TYPE:` prefix parse, the
  `--user-type` disagreement refusal, the `--search` scope with
  absent-`None` versus empty-`set()` represented explicitly, and the
  zero-scope notice returned for the caller to print); the consequence
  is that the export door now refuses a qualifier disagreement BEFORE
  its render-path refusals (discovery/format/collection), the same
  order search mode always had — the coherence the refactor exists for.
  Focused annotation reads resolve titles through the engine's indexed
  `get_book` and never hydrate the catalogue; broad results retain the
  batched read (the engine's `list_books` filters over that same
  catalogue read, so it saves nothing here — the recorded reason the
  projection pretense was rejected in review). `run add`'s
  `add_missing` policy is frontend-only: it maps to the engine's
  `automerge="ignore"` + `merge_into` against a caller-found match, and
  the colliding-format skip reads the LIVE formats through
  `catalogued_format_path(..., verify=False)` on the write handle,
  whose connection sees uncommitted batch rows — that property is what
  makes an earlier row's merge visible to a later row's check, and no
  second connection may replace it. `opf_drift_compare` reads through
  the engine's `parse_opf` (one sidecar grammar); the fold's recorded
  narrowings: a metadata-less sidecar is now an `invalid OPF` drift row
  (it silently compared nothing before), a sidecar with multiple
  isbn-scheme identifiers compares the engine's dict answer (last wins)
  where the hand-rolled scan compared the first, and a stamped
  `calibre_book_id` from another book is a `calibre_id` drift finding
  on the read side, the mirror of #283 item 4's write-path note.

- **The annotations/notes surfaces (4.22.0, #188).** The read modes
  (`--search-annotations`, the `--export-annotations` deepening,
  `--notes`/`--notes-show`/`--notes-search`) live in
  `modes/annotations.py` and `modes/notes.py`, read-only modules that
  never import `cquarry.write` or `writeops`; `--restrict` composes
  through `RestrictedView.search_annotations` (book-id intersection)
  and refuses the notes modes as library-shape (entity notes hang off
  fields, not books, like `--trash`). Recorded decisions (Brandon,
  2026-12-19): the annotations FTS surface is the top-level read mode
  `--search-annotations`, not a `run` verb (the run namespace stays
  verbs-with-rails); the collection-v1 export skips rows whose
  `user_type` is outside the schema's local/web vocabulary exactly the
  way the engine's import validator would refuse them, never
  re-types them; and `run notes` rides `run_notes_write` (the 4.21.0
  executor), with the missing-`--backup-dir` door owned by the verb
  (the seam validates whatever directory it is GIVEN, so passing a
  falsy one would snapshot into the literal path "None").
  `run annotations` keeps the engine-call-per-verb apply shape
  (`merge_annotations`/`delete_annotations`/`reindex_annotations`, one
  call behind the standard rails), and the dry run validates the
  payload with the engine's own `validate_annotation_collection`
  before anything opens. The collection export rides the engine's
  `export_annotations_collection` (entries from the stored
  `annot_data`, tombstones never enter) plus the host-side local/web
  user-vocabulary skip; `--style` refuses beside it. `--reindex
  --ids` states the engine's real contract everywhere (help, plan,
  report): the rebuild is library-wide, the ids scope only the
  reported count -- the reindex-scoping promotion itself is an engine
  candidate, not a host re-derivation. The CSV id doors, the
  tableless-schema tolerance, and the corrupt-note export wrap all
  surface engine/sidecar trouble as typed exits, never tracebacks.

- **The notes.db write seam (4.21.0, #113 seam 3).** `writeops.NotesWriteOp`
  is NOT a metadata action: `WriteGate.apply()` refuses it, and
  `WriteGate.apply_notes` runs the notes rails instead (engine
  `cquarry.writenotes` >= 2.15.0, the `calibre-debug` dispatch behind a
  whole-tree snapshot). Rails order: `backups.validate_backup_dir` first
  (out-of-tree snapshot dir; exit 2), then the closed-Calibre guard (exit
  1, probe failure fail-closed), then plan + apply; `preview_notes_write`
  is the rail-free read. `WriteGate.dry_run_notes` rides the write gate
  (an `--apply` pass); a plugin's own dry-run report previews rail-free
  through the read seam (the engine's `NotesWriter` over `context.db`).
  Recorded decisions (Brandon, 2026-12-19): the
  door refuses explicit `set_notes`/`repoints` directives naming a
  FORBIDDEN_COLUMNS label while the whole-sidecar maintenance passes (NFC,
  colname renames, resource GC) stay exempt -- they never write a column
  value; and the snapshot is REQUIRED out-of-tree (the engine's in-tree
  `.calnotes-snapshots/` default is never used). A verification mismatch
  exits 1 with the retained snapshot's restore path; an empty plan is an
  honest no-op with no snapshot. A future CLI verb for notes belongs to
  #188 and must ride this executor, not a second path.

- **The run facade seam rule (4.15.0, #153).** The acquisition phase
  bodies live in `run_phases/` (`phase1`, `phase2`, `phase3`, `sealing`);
  `run.py` is the facade: `dispatch_run`, `_run`, `_BANNED_ANSWER_FIELDS`,
  `INTEGRATE_PHASES`, and a lazy module `__getattr__` that resolves every
  historical `cquarry_cli.run` name from the phase modules (plus the two
  import seams, `capture` and `declared_epub_cover`, from their origin
  modules). THE RULE: any name the tests patch on `cquarry_cli.run` —
  `_run`, `_walk`, `_screen_duplicates`, `_drm_verdicts`, `_pdf_battery`,
  `_bindery_phase1`, `_stamps_from_embedded`, `_now_stamp`,
  `_drive_stamp`, `_fetch_metadata`, `_apply_opf`, `capture`,
  `declared_epub_cover`, and the phase entry functions — must be
  referenced from moved or new code as `run.<name>`, never imported
  directly, because the patch intercepts only when the caller resolves
  the name through the run module's namespace at call time. A bare call
  fails silently: the patch binds, the test passes, and the real
  subprocess runs instead. `tests/test_refactor_153.py` enforces the
  rule three ways: an AST tripwire refusing bare calls to those names
  inside the phase modules, a patch-and-drive interception pin, and the
  full historical-name resolution list. New run verbs follow the same
  shape: body in the phase module, patched-name references through the
  facade, dispatch in `dispatch_run`.
- **The cli_parser split and the read-mode table (4.14.0, #153).**
  Parser construction lives in `cli_parser.py` (`build_parser`, the
  per-verb `run` subparsers, the plugin subparser; `cli` re-exports
  `build_parser`, which is the import path every consumer uses). The
  read surface has ONE registry, `_READ_MODE_SPECS` in `cli.py`: each
  `_ReadModeSpec` row carries the dest, the presence-predicate kind
  (truthiness for store_true modes, `is not None` for value modes —
  an empty string is still a selection, the #139 class), the
  `--format`/`--output` contract, and a handler defined at cli's module
  level so the `cquarry_cli.cli.<name>` patch seams keep intercepting
  (`run_librarything_export`, `find_db`). Row order is BOTH the
  detection precedence and the dispatch order; `_MODIFIER_RULES`
  carries the modifier-owner refusals in the original evaluation order,
  so a multi-error input reports the same first refusal as before the
  refactor. `pick` is the one handler-less row (it dispatches before
  `find_db` and binds its own terminal). Adding a read mode means: the
  parser flag in `cli_parser.py`, one spec row in detection/dispatch
  order, and a `_mode_<key>` handler; the table-to-parser coverage pin
  and the predicate-parity pins in `tests/test_refactor_153.py` refuse
  drift.
- **The structured write previews (4.13.0, #214).** `--preview` upgrades
  a set or schema dry run by running the SAME action closures against
  cquarry's `WritableCalibreDB.dry_run()` snapshot (floor 2.13.0 carries
  the current shape; the API landed in 2.9.0). `preview.py` is the one
  seam: `preview_pass` runs the closed-Calibre rails (no backup; nothing
  is written), the snapshot pass, and the refusal mapping (engine
  RuntimeErrors to exit 1); `run_action` normalizes BOTH action shapes
  (writeops `(rc, status)` tuples and the schema verbs' bare `changed`
  values) and maps the engine's whitelist refusal
  ("... is unavailable in a write preview") to the typed `unsupported`
  row status by substring; `plan_payload` duck-types FieldDiff/SetDiff
  on their payload keys because the diff dataclasses live in the
  engine's private `_write_preview` module. Row semantics match apply:
  a per-row catch keeps the snapshot batch un-poisoned, so the plan
  still collects when rows fail. Exit 0 clean, 1 failed/unsupported row
  or refusal, 2 usage (`--preview --apply` refuses; bare `--preview` is
  the dangling-modifier error). Without the flag, dry-run text and JSON
  are byte-identical to 4.12.0. Recorded limits: no live set-mode verb
  produces a cascade today (the render is pinned from the payload shape;
  the engine's own suite owns cascade truth), the schema preview is
  text-only (those verbs have no JSON surface), and file_ops renders
  exactly the engine's projected queue kinds. Follow-ups recorded, not
  shipped: the TUI edit-menu preview and a plugin WriteGate preview seam.

- **The bulk sidecar path in the catalogue-integrity lane (4.12.0, #248).**
  The floor is `cquarry >= 2.13.0`, the first tag carrying `CalibreDB.backup_path_index`. `collect_issues` reads the sidecar OPF paths with ONE `backup_path_index()` call before the per-book loop and streams each surviving book's bytes through `modes/audit._stream_opf_drift`, so the catalogue pays two queries for the whole lane (the stored-format rows were the first, 4.10.0); `read_backup` never runs per book there, and the per-book reader's answers are mirrored locally: a book absent from the index (an empty or unresolvable catalogued path, no sidecar file yet) and an unreadable sidecar both read as no drift, the zero-false-positive shape the synthetic fixtures pin. The compare half moved to `modes/detail.opf_drift_compare(raw, book)`, which takes bytes or `None` directly; `opf_drift_for_book` stays the single-book reader over `db.read_backup` for the `--book` dossier call sites. Drift rows in the audit CSV, the health digest, and the dossier JSON are identical to the per-book shape (pinned by `tests/test_parity_104.py`: `TestOpfDriftBulkPath` asserts a health pass with zero `read_backup` calls and the drift row still present).

- **Intake exclusions, copyright-page evidence, and the no-change refusal (4.11.0, #230, #231, #232, #233).**
  `run._walk(downloads_dir, exclude_dirs, exclude_globs)` is the one intake walk; it returns `(kept, dropped)` and `_inventory` is its kept-only wrapper. The reserved directories (`_quarantine`, `_stamp_backups`, `completed`) are pruned outright and never count as exclusions. `exclude_dirs` matches a directory NAME at any depth below the root, never the root itself (the reserved-directory precedent: a batch rooted in the excluded name still vets its own files), so an excluded directory is descended into to collect its ebooks for the `dropped` list rather than pruned. `exclude_globs` is `fnmatch` on the lower-cased file name. `run_phase1` takes both as sequences and prints `Excluded N file(s) by --exclude-dir/--exclude: ...` to stderr before any other work unless `--quiet`; the excluded files never enter the manifest. Both flags refuse a value that can never match (a path, `.` or `..`, an empty or whitespace-padded value) with exit 2 before the walk (`_exclusion_refusal`). An exclusion that empties the batch still prints the line and then the no-ebooks message, exit 0. `stamp evidence --copyright-doc` makes `_epub_front` read every spine document whose basename matches `copy|crt` (the front window, the ISBN-miss tail, and the rest of the spine alike), append its text to the evidence, and record the members read in the row's `copyright_docs` list; without the flag the row has no such key and the read stops where it did before. A copyright-named member missing from the archive is skipped (`KeyError`, the arm `read_docs` already had), so the row keeps the rest of its evidence, and a member reached by several spine references is listed once. In the phase-2 flip pass, a failed file whose bindery repair is `nochange` and whose book is not `clean` joins `nochange_residual` (path to the reported status) and its `manual_repair` detail names that class; every other failure keeps the unapplied-repair text. A retained `manual_repair` decision refuses phase 2 at the decisions gate (exit 2) before this pass runs, so a refusal detail is always written fresh here. The ERROR line still counts every failure, and a second stderr line counts only this class. The refusal rule itself is unchanged: a `nochange` book with measured errors still refuses (issue #112); satisfying it is the open second half of #233.

- **The cquarry 2.12.0 adoption: hierarchy settings, bulk audit reads, catalogue integrity (4.10.0, #241, #242, #145, #244, #240, #243, #235).**
  The floor is `cquarry >= 2.12.0`, the first tag carrying `get_hierarchy_separators`, `HIERARCHY_SEPARATORS`, and `get_formats_bulk`. `show_tag_tree` reads `db.get_hierarchy_separators().get("tags", ".")` once and threads that separator through `tags_to_tree`, `tag_rollup`, and the path joins. The three hierarchy verbs in `schemawrite.py` (listed in `SCHEMA_WRITE_DESTS`) ride the schema-write rails over `set_preference`; `hierarchy_separator` treats `.` as the unlisted state because Calibre's reader drops a default-valued entry. `_hierarchy_state` refuses a preference row that is not a list of category names or a category-to-separator map (exit 1 at both doors) instead of coercing it: a stored string iterates as one category per character, and an apply would write that list back. `--hierarchy-remove` of an unknown category refuses at apply (exit 1) like its dry run does, the `--vl-delete` precedent. `collect_issues` reads the stored format rows with ONE `get_formats_bulk()` call and stats the sizes locally; `get_formats` and `format_metadata` never run per book there (pinned by `tests/test_catalogue_integrity.py`). Its catalogue-integrity lane checks `is_safe_book_path` on the cached path and compares each book row's hydrated `formats` with the bulk map: a pathless book reads `unsafe_book_path` (the reader blanks an escaping path, which is indistinguishable from a missing one), and formats the bulk reader dropped read `skipped_format_rows [...]` (an empty `data.name`, an unsafe name or format value, a linked book directory). Recorded limit: a `data.format` value the hydration drops as unsafe is invisible to every public reader, so a book left formatless by one reports `no_file` without the cause; naming it needs an engine-side reader. `--add-custom-column` refuses a label ending in `_index` at the door (the engine refuses it only at apply), and the clone and restore arms append `_legacy_index_hint` when the refusal names an `_index` label or phrase; `series_index` never matches. `--search --fields comments` is opt-in: one `db.get_comments()` read when selected, raw stored HTML in JSON and CSV, `strip_html` collapsed to one line in the text listing; the default shapes never carry comments.

- **Embedded comments, repeated modifiers, and the Bindery 1.9.8 floor (4.9.1, #237, #239, #234, #222, #238).**
  `parse_ebook_meta` ends the Comments capture at the next `ebook-meta` field line (`label.ljust(20) + ": "`), because Calibre 9.21 prints embedded custom columns after Comments; only reconcile requests comments. The boundary is a text-format heuristic: a comment line whose own prose puts a colon at column 20 or later ends the capture there, so drift in a tail after such a line reads clean (the prefix rule keeps it from inventing drift). `--show-custom` is repeatable: `normalize_custom_columns` accepts the string or the list, `load_custom_maps` returns `{column: {book_id: value}}`, and one unknown column fails the whole read with exit 1; the one exception is the empty-match early return in `run_search_export`, which precedes column loading, so an unknown column with a query that matches nothing still exits 0. An empty flag value is the omitted spelling (the TUI passes it for a cancelled prompt); a whitespace-only name is refused. A multi-valued column joins with `, ` in the search text listing, the form the catalog and AI listings already used. `show_recent` takes `show_id` for the text listing only; the JSON rows already carry `id`. `_BINDERY_MIN_VERSION` is `(1, 9, 8)`: an accepted repair that still leaves validation errors reads `problem` and is held for manual repair; an older PATH bindery is a hard error. The Calibre 9.21 search shapes (`identifiers:custom=true` matches nothing, `:=` is the literal match, quoted inline case groups keep their case, `~.` matches every titled book) are pinned in `tests/test_parity_104.py`.

- **Expand library browsing and file recovery (4.9.0, #189).**
  Classify the whole library before scoping book-level disk findings. Trash and supplemental exports write outside the library and preserve existing destinations by default.

- **Use native library maintenance and exports (4.8.0, #187).**
  Native export previews reject collisions. OPF import preserves the destination binary formats and UUID and refuses protected columns. FTS queue mutations snapshot the catalogue and index sidecar.

- **Pick books in the terminal and page reports (4.7.0, #151, #208).**
  Picker screen traffic uses the controlling terminal. Confirmed IDs or resolved paths reach stdout only after the terminal is restored.

- **Make validation and health findings actionable (4.6.0, #207, #209, #210).**
  Validation JSON preserves complete findings under --quiet. Diagnostics use the guarded report writer. Phase 3 surfaces failed validator detail on stderr. Plugin listing derives live health once for both renderers.

- **Batch library reads and consolidate intake helpers (4.5.1, #145, #154, #206, #211, #212).**
  Reconcile uses the engine for metadata and paths but leaves file inspection in the frontend. An empty set apply verifies the closed-Calibre and backup destination checks without creating a snapshot.

- **Compile searches early and add audit duplicate rules (4.5.0, #190, #213).**
  Search expressions compile before evaluating the library or restricted candidates. Opt-in audit duplicate rules use cquarry group ranking and include the canonical ID in the existing CSV schema.

- **Keep intake checks and metadata writes reliable (4.4.9, #200, #201, #202).**
  DRM classification reports active PDF encryption as UNVERIFIED when qpdf cannot classify it. Phase 1 excludes the file from approval and records the reason.

- **Scope acquisition scans and resume committed imports (4.4.8, #185, #199).**
  Phase 1 stages only the inventory’s EPUBs for Bindery and preserves their original paths in reports. Phase 2 resumes metadata for every committed import without a recorded outcome, including journal recovery.

- **Keep plugin manifests and write checks reliable (4.4.7, #197, #205).**
  Plugin manifests and source, approval, and config stores validate their structure before use. Bare verify targets check registered plugins first, and plugin logs flush when handlers fail.

- **Run command validation (4.4.3, #195, #198).** Export and catalog
  validate output paths outside the library without creating anything
  during planning. Only an omitted catalog selection means all books.
  Database run verbs validate plans before checking whether Calibre is
  closed, and take any required backup before mutating files or rows.
  Polish commits its staged output and format metadata through cquarry.

- **Empty reports and terminal guards (4.4.6, #191, #203, #204).**
  Search and annotation exports validate explicit destinations even
  when there are no rows. Each file report stages independently.
  The TUI removal preview must succeed before confirmation.

- **Plugin verification and refresh (4.4.5, #196).** Approval hashes
  retain the regular-file digest format and refuse symbolic links.
  Verification uses temporary plugin config and cache paths, and
  handles probe exits as outcomes. Git source refresh publishes
  its new commit only after discovery and approval checks pass.

- **EPUB normalization preserves surrounding markup (4.4.4, #194).**
  Match active elements and exact attribute names when editing the OPF
  or NCX. Keep the final copy of a ZIP member when a rewrite encounters
  repeated names, matching the reader's lookup rule.

- **One EPUB normalization pass (4.4.0, #150).** Reconcile and
  flush read the archive once after embedding, run date and identifier
  surgery in order, then sync the NCX to the updated OPF. A changed
  archive is replaced atomically with its original file permissions.
  Flush stops at the first refusal. Reconcile verifies the read-back
  before deciding whether to report a refusal as an error.

- **Selected-book entity renames (4.1.8, cquarry-plugins #45).**
  `PlanGate.plan_rename_entity` passes the selected IDs to the engine
  through the existing write batch. Planning with a selection requires
  cquarry 2.0.0 or newer. CLI and TUI renames remain library-wide.

- **cquarry write safety (4.1.6, #158).** Backups reserve a unique name,
  then delegate the atomic SQLite copy to `CalibreDB.backup_to`. The
  cquarry 1.34.3 floor covers the current host's file and database
  operations. Whole-library renames continue to work at that floor.

- **Intake file integrity (4.1.5, #123, #127).** Reconcile includes
  sibling EPUBs in normalization and verification after book-wide embeds.
  The PDF repair checks the page count before accepting a rebuilt file.
  Both stampers reserve unique backup names and restore from those
  backups after tool timeouts.

- **Command and recovery fixes (4.1.4, #139, #141).** Help dispatch
  uses the first positional argument. Command-family validation inspects
  the top-level flags before opening any database. File output rejects
  directory targets. Restore opens the destination through calibredb,
  and data-file conflicts keep their JSON error payload.

- **Acquisition checks (4.1.3, #140, #156).** Inventory prunes exact
  reserved child names. Bindery reports use the shared output guard.
  Copy-back uses a temporary sibling and a failed replacement leaves the
  repair pending. Phase 2 clears and restamps a matching source default
  within the existing transaction. Phase 3 validates metadata fixes
  before building actions.

- **Plugin host fixes (4.1.2, #143).** Existing registry names are read
  by their recorded source URL. Source collisions and mismatched cache
  origins refuse. Covers and plugins share the HTTP redirect handler.
  Numeric plugin floors keep their manifest syntax and compare against
  the version the process imported. All plan factories accept `quiet`.

- **Write and plugin guards (4.1.1, #119, #120, #121).** All column write
  doors share `writeops.is_forbidden_column`. The single and batched
  write executors check that Calibre is closed before opening the writer.
  Phase 3 and plugin apply use their own preflight checks. Plugin execution
  reads its install entry directly from the registry.

- **Quality Check host support (4.1.0, #113).** `plan_update_path` uses
  the cquarry 1.34.0 transactional path repair through the existing write
  gates. Factories with action output forward `quiet=True` so plugins
  can emit a JSON report without capturing stdout.

- **Installed intake tools (4.0.0, #101).** Nine commands live in
  `src/cquarry_cli/intake/`. The acquisition phases and stamp driver call
  the same tools in-process. External Calibre, bindery, and PDF/DJVU
  binaries still run through the subprocess seams. The installed commands
  and exit contracts are listed by `--help intake` and `--help json`.
  Optional curation tools ship in cquarry-plugins. The migration map is in
  `docs/companion-scripts.md`.
- **Phase 2 download deferral (4.25.0, #290).** `--no-download` gates the
  post-commit fetch and OPF apply for every pending row. A signed
  `metadata_download` decision with `detail: deferred_to_phase3` gates
  the same work for its named file. Phase 2 links an existing decision to
  the imported ID and saves the outcome with it. A retry skips rows that
  already have an outcome.

- **Restore and category reports (4.26.0, #292/#293).** The restore
  renderer consumes the engine's optional `conflicts` report in both
  preview and apply. It displays the engine's selection and the first
  carrying book ID for each value. Category output preserves the engine's
  expressions verbatim. An empty expression tells callers to skip query
  evaluation and use the node's book IDs when needed.

- **Embedded intake stamps (4.27.0, #287).** `stamp intake` composes the
  evidence reader and the shared stamp driver. It corroborates the title
  seed with the embedded package or PDF tags because `ebook-meta` may
  infer a filename title on a clean exit. ISBN stamps come from the EPUB
  package and use cquarry for checksum validation and edition comparison.
  All recognized top-level ebook inputs get a result row. The shared
  driver checks coverage again before dispatch and checks the input stat
  for stampable intake rows. Apply uses the existing backup and read-back
  paths.

- **Printed ISBN labels (4.28.0, #298).** `stamp evidence` extracts
  `labeled_isbns` from the same text as `isbn_snips`, including the
  copyright documents read at `--copyright-doc`. The new field preserves
  the source label and number spelling in scan order. Identical pairs
  collapse and distinct labels remain separate. The scan windows and
  `isbn_snips` contract stay the same.

- **The 2026-12-22 audit fix wave (4.28.1, #299-#320).** The wave's
  standing contracts, grouped by door:
  - **Seal coverage (#310).** `_seal_payload` binds `verdicts` and
    `formats` (keyed by path, beside stamps/provenance/lossy). Manifests
    signed before 4.28.1 fail `verify_seal` after the upgrade; the
    documented repair is a deliberate re-sign (`run sign`, whose
    derivation check still requires `run approve` first for verdict
    flips). `import` outcomes stay outside the seal.
  - **Usage-vs-runtime door order (#308, #304, #316).** Backup-directory
    validation (blank, whitespace, in-tree) is argument validation: it
    runs inside `preflight_write_rails` step 1 before the Calibre probe,
    and inside `run_notes_write` before the engine import. Refusals are
    exit 2. `--set-from-opf --preview` is a usage refusal (the plain
    plan is the dry run); `write_from_opf` maps
    `sqlite3.OperationalError` through `guards.format_lock_error` to
    exit 1.
  - **Phase honesty (#320, #299).** Approved files that vanish between
    phase 1 and phase 2 record `manual_repair` decisions and exit 1;
    resuming after fixing the tree re-runs cleanly. Phase 3 prints
    bindery's stderr for every nonzero exit. `run flush` normalizes and
    size-syncs chunks that embedded before a later chunk failed.
  - **Prefix-flag restore (#306).** A permitted prefix flag
    (`--format/--apply/--backup-dir/--quiet`) before a `plugin`/`intake`
    verb restores in `_main` when the verb's tail did not set it,
    detected as "value equals the child default"; the run parents'
    SUPPRESS defaults never hit the restore. The recorded ambiguity: a
    tail value equal to the child default reads as unset, so
    `--format json verb --format text` (default text) restores json.
  - **Catalog 0-match output (#316, Option A).** `write_catalog` on zero
    matches with an `--output` validates the destination (refusals exit
    2, nothing written) and replaces any existing file with the empty
    header-only catalog. spec 3.3 carries the new sentence. The help
    intercept reads `-h/--help` as an option request only
    (`_help_option_index` models argparse's value-slot consumption);
    unknown option-like tokens are skipped, not fatal, because a
    subcommand tail may own them.
  - **Set/schema parity (#318).** Value-dest presence is
    `is not None and is not False`: an empty string is a real argument,
    and `False` is the store_true absence. The plain dry run refuses what
    the engine refuses at apply (duplicate VL without `--vl-replace`,
    `*`-prefixed VL names, duplicate column labels, blank
    `--meta-name`); `--preview` keeps the typed-failed-row contract and
    is deliberately excluded from those door checks.
  - **Engine adoption notes.** `opf_apply` skips `uuid`/`calibre`
    identifier schemes (identity, not identifiers) and the
    `normalize_isbn` parameter is REMOVED (an `isbn` request always
    resolves the canonical ISBN-13; the only caller passed it True).
  - **Library-skills sync.** The phase-3 skill's bindery exit-contract
    note gained the 4.28.1 stderr-print sentence and both skills' tool
    currency stamps moved to 4.28.1.

- **The 2.20.0 floor adoption (4.29.0, #333).** The floor is a
  behavioral adoption, not a number: case-only `set_custom_column`
  writes now re-case the shared row (they silently kept the old
  spelling on 2.18), `saved_search_add` re-cases case variants instead
  of shadowing, dry-run disk preflights raise at plan time, and the
  other surfaces in the issue body ride unchanged. uv.lock relocks in
  the same pass (untracked, PyPI registry source). #332's 2.19.1
  notes-safety requirement is subsumed by the single bump.
- **AST-level restriction composition (4.29.0, #335).** The
  RestrictedView carries the compiled restriction query; the CLI, the
  TUI scope prompt, and the picker pass it. `evaluate_search` composes
  `restriction & query`; views built from a bare id set (no query) keep
  the candidate-piping fallback. Host-side exclusion filters via `~`
  stay unbuilt: no UI surface requests them yet.
- **Stamp intake's setup doors (4.29.0, #322).** The rails live in one
  shared `_plan_rails` helper (drive_stamps.py) that both drive_plan and
  the pre-scan door call; the refusals cannot drift. The tool checks
  mirror stamp_pdf/stamp_epub's `_check_tools` shape: exit 2 before any
  spawn, never per-file error rows.

- **The editor verb's contract (4.30.0, #330 Option A).** `run edit`
  launches `$VISUAL`/`$EDITOR` only (shlex-split, no editor guess: a
  guessed interactive editor hangs a script), refuses a non-TTY stdin
  with exit 2, and never half-writes (validation failures are clean
  exit 2s; the apply pass is one `run_write_batch`). Buffer ids only
  SELECT books; an entry for a book outside the target set refuses.
  The NON-NEGOTIABLES vocabulary is absent from the editable fields by
  construction.
- **Selective checks (4.30.0, #331 Option A).** The check keys ARE the
  health JSON's check families (`CHECK_CATALOG` in modes/audit.py is
  the one list). A skipped check reads as its skip sentinel and
  `checks_run` names what ran; unknown `--check` names exit 2 at the
  door before the library opens. `--list-checks` requires --health or
  --audit so it never hijacks another mode.
- **The db_ops facade (4.30.0, #327).** The verb bodies live in the
  domain modules; `db_ops.py` re-exports every historical name with
  explicit `as` aliases (unaliased re-exports are F401 bait: ruff's
  --fix deleted the first facade's import block wholesale). The
  ebook-meta seed parsers are ONE function
  (`intake.common.ebook_meta_seed`) with an `include_tags` toggle;
  `run._run` is resolved at call time so both suites' patch seams hold.
  Intake helpers grew public names (on_disk_ebooks, read_epub_opf,
  local_name, ebook_meta_evidence_seed, exiftool_arbitration_readback);
  stamp_intake makes zero cross-module `._` accesses.

- **The run-verb JSON contract (4.31.0, #326).** Every run verb emits
  through `db_ops_common.emit_verb_json`; `verb_format(args)` is the
  only read of args.format. The external tools' own stdout (customize's
  plugin listing, debug-tools' output, device's output) wraps verbatim
  in an `output` key — the host never re-formats calibre's text.
- **Modifier ownership (4.31.0, #329).** `_MODIFIER_RULES` gates the
  ~24 mode-specific modifiers. Rows whose parser default is truthy
  (`_DEFAULT_VALUED_MODS`: pace-granularity, genre-depth, offset,
  category-sort) gate on ARGV PRESENCE via `_walk_options`, not the
  namespace value — a default month/1/0 must never read as supplied.
  The gate order is the table order; tests/test_refactor_153.py pins
  the full flag sequence. `--id` is deliberately un-gated (it is
  `--export-annotations`' scope flag); the entity flags keep their
  dedicated door (richer message naming all supplied flags).
- **Schema preference reads (4.31.0, #329).** The seven preference
  verbs' action closures close over PLAIN STATE captured at dispatch
  (a short-lived CalibreDB read before the writer opens). The
  action-time state read is `_pref_state(wdb, key, captured)`: through
  the real writer's connection at apply time (post-guard, closing the
  capture-before-guard staleness window), and the dispatch-captured
  value on the preview handle (whose restricted surface refuses raw
  reads; the capture matches the snapshot the preview was made from).
  Single-verb, so no two preference writes share a process.

## Decisions

Moved verbatim from roadmap.md's "Records kept" on 2026-11-24 (the role
split: decisions and constraints live in this file). roadmap.md keeps a
one-line pointer.

- **The plugin-lane rulings (Brandon, 2026-11-21):** the MIT host takes a plugin
  system as the next x.0's headline; the kiwidude68 calibre plugins port as GPL-3
  plugins in their own monorepo (VirInvictus/cquarry-plugins), derived from upstream
  with attribution, one-way imports, no GPL bytes in the MIT repos; plugins declare
  capabilities, the engine runs a custom-written test run at install, and a writing
  plugin is added only on recorded approval; extract-isbn ships first; and the
  charter's "no book deletion in set mode" non-goal governs the core set verbs only
  (a plugin's write actions ride the plugin approval gate plus the standing rails
  instead), which is what puts the find-duplicates merge inside the lane's law.
- **The plugin-lane rulings, amended 2026-11-21 (same day, the CLI-registry
  refinement):** plugins are git-sourced: the host keeps a registry of sources and
  plugins (a small inspectable store beside the persistent config, not SQLite; git
  rides the binary through the standard spawn seam, the closed dependency set
  holds); `plugin add` auto-detects single-plugin and multi-plugin repos from the
  manifests it finds, never from configuration; `plugin update --all` is the
  update surface, with write-capable changes re-gated through the approval
  harness and newly-appearing plugins reported as available, never auto-installed;
  and the POCs are 1:1 parity ports: every crosswalk row ports, GUI idioms map to
  named CLI twins, row deletion and the saved-regex search joined scope behind the
  gates, and deviations are recorded, never silent.
- **The plugin-lane rulings, amended 2026-11-21 (the version-floor ruling):** a
  plugin manifest declares its minimum supported cquarry AND calibrequarry
  versions explicitly beside api_version, never inherited or defaulted; all
  three gates check fail-closed at install, update, and load naming found,
  floor, and fix (the floor_refusal idiom), the cquarry floor judged against
  the engine the process actually imported (the version_guard.py honest-source
  rule, never dist metadata), updates that raise floors past the running stack
  refusing that plugin alone with the upgrade path named, and plugin list
  rendering floor-blocked plugins as blocked-with-reason.

- **The "Author - Title" stamp convention** (decided 2026-09-10; cited by
  tests/test_run.py): the stamp parser reads "Author - Title", the direction the real
  corpus uses (libgen.li names, verified in the 09-10 Redwall run). Calibre's import
  fallback guesses the opposite on purpose; stamp_pdf's preview mirrors Calibre, this
  parser does not. A corpus regression test pins the direction.
- **Acquisition policy answers (Brandon, 2026-09-06).** Phase 16, all four: flag
  naming as specced; `--batch-clear-rating` manifest-only; `--backup-dir` mandatory;
  `--set-rating ID 0` remaps to a true clear. Phase 17, all six: `#source` stamped
  from manifest provenance; `#audience` unconditional `Brandon`; a signed phase-1
  report IS standing consent for `--apply-lossy`, scoped to the files the report
  listed; duplicate-refusal files are refused and flagged `decisions_needed` while
  the batch continues; failed/ambiguous metadata downloads push to phase 3 (phase 2
  stays non-interactive); manifests are KEPT in `.claude/manifests/` as the durable
  machine-readable record.
- **The lossy classification record** (cited by tests/test_run.py): bindery's
  gate-accepted repairs are classed lossy via five marker keys
  (`stripped_pagination`, `stripped_broken_tags`, `stripped_watermarks`,
  `dropped_marker`, `stub_docs_dropped`); `_mirror_lossy` records the class per
  repair and only lossy-marker repairs fire consent decisions (3.49.0; in practice
  superseded by bindery 0.45.0's structured `fixes` records, which 3.51.0 consumes
  with the 0.45.0 floor gate).
- **The lossy-pending in-manifest resolution** (cited by tests/test_run.py): the dry
  phase-1 emits `lossy_consent` per flagged file; the reviewer sets
  `"resolution": "apply"` and re-signs; phase 2 drives the strips itself, flips the
  lossy records, and consumes the decisions, all-or-nothing (3.48.0). The
  `--apply-lossy` re-run path remains as the alternative.
- **The screener classification record** (cited by tests/test_scripts.py):
  within-batch, same-normalized-title + same-first-author pairs classify via
  `classify_titles` (3.52.0): identical-after-scrub stays `duplicate_refused`;
  colon-boundary containment is the `related` advisory (exit 1, never a refusal,
  recorded as `checks.related_works`); differing real subtitles over one shared base
  are `distinct`; arabic volume pairs separate via the 3.25.0 signature gate, roman
  declarations via declared-annotation comparison, bare ordinals via the
  trailing-ordinal check; surviving same-base volume pairs surface as the
  informational `batch_volumes` advisory (never a refusal, never exit-1). Named
  shapes: Moral Letters vols 1-3, Monster Vault 2, Arcana Unleashed: Deadfall,
  Mothership: Wages of Sin, the Wandering Inn flood guard.
- **Route decisions:** the tree audit shipped CQ-native (3.37.0), so calibredb
  check_library subprocess parity was SKIPPED by decision; @Name user-category
  resolution was SKIPPED by its own gate (the library has zero user categories and
  one saved search; if categories ever appear, the right home is cquarry's engine,
  not this frontend); the pypi-environment deployment policy was probed and REVERTED
  (REST policies are branch-type only and reject tag deployments outright; the
  release-tags-protected ruleset covers tags; a UI-applied policy is the recorded
  reopen piece, see the open box).
- **Phase non-goals (charter):** no EPUB pre-stamping was OVERTURNED by Brandon's
  2026-09-22 ruling (`stamp_epub.py` shipped 3.53.0, mandatory for all filetypes);
  no in-`~/Downloads` backups or writes beyond the stamped file; no library-copy
  deletion on duplicate hits (duplicates route to recoverable trash; the deletion
  question stays Brandon's); no `--get-id` alias (the verb is `--book`); no new read
  APIs (standing rule); no book deletion in set mode; no set-mode comment/description
  writes; no implicit library-wide predicates; no single-verb behavior changes; no
  dependency pinning; no GUI automation; no Goodreads/Amazon API work (downloads ride
  Calibre's own source plugins); no taxonomy or genre decisions in phase 2; no bulk
  anything (every write manifest-scoped); no replacement of the manual path (the
  skills' command lists remain the fallback and the documentation of record).
- **Do not "fix" as bugs:** the B023 hits in `tui.py` are false positives; every
  flagged lambda is invoked within the same loop iteration by `vir_tui.run_with_capture()`,
  so late binding never bites. Bind defaults only if the lint should be quiet.
- **Deferred with dated notes:** the two CI skips (`/usr/share/dict/words`,
  ghostscript (host tools, not code)); the db_util consolidation (the private
  connect_ro copies have genuinely drifted: reconcile needs Row rows and its own tmp
  layout). The shared test `_SCHEMA` builder deferred here on 2026-09-29 SHIPPED
  in 3.60.1 (tests/_fixtures.py: one canonical schema over what had grown to 19
  drifted DDL copies, plus build_library()/seed_book()); the CI skips and the
  db_util consolidation stay deferred.
- **By-author's-call records:** the "X, not Y" prose rhythm stays by author's call;
  the pre-v3.37.0 GitHub Release cutoff is deliberately scoped, never decided.
- **Manager-pass records (2026-09-12):** `ids=` scoping on `get_entities`/analytics
  is a recorded future cquarry promotion candidate with no consumer yet; a drill
  plan-line trailing space was the one cosmetic finding.
- **Historical:** the audit_epub companions were extracted to bindery-cli on
  2026-08-21 (commit 7fce60c; they ship there as `bindery audit`); every Phase 18
  upstream finding closed in cquarry 1.15.0/1.17.0; the Phase 18 "leave Phase 17's
  boxes ticked" note is honored by this ledger (the P0s were correctness debt on top
  of shipped surface, all since fixed).
