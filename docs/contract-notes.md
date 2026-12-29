# CalibreQuarry contract notes, the archive (4.31.4 back to 3.24.0)

Historical release contracts in newest-first order. [AGENTS.md](../AGENTS.md)
carries the standing rules and [the programmer contracts](programmer-contracts.md)
carry the current release notes and decisions.

## Programmer-facing contract notes (4.0.0–4.31.4)

- **EPUB metadata preservation (4.31.4, #367, #383, #384, #385).**
  `epub_archive` validates ZIP paths, member count and sizes, and the single
  container rootfile before archive rewrites. Normalization preserves the
  archive comment and unrelated member payloads. Date changes bind the
  Dublin Core prefix in scope and validate the candidate XML. Audit accepts
  a font-obfuscation declaration only when the scheme and stored, declared
  resource agree. Stamping verifies a staged copy before replacing the
  original. Reconcile and flush inspect the EPUB sibling before any
  book-level embed, regardless of which format prompted the write.
- **The run-verb JSON contract (4.31.0, #326).** Every run verb emits
  through `db_ops_common.emit_verb_json`; `verb_format(args)` is the
  only read of args.format. The external tools' own stdout (customize's
  plugin listing, debug-tools' output, device's output) wraps verbatim
  in an `output` key; the host never re-formats calibre's text.
- **The editor verb's contract (4.30.0, #330 Option A).** `run edit`
  launches `$VISUAL`/`$EDITOR` only (shlex-split, no editor guess: a
  guessed interactive editor hangs a script), refuses a non-TTY stdin
  with exit 2, and never half-writes (validation failures are clean
  exit 2s; the apply pass is one `run_write_batch`). Buffer ids only
  SELECT books; an entry for a book outside the target set refuses.
  The NON-NEGOTIABLES vocabulary is absent from the editable fields by
  construction.
- **The 2.20.0 floor adoption (4.29.0, #333).** The floor is a
  behavioral adoption, not a number: case-only `set_custom_column`
  writes now re-case the shared row (they silently kept the old
  spelling on 2.18), `saved_search_add` re-cases case variants instead
  of shadowing, dry-run disk preflights raise at plan time, and the
  other surfaces in the issue body ride unchanged. uv.lock relocks in
  the same pass (untracked, PyPI registry source). #332's 2.19.1
  notes-safety requirement is subsumed by the single bump.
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

- **Printed ISBN labels (4.28.0, #298).** `stamp evidence` extracts
  `labeled_isbns` from the same text as `isbn_snips`, including the
  copyright documents read at `--copyright-doc`. The new field preserves
  the source label and number spelling in scan order. Identical pairs
  collapse and distinct labels remain separate. The scan windows and
  `isbn_snips` contract stay the same.

- **Embedded intake stamps (4.27.0, #287).** `stamp intake` composes the
  evidence reader and the shared stamp driver. It corroborates the title
  seed with the embedded package or PDF tags because `ebook-meta` may
  infer a filename title on a clean exit. ISBN stamps come from the EPUB
  package and use cquarry for checksum validation and edition comparison.
  All recognized top-level ebook inputs get a result row. The shared
  driver checks coverage again before dispatch and checks the input stat
  for stampable intake rows. Apply uses the existing backup and read-back
  paths.

- **Restore and category reports (4.26.0, #292/#293).** The restore
  renderer consumes the engine's optional `conflicts` report in both
  preview and apply. It displays the engine's selection and the first
  carrying book ID for each value. Category output preserves the engine's
  expressions verbatim. An empty expression tells callers to skip query
  evaluation and use the node's book IDs when needed.

- **Phase 2 download deferral (4.25.0, #290).** `--no-download` gates the
  post-commit fetch and OPF apply for every pending row. A signed
  `metadata_download` decision with `detail: deferred_to_phase3` gates
  the same work for its named file. Phase 2 links an existing decision to
  the imported ID and saves the outcome with it. A retry skips rows that
  already have an outcome.

- **The 2026-12-20 sweep's coherence batch (4.24.0, #273/#276/#277/#280 +
  the bindery fold).** The annotation read doors resolve their request
  through ONE side-effect-free resolver (`modes/annotations.py`
  `resolve_annotation_request`: the `--user TYPE:` prefix parse, the
  `--user-type` disagreement refusal, the `--search` scope with
  absent-`None` versus empty-`set()` represented explicitly, and the
  zero-scope notice returned for the caller to print); the consequence
  is that the export door now refuses a qualifier disagreement BEFORE
  its render-path refusals (discovery/format/collection), the same
  order search mode always had: the coherence the refactor exists for.
  Focused annotation reads resolve titles through the engine's indexed
  `get_book` and never hydrate the catalogue; broad results retain the
  batched read (the engine's `list_books` filters over that same
  catalogue read, so it saves nothing here; the recorded reason the
  projection pretense was rejected in review). `run add`'s
  `add_missing` policy is frontend-only: it maps to the engine's
  `automerge="ignore"` + `merge_into` against a caller-found match, and
  the colliding-format skip reads the LIVE formats through
  `catalogued_format_path(..., verify=False)` on the write handle,
  whose connection sees uncommitted batch rows; that property is what
  makes an earlier row's merge visible to a later row's check, and no
  second connection may replace it. `opf_drift_compare` reads through
  the engine's `parse_opf` (one sidecar grammar); the fold's recorded
  narrowings: a metadata-less sidecar is now an `invalid OPF` drift row
  (it silently compared nothing before), a sidecar with multiple
  isbn-scheme identifiers compares the engine's dict answer (last wins)
  where the hand-rolled scan compared the first, and a stamped
  `calibre_book_id` from another book is a `calibre_id` drift finding
  on the read side, the mirror of #283 item 4's write-path note.

- **The cquarry 2.18 adoption (4.23.0, #282/#283).** The floor
  moves to `cquarry >= 2.18.0`: text sort keys fold case/accent,
  the genre distribution and series-gap readers arrive, and the
  frontend renders every shape the engine emits.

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
  modules). THE RULE: any name the tests patch on `cquarry_cli.run`
  `_run`, `_walk`, `_screen_duplicates`, `_drm_verdicts`, `_pdf_battery`,
  `_bindery_phase1`, `_stamps_from_embedded`, `_now_stamp`,
  `_drive_stamp`, `_fetch_metadata`, `_apply_opf`, `capture`,
  `declared_epub_cover`, and the phase entry functions must be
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
  (truthiness for store_true modes, `is not None` for value modes;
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

- **Run command validation (4.4.3, #195, #198).** Export and catalog
  validate output paths outside the library without creating anything
  during planning. Only an omitted catalog selection means all books.
  Database run verbs validate plans before checking whether Calibre is
  closed, and take any required backup before mutating files or rows.
  Polish commits its staged output and format metadata through cquarry.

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

- **Installed intake tools (4.0.0, #101).** Nine commands landed in
  `src/cquarry_cli/intake/` (stamp intake joined as the tenth in 4.27.0).
  The acquisition phases and stamp driver call
  the same tools in-process. External Calibre, bindery, and PDF/DJVU
  binaries still run through the subprocess seams. The installed commands
  and exit contracts are listed by `--help intake` and `--help json`.
  Optional curation tools ship in cquarry-plugins. The migration map is in
  `docs/companion-scripts.md`.
**Deferred with dated notes:** the db_util consolidation (the private
connect_ro copies have genuinely drifted: reconcile needs Row rows and
its own tmp layout).

## Programmer-facing contract notes (3.96.3–3.103.1)

- **The 3.103.1 reconciliation fixes (#114, #115).** Reconcile shares container rootfile discovery across normalization and scar checks. Before an apply that writes, it takes a timestamped database backup out of the library, with `--backup-dir` as an override. Size updates use one `WritableCalibreDB` batch after the file writers finish, including after a partial write failure. A scoped apply can recover a stale size even when the metadata already agrees. Calibre must be closed.
- **The 3.102.0 calibredb parity deepening over `cquarry >= 1.32.0` (#104).** `--search` adopts `list_books()` (`--sort-by`, `--desc`, `--limit`, `--offset`), field projection (`--fields`), `--count`, and `--ids-only`; `RestrictedView.list_books()` scopes direct callers too. Added read modes `--facets [QUERY]` (`--facet-fields`, `json`/`csv`) and `--categories` (`--category-sort name|popularity|rating`, `json`/`csv`) in `modes/facets.py`. Uniform `--format json` + `--output` wired across all 13 remaining read modes (`stats`, `format-stats`, `tags`, `series`, `wings`, `entities`, `reading-progress`, `columns`, `info`, `trash`, `identifierless`, `fts-status`, and all 6 `analytics` submodes, forwarding `--pace-granularity`). `--export-annotations` adds `--user`, `--kind`, `--style`, `--sort-by-cfi`, and `--format md|text` over `get_annotations_filtered()`/`export_annotations_markdown()` (CFI alignment keys on `(book, annot_id)` since filtered rows omit `id`); `--fts` adds `--fmt` and `--snippets`. `--book` and `--audit`/`--health` surface `data/` files, `page_metadata`, stored-vs-disk format verification (`format_metadata` + `format_hash`), and sidecar `metadata.opf` vs DB drift (`read_backup`), gated on on-disk book-dir existence so synthetic metadata-only fixtures emit zero false positives. Added `run data-files` (25th `run` verb, pure filesystem, `--book` uses `dest="book_id"` + `default=argparse.SUPPRESS`), `run trash --restore ID[,ID...]` (`--formats`, demands `--backup-dir` at `--apply`) and `--delete ID[,ID...]`, `--vl-add`/`--vl-delete`/`--vl-rename` in `schemawrite.py`, `--remove-entity` in `writeops.py` + `PlanGate.plan_remove_entity`, and `--save-original`/`--restore-original` on `run convert`/`run polish`.
- **The 3.101.0 architectural refactoring and plugin API v4 (#103).** Write-rail guards consolidate into `src/cquarry_cli/guards.py` (single `pgrep ^calibre` implementation at `_PGREP_TIMEOUT = 15`, `preflight_write_rails()`, `format_lock_error()`), wired across `schemawrite.py`, `setwrite.py`, `writeops.py`, `integrate.py`, `headless.py`, `run.py`, and `plugins/gates.py`; `run.py` imports `writeops.FORBIDDEN_COLUMNS` directly. `cli.py` splits the flat `run_p` parser into 24 per-verb subparsers (`_build_run_subparser`, shared `default=argparse.SUPPRESS` parents, `allow_abbrev=False` on `run`/`phase1` so `--apply` cannot silently abbreviate to `--apply-lossy`), rejecting invalid cross-verb flags with exit 2 while `helpcli.py` derives `VERB_FLAGS`, `verb_page()`, and `topic_json()` from the live subparsers. Extracted `headless.py`, `db_ops.py`, `opf_apply.py`, `modes/common.py` (`emit_json`, `load_custom_map`, `load_plugin_map`), `modes/stats.py:show_format_stats`, and `modes/display.py:show_identifierless`; `cli.py:_validate_mode_io` refuses unsupported `--format`/`--output` combinations with exit 2. `run.py:run_phase3` routes curation writes through `writeops.run_write_batch`. `tui.py` dispatches main and edit menus from declarative `_MAIN_MENU_SPECS` / `_EDIT_BOOK_SPECS` tables and exposes Identifierless Books, Rename Entity, Set Author Sort, Set Title Sort, and custom-column/plugin-data prompts. Plugin host bumps `_HOST_API_VERSION = 4` (backwards-compatible with 1-3), adding `PluginContext` context-manager support, `cache_dir()`, `library_key()`, `open_output()`, `progress()`, `page()`, `delete_files="trash"` on `plan_remove_book`, and full `writeops` `plan_*` coverage on `PlanGate`.
- **The 3.100.0 `vir-tui >= 2.6.0` adoption and large-library optimizations (#100).** All CLI presentation styling flows through `src/cquarry_cli/style.py` -> `vir_tui.core` (zero raw `\033[`/`\x1b[` literals in `src/cquarry_cli/` or the 7 migrated companion scripts; zero `cquarry.helpers.color` imports in `src/cquarry_cli/`), honoring `NO_COLOR`, `tui_active()`, and `--theme` / `VIR_TUI_THEME=hacker` while keeping `--format json` and `--help json` plain. `tui.py` routes notices through `vir_tui.notify`/`flash`, drops the dead `result == "fallback"` branch, and uses `vir_tui.INVALID`; long-running scans (`tree_audit`, `coversource`, file exports) use `style.progress_bar` over `vir_tui.progress`. `modes/export.py` streams JSON one record at a time via `JSONEncoder` (byte-identical output, O(1) extra RAM); `modes/trash.py` walks `.caltrash` via `os.scandir`; `modes/treeaudit.py` resolves claimed formats in one bulk `format_path_index()` query instead of per-book `get_formats()`.
- **The 3.99.0 dependency floors (`cquarry >= 1.32.0`, PATH `bindery >= 1.3.2`: #111, #112).** `_BINDERY_MIN_VERSION = (1, 3, 2)` closes the pre-1.3.2 measured-residual `nochange` hole (bindery #62): a `nochange` book with measured epubcheck residual errors/fatals carries top-level `problem`, so the flip gate refuses it into `manual_repair` instead of importing; pinned in `tests/test_run.py`. `cquarry >= 1.32.0` activates composite custom-column search, `add_book` defaults (phase 2's `clear_tags` clears `new_book_tags` while non-tag defaults survive), NFKD ASCII path transliteration, language-aware `title_sort`, `display.is_names`, CFI annotation sort / Markdown export, and `get_categories` sort parity; pinned by `tests/test_cquarry_132.py` (version-gated at 1.32.0).

- **The 3.98.7 silent-surface fixes (#92, #102, #95, #109).** tui's
  `_resolve_db_for_tui` gates the saved fast path, the
  DEFAULT_DB_PATHS fallback, and the prompt loop on `_db_opens` (a
  saved path that exists but does not open used to bounce forever);
  the prompt's corrupt-selection refusal reuses the Change-Database
  wording. show_recent/show_health/show_book_json take `output=` and
  route their JSON through `open_output` (stdout byte-identical
  without it; cli forwards `args.output` at all three sites).
  fts's status line rides stderr when out_path is None.
  `plugin run`'s `--apply` is `default=argparse.SUPPRESS` and
  verbs.cmd_run reads `getattr(args, "apply", False)` (the third
  SUPPRESS flag on that subparser).
- **The 3.98.6 companion-script seams (#88, #89, #90, #94, #105,
  #110).** reconcile's db_record and validate's author-sort sweep
  unpipe `authors.name` (`_unpipe_author`: cquarry's unpipe_author,
  the comma swap standalone) and the sweep orders `bal.rowid` (the id
  primary key's alias on Calibre's own schema; the MINIMAL test
  fixtures have no id column, so `bal.id` breaks them). screen's
  `_embedded_fields` cuts the author line at `" ["` BEFORE the `&`
  split, and an explicit `--db` resolving to nothing refuses exit 2
  (the `find_db()` fallback fires only on a MISSING flag).
  stamp_pdf accepts qpdf `(0, 3)` on both `--show-npages` and
  `--replace-input` and unlinks `.~qpdf-orig` in a finally.
  audit_duplicates_content: the scan holds only `fingerprints[bid]`
  + `sketches[bid]` (the shingle dicts are dropped immediately);
  candidate books re-extract their texts for the exact verification;
  `collect_books` reads the data table in ONE `db.conn` query; and
  `--ids` + `--search` is a usage refusal. audit_isbns: `_copyright_years`
  skips a year whose preceding text ends in "act" (the UK statutory
  line), and `epub_text` builds `_opf_declared_docs(zf)` (OPF
  `application/xhtml+xml`/`text/html` hrefs, OPF-dir-relative, joined
  by normpath) and passes it into `_is_epub_content_doc(name,
  declared)` -- extensionless spine docs are content; undeclared
  extensionless members stay out. dup_content's own `epub_text` was
  already spine-driven and needed none of this.
- **The 3.98.5 run-path recoveries (#91, #98, #108).** phase 2: the
  import batch is bracketed by `.import-journal.json` beside the
  manifest -- written before the batch (manifest path + pending files),
  removed only by the durable post-import save -- and a retry consults
  it: a byte-identical library match whose #source, title, AND authors
  all agree with the manifest's own record restores `imported_id`
  (`_recover_committed_ids`; the byte floor still refuses anything less
  agreeing, and the column-less library degenerates the stamp half via
  a caught `ValueError` from `load_custom_column`). phase 3: the whole
  answer file is validated before the writer opens -- per-book object,
  `tags` a list of strings (the per-character corruption class),
  `comments_html` a string, `fixes` an object -- so one malformed
  second answer refuses the file and a valid first answer never
  half-applies; empty tag lists keep their clear semantics. The
  re-drive: trigger files stage into a temp slice (one file per
  subdir), `_bindery_phase1(stage, ...)` drives THAT slice, report
  records are re-pointed at the real paths, and a failed copy-back
  joins the flip pass's failures -- the tree-wide residue is gone.
- **The 3.98.4 file-side verb hardenings (#85, #86, #87).** merge:
  a failed move raises `_MergeAborted` inside the batch (the duplicate
  keeps everything, partial registrations roll back, `copied` paths are
  unlinked in the `finally` when `merged` is False -- including on an
  unexpected exception, whose transaction WritableCalibreDB already
  rolled back); a same-named keeper file never overwrites (the copy
  derives `-2`/`-3` stems and add_format registers `target.stem`, not
  `src.stem`). polish: ebook-polish gets `(src, tmp)` and `os.replace`
  fires only after rc 0 AND a non-empty tmp; TimeoutExpired is a failed
  row (convert too, with the partial dst unlinked). flush: sizes are
  captured before the normalizers and re-synced in one
  `set_format` batch after the loop, JSON key `epub_sizes_resynced`.
  coversource: `_http_get` refuses non-http/https schemes BEFORE the
  Request (the og:image hop inherits the guard through `_fetch_url`),
  and `plan_cover_source` walks `get_all_books()` exactly once --
  `coverless` and `_sibling_index(all_books)` (covered list + folded
  author->id sets) share the walk, `_plan_one` takes the index, and
  `_covered_siblings(index, book)` preserves library order via the
  covered list; the plan walks once, pinned by a counting test.
- **The 3.98.3 write-rail tightenings (#99, #96, #93).** Set mode's
  `_validate` refuses a `.strip()`-empty `--from-search` (the truthiness
  source gate read it as present and the engine stripped it to an
  all-books read); read mode's empty-query contract is untouched. The
  backup name is reserved O_EXCL before any sqlite work (the collision
  loser takes the next suffix; a failed backup unlinks its own
  reservation, so no final-name partial db is ever left) -- pinned by
  the barrier test that parks both writers at their destination
  connect. output.py resolves BOTH sides with realpath and the
  directory guard refuses whole-component containment
  (`Path.is_relative_to`) before the makedirs; `refused_target`'s
  realpath comparisons flow into every `open_output` caller for free.
  Fixture rule this batch established: a test db lives in a dedicated
  library directory, never loose in /tmp -- the guard treats the db's
  parent as the library tree, so a loose fixture db makes all of /tmp
  the library and refused four test classes' outdirs until they moved.
- **The 3.98.2 bindery integration (#83, #84, #97, #80; the PATH
  bindery floor is 1.3.0).** `_BINDERY_MIN_VERSION` = (1, 3, 0): the
  phase-2 re-drive's refuse gate reads the per-book `applied` field
  and the phase-1 mirror reads the apply/apply_lossy decision split.
  Phase 1: trouble books (bindery status problem/error) keep
  needs_decision and carry a manual_repair decision naming the
  audit/repair statuses, and are never auto-approved (already-refused
  duplicate entries are skipped -- one gate per file); `_bindery_phase1`
  exit 1 with EPUBs present anywhere under the tree (the probe walks
  recursively, bindery's own epub-less semantics) is an
  invocation-error RuntimeError, epub-less stays the `{}` slice. Phase
  2: the re-drive triggers on any pending repair record on an APPROVED
  file (structural repairs apply without consent, #97); the all-or-
  nothing guard keys on PENDING flagged files -- an unconsented
  pending-flagged file refuses while any trigger exists, while an
  --apply-lossy mint's applied-flagged records (no consent decisions,
  the flag carried the consent) import untouched. The flip pass
  demands `applied` true with accept/partial + summary; a CLEAN
  re-read (audit clean, no repair record at all, or an explicit
  nochange) satisfies -- the #19 preemption and the pass's own retry;
  an `equal` verdict REFUSES (bindery's equal branch skips the apply,
  so the consented strip never landed). A failure SAVES the manifest
  (flips + per-file manual_repair decisions) before exit 1 -- the
  no-change retry deadlock is gone. (The tree-wide re-drive residue
  this note once carried is closed: 3.98.5 stages the trigger files
  into a temp slice, so bindery's sweep only ever sees this manifest's
  own files.)
  Phase 3: any nonzero bindery exit is mechanical trouble (1 named as
  an invocation failure, 2 as trouble found), reconcile's 1 is
  trouble, and the bindery-less PATH pre-check refuses before the
  answer gates, so a refused run never prompts. `_LOSSY_REPAIR_MARKERS`
  mirrors bindery's
  `_LOSSY_FIX_MARKERS` one-for-one (dead_font_faces_stripped in;
  stripped_presentational_attrs out, the recorded ruling on #80's
  open question).
- **The 3.98.1 plugin trust boundary (#81, #82; #102 part 4).** The
  plan face is `PlanGate` (no apply; `context.plan` and
  `context.write` are different singletons now). `WriteGate.apply`
  demands `backup_dir`: guard + `make_backup` before the batch, the
  setwrite order (usage before probe), PermissionError exit 1 and
  ValueError exit 2; `plugin run --apply` on a write-capable plugin
  requires `--backup-dir` at the host door. `cmd_update` gates before
  it overwrites: floors on BOTH branches, the whole `_registry_payload`
  refresh (version/api_version/capabilities/dir, not just the hash),
  and any failed gate rolls the clone back whole via `gitops.reset_to`
  with `last_commit` unrecorded. `payload_hash` excludes `.git/`
  (tracked content only; a fetch that grows the object database must
  never re-gate an unchanged plugin). The plugin topic is on all four
  help surfaces (overview line, epilog, `--help all`'s per-verb flag
  rows, `--help json`'s additive plugin section);
  docs/cli-reference.md's paste regenerated.
- **The 3.98.0 floors (`cquarry >= 1.31.0`, `vir-tui >= 2.5.4`) and the
  stored-size repair seam (#107, #106; #102 part 3).** The refresh
  action takes `(book_id, fmt, name, size)` and rides
  `WritableCalibreDB.set_format` -- `format_metadata` was never a
  write-class method, the plugin stats the real file through its read
  gate and passes on-disk name+size, and the identical-row path still
  queues the FTS/pages follow-ups (1.29.8's issue-#29 semantics, the
  point of a refresh); pinned by `TestRefreshFormatSizeAction` (red
  against the unfixed tree: three AttributeErrors). Search pins:
  quoted operands bind their operator prefixes and integer locations
  compare exact (`TestQuotedOperatorSearch`, gated >=1.29.6); the
  1.29.7 batch commit-integrity semantics ride the phase-2 suite per
  the issue's own regression contract. vir-tui had zero
  changed-symbol call sites (the #106 cascade check); the floor move
  is the whole adoption there.
- **The floor is `>=1.29.5`, and the piped-author read fixes are engine
  behavior this repo pins at two seams (3.97.0, issue #79).** cquarry
  1.29.3 (its issue-sweep audit wave, #20-#23) makes piped-stored comma
  authors answer on every read surface while hydrated rows stay raw
  piped. This frontend consumes the quoted `authors:=` search (every
  search surface routes through the engine) and the run tier's
  `precedent_tags` wrapper (run.py `_precedent_tags`); the adoption is
  the floor bump (pyproject + spec Dependencies line + the 2.1 prose
  sentence and per-bump bullet, `uv.lock` relocked) plus the
  version-gated seam pin `TestPipedAuthorReadSurfaces` over the fixture
  schema: the quoted search finding and its negative, the raw-piped
  hydration the `unpipe_author` display sites ride, and the wrapper
  answering on both the stored piped spelling it is handed and the
  display comma form the fix added. The 1.29.4 write-side fixes
  (trash-restore `opf:role` parsing, exact-spelling entity resolution,
  piped create-shape re-cases) and the 1.29.5 batch fixes (the
  causal-ordered FIFO for deferred filesystem work, per-setter
  SAVEPOINTs inside `batch()`) ride this repo's write verbs and the
  one-batch-per-pass rail pass-through; `get_all_link_maps_for_book`'s
  per-value return shape has zero call sites here (recorded in the
  spec bullet). Below 1.29.5 the pin skips.
- **The EPUB 3 identifier spellings (3.96.5, the issue sweep).** On a
  `version="3"` package (`_is_epub3_package`) the identifier surgery
  never touches `opf:scheme`: the attribute is illegal on EPUB 3
  `dc:identifier` (EPUBCheck RSC-005). Satisfiers migrate in place to
  the prefix spellings (`_epub3_identifier_text`: `urn:isbn:` for isbn,
  `scheme:value` otherwise (the two forms calibre 9.18's reader parses
  back, probe-verified 2026-11-30; refines-based `identifier-type` is
  EPUB-valid but INVISIBLE to calibre and would have broken the
  read-back arbiter), insertions carry no attribute, the slot is
  scheme-less bare uuid (`_slot_is_canonical`'s EPUB 3 face; the
  canonical-slot keep exists because a scheme-less slot would otherwise
  fall through to the remover), and writer-scheme extras outside the
  slot are REMOVED on EPUB 3 (prefix-spelling them would surface them).
  EPUB 2 behavior is byte-unchanged. `_identifier_parts` derives the
  scheme from the value prefix ONLY when `epub3` is passed; on EPUB 2
  the prefix parse would satisfy entries the attr-form surgery exists
  to rewrite (issue #78). One reader-construction boundary worth the
  line: calibre's EPUB 3 reader runs check_isbn on isbn values in ANY
  spelling (probe: the attr form too), so a check-digit-invalid DB isbn
  on an EPUB 3 book never reads back raw, a pre-existing EPUB 3
  condition this pass neither causes nor worsens (the EPUB 2 attr form
  reads back raw).
- **The companion-script seam notes (3.96.4, the issue sweep).**
  audit_drm's residue verdict splits on reachability: `_handler_object_referenced()`
  (256 MiB scan cap) finds the `N 0 obj` body carrying the handler
  signature and returns False only when no `N 0 R` pointer to it exists
  anywhere -- the inert post-heal corpse reads `CLEAN` with the leftover
  named (kind+detail render for CLEAN-with-kind rows too); a referenced
  dict, a wrapper-less bare signature, or an oversize file keeps
  `DRM_RESIDUE` (issue #71). EPUB content matching accepts non-packaging
  `.xml` outside `META-INF/`, `.opf`, `.ncx` in BOTH audit_isbns
  (`_is_epub_content_doc`) and audit_duplicates_content's fallback
  (issue #77). `db_util.resolve_db_path()` is the shared resolver for the
  db_util-backed scripts (dir -> `<dir>/metadata.db`, `.db` suffix as
  itself, None -> cwd, missing -> None so callers keep their own
  missing-path behavior; reconcile and validate_metadata keep their own
  local copies of the same shape);
  `connect_ro` resolves through it, and fetch_library_codes' read side
  rides `connect_ro` (locked-DB snapshot fallback gained). The three
  scripts' `--id` flags are `action="append"` behind per-script
  `ids_from_flags` (reconcile delegates to `parse_id_list` on the
  joined tokens; fetch's returns a set and raises for the setup error;
  issue #75).
- **The run-verb seam notes (3.96.3, the issue sweep).** `_scripts_dir()`'s
  fallback is `Path.cwd() / "scripts"`, absolute: the verbs hand
  `cwd=library_dir` to their subprocesses, and a bare relative path would
  resolve against the library (issue #72). The manifest's
  `checks.pdf_battery.findings` is the findings LIST verbatim with
  `avg_dpi`/`image_px` context beside it (was a bare count; issue #73),
  and check_pdf names the 1px=1pt digital-export class `digital_scale`
  (non-structural, like low_dpi) when the weighted ppi sits at the 72.0
  signature AND the largest embedded image reaches `_DIGITAL_MIN_PX`
  (2000 px long edge; the conjunction keeps a soft 120-dpi big spread a
  low_dpi). `duplicate_refused` entries carry
  `duplicate_of` (library hit: the matched book's id; batch hit: the
  sibling's path; issue #74), and phase1's summary prints the exact
  `cquarry run sign --manifest <path>` command. coversource's pdftoppm
  command carries `-cropbox` on both passes, so the spread-crop's IHDR
  coordinates stay comparable across renders (issue #76).
- **The plugin family dispatches BEFORE find_db, and `plugin run` binds its
  own library.** cli.py's main() routes `plugin <cmd>` right after the run
  dispatch; add/list/install/remove/update/verify are library-free, and
  `plugin run` resolves `--db` itself (cquarry.helpers.find_db when the
  flag is absent). The `plugin run` subparser's `--db` carries
  `default=argparse.SUPPRESS` so it can never clobber the top-level --db
  value (the argparse subparser-default clobber class).
- **Three version gates, fail-closed, honest sources.** manifest.py's
  check_floors refuses an api_version above the host contract (3), a
  cquarry floor above the IMPORTED engine's version (the module's own
  `__version__` / config.VERSION; dist metadata last because it lags
  checkouts), and a calibrequarry floor above this package's own version.
  Every refusal names found, floor, and fix.
- **The approval gate is the payload hash.** Approvals.approves is true
  only when the ACTIVE ledger entry's payload sha256 equals the live
  payload's hash (harness.payload_hash: sorted rel paths + bytes;
  `__pycache__` and `*.pyc` excluded so a load cannot change the hash).
  install, update's write path, and `plugin run --apply` all consult it; no
  flag bypasses.

## Programmer-facing contract notes (3.94.0-3.96.2, the plugin-era
fold, moved verbatim from AGENTS.md on 2026-12-01 at the ~10-section
threshold)

- **git sync is fetch + reset --hard FETCH_HEAD.** A bare fetch never
  touches the working tree, so update's hash compare would read a stale
  clone; registry clones hold no local work of their own, so gitops.sync
  hard-resets to FETCH_HEAD and returns the new HEAD. All git ops spawn the
  binary through the errors="replace" seam (the AST tripwire's blanket).
- **Plugin module loads are per-plugin unique.** harness.load_plugin uses
  spec_from_file_location under the name
  `cquarry_plugin_<plugin>_<module>` -- never find_spec, which consults
  sys.modules and would bind one plugin's load to another's file (the
  cross-test ENOENT class). Entry modules are single files resolved under
  the plugin dir.
- **The WriteGate carries the merge-field seams (3.95.3).**
  plan_set_authors/plan_add_tags/plan_set_languages/plan_set_rating/
  plan_set_pubdate/plan_set_publisher/plan_set_comments -- the
  fill/union half of a plugin merge. LANE RULE RE-PROVEN: the gates
  were written but left uncommitted when the dependent plugin tagged;
  commit the host BEFORE the dependent's tag.
- **The loader loads multi-file plugins (3.96.0).** The entry module
  gets submodule_search_locations = the plugin dir, so
  `from . import sibling` resolves under the unique per-plugin package
  name; single-file plugins unchanged, sys.modules protections intact.
- **The gate has two faces: plan and write (contract 3, 3.95.2).**
  `context.plan.X(...)` builds label/action pairs and is legal in dry
  runs (planning is label construction); `context.write.apply(...)`
  executes and demands the capability + a non-dry context. Plugins
  using `plan` declare api_version 3 / floor >=3.95.2.
- **The WriteGate plans action pairs too (3.95.1).** plan_add_format
  (the FILE copy stays the plugin's), plan_remove_format,
  plan_rename_entity, and plan_remove_book (confirm forced -- the
  approval + dry-run/apply layers ARE the confirmation). The scratch
  and canonical fixture schemas carry books_delete_trg; without it a
  removed book's data row strands.
- **`plugin run`'s tail is REMAINDER.** The verb tail passes verbatim
  (argparse never hands unknown option-likes to a `nargs="*"`); the
  host's `--apply`/`--library` precede the plugin NAME (3.94.2, the drill
  find). The library is the subparser's OWN `--library` flag, never the
  top-level `--db` re-declared with SUPPRESS: CI caught that clobbering
  the parent namespace value on Python 3.14; `args.library or args.db`
  is version-proof.
- **The config seam is contract 2.** PluginContext.load_config/
  save_config give each plugin an isolated config file under
  `CQUARRY_PLUGIN_HOME/config/<name>/` (atomic, unreadable-reads-empty
  with the path named); the plugin-API contract is 2, api_version 1
  plugins still welcome (3.95.0, the find_duplicates exemptions seam).
- **The WriteGate plans label pairs.** plan_identifier returns the
  `(label, action)` tuple run_write_batch iterates (3.94.1: the gate
  owns the label because the batch results print it; the bare-closure
  shape was never consumable and the port's suite caught it).
- **The scratch library is the verify fixture.** plugins/scratch.py builds
  the canonical schema (the tests/_fixtures shape, kept in step with it and
  documented as such; two seeded books) with no calibre binaries; verify
  rebuilds it every run.

## Programmer-facing contract notes (3.93.0 onward, the PDF front-window widen, issue #70)

- **The pages-1-4 window stays the default, and the widen arm fires
  only on a both-empty evidence window.** `_row`'s PDF branch scans
  the 1-4 text first; when `_isbn_snips(text)` and
  `_copyright_snips(text)` are BOTH empty,
  `_widen_pdf_front(path)` re-runs the `_run_pdftotext` seam
  (parameterized: `_run_pdftotext(path, last=4)`, so the pre-existing
  argv pin still holds) with `_PDF_WIDEN_LAST_PAGE` (12), and the
  widened text becomes the full front the snip scans and the
  3000-char display sample read. Either evidence class present in
  the window keeps it (the issue's own condition, pinned): a
  copyright-only or ISBN-only window never widens, so complete 1-4
  evidence cannot grow later-page noise.
- **The widen failure is a kept window, not a lost row.**
  `_widen_pdf_front` returns `(text, error)`; on any failure (a
  nonzero rc, OSError, TimeoutExpired) the caller keeps the 1-4 text
  and appends `widen: <reason>` to the row's error with the same
  composition the front failures use. Poppler clamps a `-l` past the
  last page silently (verified live over a crafted 2-page PDF), so a
  short PDF's widen is simply a whole-file read.
- **The row shape is untouched.** The bare-list contract, the
  thin-front census (which judges the post-widen front and quiets
  for rescued rows), EPUBs (never widened; the S&S rear-copyright
  spine shape stays the phase-1 skill's hand-scan class), and every
  field keep their semantics. Named deferred shapes: evidence past
  page 12 stays hand-scan. Tests: `TestExtractStampEvidence`'s widen
  win (both spawn signatures pinned through the `(path, last)` seam),
  the two no-widen guards, the widen-failure degrade, and
  `TestLivePdfWiden` over real poppler (skipUnless: CI has no
  pdftotext).

## Programmer-facing contract notes (3.92.0 onward, the junk-seed census, issue #68)

- **Two disarms ride the refused state, below the identifier binds.**
  In `_screen`'s pair loop the title+author refusal disjunct gains
  `and not junk_pair and not census_pair`, both gated on
  `verdict == "duplicate" and same_author` exactly like
  `placeholder_pair`, so they can never shadow the advisory branches
  (a one-sided junk seed binds nothing special). The ISBN/ASIN binds
  (the `if`'s first two disjuncts) outrank both, the issue-#50
  precedent, pinned both ways (junk pair + shared ISBN refuses on the
  isbn basis; census members are BY CONSTRUCTION identifier-free --
  `has_key` exempts shaped-ISBN/ASIN records from the groups).
- **Shape A is vocabulary; shape B is a census.** `_junk_seed_parts`
  returns the junk surfaces a record carries ("path title" via
  `_JUNK_TITLE_RE`: drive-letter prefix, any backslash, a
  `For <name>\` segment, a `.indd`/`.psd`/`.pdf` suffix -- forward
  slashes and colons are title punctuation, pinned; "tool author" via
  `_TOOL_AUTHORS`, exact case-folded membership, both curated sets
  growing as shapes surface). The census groups records by STRICT seed
  identity (exact case-folded title + first author, never
  `normalize_title`), keeps groups of >= 3 with no binding-capable
  identifier, and disarms their pairs with basis `identical seeds
  across N files`; the junk basis names the surfaces (`junk seed: path
  title + tool author`, `dict.fromkeys` order-preserving union of both
  sides' parts). Census membership keys on `str(rec["file"])`, the
  same string key the basis maps use.
- **The recorded trade, restated for triage:** a pair of identical
  real-looking seeds is the genuine-duplicate shape and refuses
  unchanged; a genuine no-identifier triplicate of one book takes the
  advisory (judged, never silent -- the library screen and phase 3's
  byte-identity floor are the backstops). The `run phase1` seam needs
  no change: `batch_related` + `batch_related_basis` are the issue-#48
  mirroring's existing surface, and run.py's refused set still derives
  from `library_hits`/`batch_duplicates` only. Tests in
  TestScreenDuplicateMatching (test_scripts.py): the War Claw trio,
  the MIRU trio, the pair-still-refuses boundary, the triplicate
  trade, the identifier exemption, the junk+ISBN precedence, the
  one-sided no-op, and the `_junk_seed_parts`/regex vocabulary units;
  the five disarm-dependent tests fail on the pre-fix module
  (stash-verified).

## Programmer-facing contract notes (3.91.0 onward, the cover-ladder batch, issues #67/#69)

- **The ladder is six rungs, and the page-2 arm is a conditional
  extension of the render rung, not a seventh.** Order:
  declared-epub, own-file, page1-render (with the issue-#69 page-2
  arm), djvu-render (issue #67), sibling, url. The `djvu-render` rung
  is `_plan_djvu` over `_render_djvu_page1`: one
  `ddjvu -page=1 -scale=150 -format=ppm` spawn (the issue's hand
  recipe; `-scale` is 150% magnification) whose PPM is re-encoded to
  PNG in stdlib (`_parse_ppm` + `_encode_png`, the blank gate's
  decoder twin -- every gate and `sniff_image_format` read PNG, so
  the re-encode grows no ImageMagick dependency). Gates: blank and
  landscape exactly as the PDF rung's, `--spread-crop` included (the
  crop slices the SECOND render's PPM raster at half its width,
  "measure the render, not the points"). No wrapper gate (pdftotext
  cannot read the format) and no page-2 arm: a blank-page-1 DJVU
  declines with its reason and the ladder continues -- the named
  deferred shape. The spawn is the `_run_ddjvu` module seam
  (`subprocess` timeout 300, the pdftoppm budget); a missing ddjvu is
  a decline detail (the render rung's shape), never a crash.
- **The page-2 arm fires ONLY on the blank-gate decline.**
  `_plan_render` returns `(data, detail, rung)`: `page1-render` or
  `page2-render` on a win, and `_gated_render` returns a third element
  flagging the blank class -- a wrapper banner, a landscape spread, an
  unreadable render, or a spawn failure never retries. A page-2 win's
  detail carries the provenance ("... (page-1 was blank)"); a page-2
  miss composes both reasons ("page-1 is blank (...); page-2 <why>"),
  and the wrapper gate runs on page 2's own text layer
  (`_page_markers(pdf, page)`). A one-page PDF's page-2 attempt is the
  spawn failure path (poppler refuses the range) and lands in the
  composed decline honestly. Rung 3's success branch in `_plan_one`
  takes the rung name from `_plan_render`, so reports never say
  `page1-render` for a page-2 cover.
- **PDF outranks DJVU, and a book carrying both formats tries each
  rung in order.** The rungs are independent: each contributes its
  decline reason to `notes` on a miss. The no-render default decline
  reads "no declared EPUB cover, no PDF/DJVU to render, no covered
  sibling". Tests: `TestDjvuRenderRung` (win byte-identical to the
  re-encode, blank/landscape declines, the raster-slicing crop,
  squashed stderr, unreadable PPM, PDF priority, the stub-db default
  string), `TestPage2RenderArm` (win + apply, both-blank composition,
  the three no-retry declines, the page-2 crop), `TestPpmAndPngHelpers`
  (parser tolerance: header comments and whitespace runs; refusals:
  P5, 16-bit maxval, truncation), and `TestLiveDjvuRender` (c44-crafted
  DJVU through the real spawn; skipUnless both binaries exist, CI has
  neither). The `_fake_pages` per-page mock keys on the `-f` value, so
  a fake the page-2 arm reads must be declared per page.

## Programmer-facing contract notes (3.90.0 onward, the cquarry 1.29.2 floor, issue #66)

- **The floor is `>=1.29.2`, and the empty-name clear is engine
  behavior this repo only pins.** cquarry 1.29.2 (its audit-fix wave,
  issues #13/#14/#15) makes `WritableCalibreDB.set_series`/
  `set_publisher` clear the link on an empty or whitespace-only name
  (the series row prunes and `series_index` resets to 1.0) instead of
  INSERTing a ghost entity row. This frontend's `op_set_series`/
  `op_set_publisher` (writeops.py) pass `name` straight through, so
  the adoption is the floor bump (pyproject + spec Dependencies line +
  the 2.1 prose sentence and per-bump bullet, `uv.lock` relocked) plus
  the version-gated seam pin `TestSetSeriesPublisherEmptyNameClears`
  driving `--set-series`/`--set-publisher` over the fixture schema:
  empty-series clear with index reset and no ghost row, the whitespace
  form, the empty-publisher prune, and the real-name guard. The
  `--set-series` help's `"" clears` claim was documentation of intent
  all along; below 1.29.2 the engine ghost-rowed it, and the pin
  skips there. The cquarry#14 pages-rescan flip (format writes queue
  the rescan before the FTS-sidecar gate) and the cquarry#13
  publishers `get_entity_book_ids` fix have no frontend seam (pass-
  through and zero call sites respectively); recorded in the spec
  bullet for completeness. The floor-pin test
  (test_version.py) holds the spec 2.1 prose floor sentence to
  pyproject.

## Programmer-facing contract notes (3.89.0 onward, the CLI-surface batch, issues #57/#58/#59)

- **The compact formatter has ONE behavior: wrap, never truncate.**
  `_flag_rows` (helpcli.py) lost its ellipsis path and its ignored
  `detail_limit` parameter (the body always truncated at
  `width - indent - pad` regardless of what the callers passed). A
  description that fits the detail column rides the flag's line; a
  longer one starts on the same line (first wrapped chunk after
  `token.ljust(pad)`) and continues beneath it, aligned at
  `indent + pad`; a token >= pad keeps its own line with the help
  wrapped at `indent + 4` (the deep-dive shape, unchanged).
  `_truncate` is deleted. The overview carries ONE `also:` block (the
  write/set/run pointers and the TUI line under one header) and the
  exit legend `exit codes: 0 clean, 1 findings (mode-dependent) or a
  failed apply/live-Calibre refusal, 2 usage.` The README's "Full help
  output" block is a paste of this surface and was regenerated in the
  same pass (its stale "23 run verbs" prose corrected to the pinned
  24) -- regen it whenever the overview rendering changes.
- **`--help json` grows `topic_details`; nothing else moves.**
  `TOPIC_DETAILS` (helpcli.py, module constant) maps every topic in
  TOPICS to `exits` (string or None) and `gates`/`modes`/`writes`
  annotations; the payload carries it under the new top-level
  `topic_details` key. The `read` and `run` exit strings are the same
  literals the prose pages print: `topic_read` and `run_overview`
  render `TOPIC_DETAILS[...]["exits"]` directly, and
  TestHelpJsonTopicDetails pins both substrings, so the machine
  surface and the human pages cannot drift. `topics` (the name list)
  and `groups` keep their exact shapes; the additive-only house rule
  holds.
- **`--recent` is a json list mode.** `show_recent(db, count, *,
  quiet, fmt=None)` (modes/display.py) emits the slim row shape (id,
  title, authors as the raw list, added date, rating as the STAR
  value, tags, series, series_index) when `fmt == "json"`, and the
  pretty listing otherwise (the TUI's positional call unchanged). The
  cli door refuses non-json `--format` at the `--health` guard's
  shape (`--recent supports --format json only`, exit 2) BEFORE the
  listing runs.

## Programmer-facing contract notes (3.88.1 onward, the correctness batch, issues #56/#63/#65)

- **The DRM trailer read is anchored, and the fallback is the old
  window.** `_pdf_has_encrypt_dict` (audit_drm.py) now parses the file's
  LAST `startxref` from a 64 KiB tail read, then reads a second 64 KiB
  window AT that offset (so a giant classic xref table whose trailer
  sits before the tail still judges) and tests /Encrypt membership in
  the FIRST balanced dict span (nested `<<`/`>>` tracked) after
  `trailer` (classic) or after `obj` (xref stream, the modern shape,
  pinned both ways). Any unparseable shape -- no startxref, garbage
  digits, an offset outside the file, no dict found -- returns None from
  `_encrypt_at_live_trailer` and the caller falls back to the
  whole-tail substring, the exact pre-#56 answer, so damaged files
  never change class and the qpdf-unavailable fallback path (the
  "encrypted-unclassified" BENIGN verdict) reads the same anchors.
  `/Encrypt` inside a STALE trailer (the issue's incrementally-decrypted
  shape) is invisible to the anchored read; the conservative direction
  is pinned: an appended update whose own trailer still carries
  /Encrypt still reads DRM.
- **`_EDITION_TOKEN` matches `_ANN_TOKEN`'s alternation.** The strip in
  normalize_title carried `\d+` alone (issue #63); it now carries
  `(\d+|[ivxlcdm]+)`, token-anchored identically, so the colonless
  roman pairs ("Dune Book I" vs "Dune Book II") strip to equal bases
  and the annotation gate's volume_sibling verdict fires. Word
  look-alikes after the token ("book mix") strip like the annotations
  always accepted them -- the same recorded trade, never a new one; the
  STRICT grammar (`_ROMAN_FORM`, the 100 cap) stays the property of the
  BARE trailing-ordinal rule, which has no token anchor to protect it.
  Mixed-spelling pairs stay no-match (annotations agree on parsed
  value, the arabic signature's one-sided silence holds).
- **reconcile's calibre_running is the anchored prefix.** The 2026-10
  standardization missed this one probe (issue #65): `pgrep -x calibre`
  can never match the calibre-parallel workers (comm truncates to
  "calibre-paralle"), so --apply under-refused while a worker touched
  the DB. The probe is now `pgrep ^calibre`, names only never command
  lines, with `TestCalibreRunningGuard` pinning the fetch_library_codes
  guard class's two properties (name-only, worker-reaching prefix).

## Programmer-facing contract notes (3.88.0 onward, the pipeline-flow batch, issues #60/#61/#62)

- **Phase 2's blockers filter has a third exemption, keyed on the file's
  verdict.** The filter (run.py, `run_phase2`) exempted
  `metadata_download` decisions and a resolved `lossy_consent` ("resolution":
  "apply"); it now also exempts a `duplicate` decision whose `file` appears
  in the manifest's `files` with verdict `duplicate_refused` (issue #60: the
  verdict IS the resolution; the decision and its match detail stay in
  `decisions_needed` as the durable record, never consumed or removed). The
  exemption is keyed by path equality against the refused set built from
  the CURRENT manifest; a duplicate decision naming any other verdict (a
  hand-edited or stale pairing) still blocks, fail-closed. The phase-3
  answer gates are untouched.
- **The cover ladder is five rungs; rung 2 is own-file.** Order:
  declared-epub, own-file, page1-render, sibling, url. Rung 2 (issue #61)
  walks `_OWN_FILE_FORMATS` (`AZW3`, `MOBI`, `AZW`, `PRC`, that priority)
  over the book's own format rows: each present file goes through
  `_embedded_cover(path, workdir)`, which spawns
  `ebook-meta <file> --get-cover <workdir>/owncover` (the `_run_ebook_meta`
  module seam, 120s), reads the written file, and accepts it only when
  non-empty AND `sniff_image_format` says JPEG/PNG; any miss (a failed
  spawn -- a missing binary lands here, the render rung's shape, there is
  NO which() guard -- the tool's last stderr line, no file written,
  non-image payload) contributes a `{FMT}: {reason}` note and the ladder
  continues exactly as before. The rung sits above page1-render on purpose:
  the publisher's embedded cover is the declared art, not a reconstruction,
  so it outranks any render; the gates (blank/wrapper/landscape) are
  render-rung machinery and do not apply. Row detail names the format:
  `{N} KB from the {FMT} file's embedded cover`. No live suite class: a
  real azw3 needs a calibre conversion to craft, and the seam contract is
  pinned by the mocked class (`TestOwnFileRung`).
- **reconcile knows the azw3/mobi permanent-drift class, and the summary
  no longer lies about it.** `format_limited(fmt, drift)` (issue #62) is
  True iff fmt is in `FORMAT_LIMITED_FORMATS` ({AZW3, MOBI}) and every
  drifted field is in `FORMAT_LIMITED_FIELDS` ({identifiers, series}) --
  the fields the calibredb azw3/mobi writer provably cannot carry. The dry
  run splits the checked line ("N format-limited (azw3/mobi
  identifiers/series; documented, not actionable)" only when N > 0), marks
  such rows "(format-limited)" in the DRIFT block, prints the
  "Run again with --apply" advice only when actionable drift remains, and
  a class-only pass exits 0 with a "Nothing actionable" note. On --apply,
  `fl_residuals` split out of `verify_embedded`'s residuals BEFORE the
  failure accounting: they print as the FORMAT-LIMITED block, never set
  `ok = False`, never join the summary's failed counts, and a class-only
  apply is DONE at exit 0 with the count appended. Exit contract: 0 means
  no ACTIONABLE drift; a real residual (EPUB identifiers, wrong title,
  anything outside the class) fails the run exactly as before, and the
  mixed-pass split is pinned. The classification is per-ROW, never
  per-batch: one scarred EPUB beside three format-limited azw3 rows still
  exits 1.

## Programmer-facing contract notes (3.87.0 onward, the battery-and-mirror batch, issues #53/#54/#55)

- **The PDF DRM verdict is three-valued, and the trailer is the
  arbiter.** `classify_pdf`: a handler signature with a trailer
  `/Encrypt` reference stays `DRM` (an encrypted PDF always references
  its dict from the trailer; that is how a reader finds it), a signature
  WITHOUT one is the new `DRM_RESIDUE` -- the orphaned corpse of a past
  decryption (issue #53's live shape: the Tea book's complete ADEPT
  dictionary unreferenced in the xref space, qpdf "not encrypted",
  exiftool writing and reading back fine). `Verdict.is_drm` is unchanged
  (`DRM`/`ERROR`), so run.py's first-token quarantine gate needs no
  change: `DRM_RESIDUE` rides `checks.drm` verbatim and the file approves
  exactly like BENIGN. The audit's own summary grew a residue count and
  the FOUND clause names it ("heal before stamping"), exit 1 so a
  residue-only scan is still seen. The named residual: the 2026-09-17
  z-library class choked exiftool on exactly this shape, so residue is
  usually inert but not provably so -- the verdict's detail carries the
  one-shot heal (`qpdf --replace-input`, page count verified), and the
  phase-1 skill's residual-ADEPT paragraph now says heal on sight.
- **check_pdf's `<files-or-dir>` usage is true again.** `_expand_targets`
  expands directory arguments to the PDF/DJVU files under them,
  recursive, sorted (audit_drm's directory-mode convention, so the DRM
  scan and the battery of one pass cover the same population); explicit
  file paths pass through unchanged (an explicit non-PDF still reports
  its unknown header), and zero expanded targets is a setup error (exit
  2) before any spawn. The runner's internal call passes explicit files
  and is byte-identical.
- **The advisory mirrors ride the title verdict, not the credits.** The
  `elif not same_author: continue` gate that sat between the
  duplicate lanes and the related/volume branches is gone (issue #55):
  a containment advisory (`verdict == "related"`) surfaces regardless of
  the credits -- differing credits carry the issue-#48 evidence-state
  basis via the shared `_title_only_basis` helper ("title only, authors
  differ" / "title only, authors absent on one side"), agreeing credits
  keep the legacy unbased shape byte-identical -- and `volume_sibling`
  advisories fire regardless of the credits (a multi-volume set's
  credits legitimately differ per volume). The judge's `volume_sibling`
  rule gained the trailing BARE ordinal on the full title: arabic or
  strict-grammar roman within the practical range (`_MAX_BARE_ROMAN`
  100, so the word "Mix" (1009) never reads as a numeral), BOTH sides
  declaring, values disagreeing, one stripped stem; one-sided and
  same-value spellings ("Foo I" vs "Foo 1") stay no-match, and the core
  rule's strip is roman-aware while keeping its one-sided semantics.
  Library-door blast radius: none -- volume_sibling verdicts were
  dropped there before (None) and are dropped now; the title-only lane
  still filters to `duplicate` only.
- **The live mechanism is on the record because the manifests carried
  it.** The 2026-11-11 vetting mint mirrored "LA Adventures" I/II
  through the issue-#48 lane because the unstamped seeds read
  same-author ("Unknown" == "Unknown"); the stamped completed/ mint's
  real per-volume credits dropped BOTH live pairs (the FAQ containment
  pair at the author gate, the I/II roman pair at the judge, whose
  base-level ordinals fired no rule at all). The re-mint that gets
  signed now carries both mirrors. Tests:
  `test_containment_pair_with_differing_credits_surfaces`,
  `test_bare_roman_volume_pair_with_differing_credits_is_advised`,
  `test_same_author_containment_keeps_the_legacy_unbased_shape`
  (byte-identical legacy), `test_distinct_verdict_with_differing_
  credits_stays_silent` (the widening is advisory-scoped), the judge
  pins (`test_bare_base_roman_ordinals_are_volume_siblings` and the
  guard/same-value/one-sided pins), `test_orphaned_adept_dict_is_
  residue` + `test_residue_is_not_a_drm_verdict` + the
  trailer-`/Encrypt` DRM pin, `TestCheckPdfTargets`, and run.py's
  `test_drm_residue_verdict_is_not_quarantined`.

## Programmer-facing contract notes (3.86.0 onward, the cquarry 1.29.1 floor, issue #52)

- **The floor is `>=1.29.1`, and the flip assembly is engine behavior
  this repo only pins.** cquarry 1.29.1 (upstream 748482e) transcribes
  upstream's `author_to_author_sort` assembly verbatim: the comma
  rides the surname token alone, the given names space-join behind it,
  suffixes stay trailing (`Egremont, Carlton III`), and a lone usable
  token sorts bare with prefixes dropped. The phase-2 import batch's
  `add_book(title, authors)` call is this repo's one seam onto the
  surface; `set_authors` rides the same helper. The frontend changed
  zero lines: the adoption is the floor bump, the spec's 2.1 per-bump
  bullet, and the pin.
- **`TestImportAuthorSortFlipParity` (tests/test_write_flow.py,
  version-gated, skipped below 1.29.1) drives the verb's call shape
  over the fixture schema** and asserts the row's `authors.sort` AND
  the book's `author_sort` TOGETHER (the two places the broken shape
  showed): `Kemp, Paul S.` for `Paul S. Kemp`, `Egremont, Carlton
  III` for `Carlton Egremont III`. Both facts verified live against
  1.29.0 (which stores `Kemp, Paul, S.` in both places) and 1.29.1
  before the bump landed, the #49 verification shape.
- **Broken rows are a library-lane residue, deliberately not repo
  code.** Author-row reuse stores the row's sort verbatim by design,
  so books imported while on 1.26-1.29.0 never converge; the repair is
  one `set_author_sort_name(display_name, proper_sort)` call per
  affected row, screened by "a stored `authors.sort` containing a
  comma immediately after the first given name". The phase-3 skill's
  flawed-sort-keys entry-state paragraph names the same screen and
  stays (its scope widens from the live batch to every pre-1.29.1
  row); its "once cquarry#11 ships this becomes archaeology" tail is
  now true.

## Programmer-facing contract notes (3.85.0 onward, the placeholder-advisory batch, issue #50)

- **The full-placeholder pair binds nothing, and the advisory is its
  surface.** `_PLACEHOLDER_TITLES` (screen_duplicate.py) is the
  curated sentinel set -- `untitled`, `untitled document`, `unknown`
  -- with exact case-folded membership through `_judge_form` (the
  title judge's own stripping), so a furniture suffix the judge
  strips ("Untitled (z-library.sk)") reads as the sentinel it
  normalizes to; the set grows as shapes surface, the `_IMPRINT_TAG`
  precedent. In `_screen`'s batch loop, `placeholder_pair` requires
  verdict `duplicate` + BOTH titles sentinel + BOTH sides
  `_real_authors`-empty (the 3.83.0 no-author-evidence rule), and its
  only effect is suppressing the title+author refusal's third
  disjunct: the pair lands in `batch_related` both ways with basis
  "placeholder title, no author evidence". ISBN/ASIN binds sit in the
  FIRST branch and outrank the disarm (a shared real edition key over
  placeholder titles still refuses, `isbn` basis); the `elif` chain
  order makes the advisory reachable exactly when that third disjunct
  was the bind. run.py consumes it unchanged (the issue-#48
  `batch_related_basis` mirroring); the report line is the existing
  "related within batch (judge)" idiom.
- **The library door stands down only for a FULL-placeholder record.**
  The gate is `not (_is_placeholder_title(title) and not
  _real_authors(authors))`, never the title alone: sentinel title +
  real credits keeps the strict pair search, the surname supply, and
  the title-only lane (the strict search cannot match an unstamped
  "Unknown" row's author, so no false bind is possible there, and a
  work genuinely titled "Untitled" keeps its doors -- the title-only
  lane reads the unstamped row honestly as "title only, authors
  differ"). The false-bind the skip closes needs an unstamped
  placeholder ROW in the library (any import made outside the stamp
  flow); a stamped library can never produce one.
- **Boundaries pinned, deferred shapes named.** The filename-seed
  path (issue #5) is untouched and structurally disjoint (an exact
  sentinel holds no paren group, so `_filename_seed` returns None).
  Sentinel titles over REAL agreeing authors still refuse (the
  credits are the only real evidence; deferred under the
  grows-as-shapes-surface doctrine;
  `test_placeholder_title_with_real_agreeing_author_still_refuses`
  pins it). Tests:
  `test_placeholder_metadata_pair_advised_within_batch_not_refused`
  (the issue's live shape, both ways, with the library-hits-empty
  assertion),
  `test_placeholder_title_carries_no_library_evidence` (the fixture's
  unstamped row binds nothing),
  `test_placeholder_title_with_real_author_keeps_library_routes` (the
  narrowing's boundary: the title-only lane supplies the unstamped
  row as related), and `test_placeholder_pair_sharing_isbn_still_
  refuses`; fixture book 11 ("Untitled"/"Unknown") models the
  unstamped import.

## Programmer-facing contract notes (3.84.0 onward, the cquarry 1.29.0 floor, issue #49)

- **The floor is `>=1.29.0`, and the date-search vocabulary is engine
  behavior this repo only pins.** cquarry 1.29.0 mirrored Calibre 9.18's
  new date words (`lastmonth`, `thisyear`, `lastyear`, `N monthsago`,
  `N yearsago`, upstream d318054731) into the grammar beside the
  `today`/`yesterday`/`thismonth`/`N daysago` forms it already carried.
  Every search surface routes through the engine (`db.search` at the
  cli read surface, the `--restrict` resolve point, wing resolution),
  so the frontend changed zero lines: the adoption is the floor bump,
  the spec's 2.1 per-bump bullet, and the pin.
- **`TestDateSearchVocabulary` (tests/test_search_dates.py,
  version-gated, skipped below 1.29.0) pins the issue's two shapes at
  the seam.** Two books at fixed relative offsets keep the test stable
  at every calendar position: `date:thisyear` binds by added year
  (today's timestamp matches, 3-years-back does not), and
  `pubdate:<2yearsago` bounds at the first of the month 24 months back
  (`_months_ago(today, 12 * 2)`: the old book matches at 36 months
  back, the fresh one does not). The sweep pins the five-word surface
  with the months word judged semantically at month precision
  (`pubdate:<13monthsago` matches the 36-month-old book,
  `pubdate:<48monthsago` matches nothing), in the glued spelling the
  calibre manual documents and the quoted spaced form alike. The
  lexer's bare word is `[^"()\s]+` (upstream `_TOKEN_RE`), so an
  UNQUOTED spaced spelling never reaches the date parser:
  `pubdate:<3 monthsago` is a year-3 filter ANDed with a text match,
  silently empty -- the trap the sweep's old spaced entries fell into
  before the code-review pass caught it.
- **Precision follows the engine's standing rule, on the record because
  patrons will ask:** month words compare year + month, year words
  compare year only, and the ago forms bound at the first day of the
  month N months back (upstream 9.18's own semantics, not this repo's).

## Programmer-facing contract notes (3.83.0 onward, the new-edition advisory, issue #48)

- **The judge's edition strip is two-vocabulary now, and the lane that
  matters is supply, not classification.** `_EDITION_TAG` matches digit
  ordinals (`2nd`) and spelled-out ones (`first`..`twelfth`) before
  `edition|ed`, same lookahead anchors; the strip runs wherever
  `_strip_noise` runs (every compared string) and nowhere else (the
  volume rules still read the RAW title, pinned by the
  `Volume 1, Second Edition` vs `Volume 2` pin). But the live pair was
  silent through BOTH doors even with a hypothetical strip: the library
  door's supply is a surname search on the file's FIRST author, and a
  2e writer room shares no surname with the held 1e trio, so the held
  row never reached `classify_titles`. The fix is `_library_hits`'s
  title-only lane.
- **The title-only lane fires only when every conclusive door missed**
  (`title and not hits`), and that gate is load-bearing: once a book is
  imported, its own row self-matches `title+author` and shadows the
  lane, so a post-import re-screen does not re-surface the pair (the
  phase-1 scenario -- files not yet in the library -- is where the lane
  lives). The lane searches `title:<normalize_title(title)>` (contains,
  accent-folded) and classifies each candidate; ONLY a `duplicate`
  verdict surfaces. Author-agreeing duplicates land in HITS with basis
  `title+author` (the conservative path: a supply-gap edge must never
  downgrade a refusal to an advisory), author-differing ones in RELATED
  with basis `title only, authors differ`, and an all-placeholder
  author list (`_real_authors`: `Unknown` is no author evidence) reads
  `title only, file has no authors`. Containment verdicts are dropped:
  base-EQUAL titles by different hands are the edition signal,
  base-PREFIX pairs by different hands are half the library.
- **The within-batch mirror is a new refusal-adjacent surface.**
  `verdict == "duplicate" and not same_author` lands `batch_related`
  both ways plus a `batch_related_basis` map ("title only, authors
  differ" / "title only, authors absent on one side"), inserted BEFORE
  the `elif not same_author: continue` so only the duplicate-verdict
  shape widens; related/volume verdicts with differing authors stay
  silent, exactly as before. `isbn_conflict` deliberately does not
  suppress the advisory (different valid ISBNs are what an edition
  looks like); the same-author + `isbn_conflict` silence itself is
  3.68.0's recorded acceptance and did not move.
- **The verdict shape is advisory everywhere: no refusal source
  changed.** run.py's refused set still derives from `library_hits`/
  `batch_duplicates` only. The related notes in the manifest grow an
  optional `basis` key (from the descriptor or `batch_related_basis`);
  author-gated notes stay byte-identical (`{"with", "title"}`). The
  report's related line puts the basis after the id in the hits-line
  idiom and swaps the hint text per class; UNbased rows render one
  unbroken yellow span, byte-identical to 3.82.0.
- **Deliberate widenings, each pinned:** the no-ASIN Mabinogion imprint
  twin and the same-surname different-author twin ("Sara Alexander")
  now surface as advisories (the old `([], [])` pins are rewritten to
  name the advisory); same-author spelled-edition twins REFUSE
  (`test_same_author_spelled_edition_twin_refuses`, the #17
  compare-then-rule precedent). The phase-1 skill's
  TWO-SCREEN-BLINDNESSES workaround paragraph is retired in the same
  release.

## Programmer-facing contract notes (3.82.0 onward, the ebook-block corroboration, issue #47)

- **SELF_ID_RE's binding vocabulary is two-shaped, and both halves
  grew.** The parenthetical group knows `epub|kindle` beside the ebook
  spellings it already carried, and the binding-label group
  (`<binding> isbn/edition`) knows `e-?book|epub|kindle` beside
  paperback/hardcover/hardback. The live shape (11536 A Christmas of
  Chaos) corroborates exclusively this way: "Ebook ISBN:" labels the
  Kindle number, "(Epub)" tags the bare EPUB number on the next line,
  and the page's rights lines sit 472-718 characters above the
  numbers, past the 260-char window. The window stays 260
  deliberately: the doctrine is furniture NEAR the number, and the
  vocabulary, not the horizon, is what grows.
- **The misdiagnosis is on the record because the issue carried it.**
  The issue's three suspects (an unlabeled continuation line,
  single-digit hyphen groups, the parenthetical tags as match
  blockers) were all already handled by the 3.78.0 patterns: both
  numbers matched, the first was already in `printed` as a labelled
  find. The failure was the claimed set staying empty (a labelled find
  never corroborated), which classifies NO_ISBN_PRINTED even with the
  stored ISBN's sibling in hand. The diagnostic shape worth keeping:
  `_scan(full_text)` returning `every` non-empty with `mine` empty
  names corroboration vocabulary, never the number patterns.
- **The blast radius was measured, not assumed.** A seeded 150-book
  sample over the live library (seed 47) moved exactly one row beyond
  the specimen: 561 Wings of the Storm, the same mechanism (its own
  bare-printed ISBN corroborated by a nearby binding tag),
  NO_ISBN_PRINTED -> CONFIRMED. Nothing moved toward a finding, and
  the issue's honest-NO contrast (11537) stays NO_ISBN_PRINTED.
- **Tests** (tests/test_audit_isbns.py):
  `test_the_issue_verbatim_ebook_isbn_block` pins the verbatim page
  text, both numbers printed AND self-identified on label+tags alone;
  `test_main_confirms_the_ebook_block_shape` drives the end-to-end
  rescan path through main() over a mid-book copyright doc the window
  misses, corroborated only by the label and the binding tags
  (`_library` takes the stored isbn now).

## Programmer-facing contract notes (3.81.0 onward, the cover.jpg-only contract, issue #46)

- **The floor is `>=1.28.3`, and the cover naming is upstream behavior
  this repo only pins.** cquarry 1.28.3 aligned both sides of its cover
  surface with Calibre's own reader, which reads ONLY `cover.jpg`
  (`calibre/db/constants.py` `COVER_FILE_NAME`; zero cover-filename
  references in `calibre/db/backend.py`): `set_cover`/
  `add_book(cover=...)` write the file as `cover.jpg` ALWAYS (PNG
  payloads verbatim, no transcode) and sweep a stale `cover.png`;
  `get_cover_path`/`get_cover_bytes`/`get_cover_last_modified` resolve
  `cover.jpg` only, so a legacy png-only row reads None. This frontend
  writes covers exclusively through `wdb.set_cover` (the cover-source
  ladder, issue #45; `run cover --cover FILE`; phase 2's #34 extractor
  riding `add_book`), so the fix here is the floor bump alone. The
  ladder's rung-2 renders become GUI-visible under the new naming; the
  read-side drop shifts rung 3 gracefully (a png-only sibling yields
  None from `get_cover_bytes`, the existing "has no cover file"
  decline at `coversource.py`'s sibling rung).
- **`TestCoverJpgNaming` (test_coversource.py, version-gated, skipped
  below 1.28.3) pins both sides.** PNG payload lands at `cover.jpg`
  and round-trips through `get_cover_bytes`; a stale `cover.png` is
  swept by the next write; a legacy png-only row (set_cover then
  rename, the pre-1.28.3 on-disk shape) reads None through
  `get_cover_path` AND `get_cover_bytes`; and a png-only sibling stops
  donating, declined through the verb with the no-file note. The
  sweep-loop tests above it run under both libraries and now verify
  the new contract; only the has_cover-without-a-file test's comment
  named the old file.
- **Healing legacy png-only books is a library-lane op, not repo
  code.** One `set_cover(book_id, png_bytes)` rewrites the same bytes
  at `cover.jpg`; `cquarry.integrity.find_missing_cover_files` (note
  the module: integrity, not write) lists exactly the affected ids
  (has_cover=1, no cover file resolves). `scripts/audit_cover_aspect`
  needs no change: png-only books fall into its skip bucket until
  healed.

## Programmer-facing contract notes (3.80.0 onward, the cover ladder, issue #45)

- **`run cover-source` is the coverless-import pipeline, and its
  default target IS the coverless set.** Like flush, it sits outside
  `verbs_need_targets`: with no `--search`/`--ids` it walks every book
  whose `has_cover` is falsy (NULL included); an explicit target set
  NARROWS that (intersection). `--url ID=URL` entries (repeatable)
  additionally pull their book into the target set even when covered --
  an explicit URL is a direct order that overrides the ladder for that
  book (news's explicit-over-curated rule), and the replaced ladder
  outcome rides the row's `ladder` key. Unknown ids and malformed
  entries (`--url wants ID=URL`) are usage refusals before anything
  opens writable.
- **The ladder runs in the issue's order; a rung with nothing
  contributes a note and the ladder CONTINUES.** declared-epub
  (`coverfind.declared_epub_cover`) -> page1-render (PDFs; the two
  gates) -> sibling (exactly one covered same-author sibling donates
  `get_cover_bytes`). First rung with bytes wins (`set_cover`); when
  every rung missed, or none applied, the row is `declined [ladder]`
  with the joined notes (there is no third action). A rescued row
  keeps its earlier declines as "(after: ...)" in the detail, so the
  gate skip that handed the book to its sibling stays visible.
- **The gates, precisely.** Blank gate: a stdlib PNG walk
  (`_png_samples`: zlib + full unfilter + a sampled grid, <=~64x64
  samples); modal quantized color (>>3 per channel) over 95% of the
  grid = blank (an empty or near-empty sheet or a sparse half-title,
  not cover art; the code-review pass measured a dense text page at
  ~0.87 and a 12-line typeset title page at ~0.985, so 0.95 declines
  the sparse shapes; a fully typeset title page still PASSES -- the
  gate's named residual, visible in the dry run, never silently
  written without one). The walk
  refuses 16-bit, interlaced, and non-RGB-family IHDRs (gate stands
  down, returns None, never a crash); `_png_dimensions` (IHDR-only)
  gates the geometry BEFORE the walk, so an unparseable render declines
  outright. Wrapper gate: `pdftotext -f 1 -l 1` case-folded over
  `_WRAPPER_MARKERS` (ilide, pdfcoffee, vdoc.pub, dokumen.pub, idoc.pub,
  pdfslide, 123docz, kipdf, docplayer, studylib -- grows as shapes
  surface, the `_IMPRINT_TAG` precedent); a hit declines the rung and
  the cost of a false positive is one skipped auto-cover. Landscape
  render (w > h): declined as a likely spread unless `--spread-crop`,
  which re-renders with `-x W//2 -W W-W//2` -- offsets measured from
  the render's own IHDR ("measure the render, not the points," the
  manual pipeline's recorded lesson), never from the PDF's points.
- **The render-first trade is a recorded acceptance, not an oversight.**
  A busy art-volume page 1 that survives both gates beats the sibling
  rung: the gates cannot tell a collage from cover art, and the target's
  own page 1 is the strongest per-book evidence when it passes. The row
  names its rung and source; when a unique covered sibling exists beside
  a render candidate, the detail notes it ("sibling cover also
  available: #id"); the escape hatches are `run cover --remove-cover`
  and `run cover --cover FILE`. The dry run shows every candidate before
  `--apply` writes anything.
- **The url rung is the fourth network verb and the narrowest.** It
  fetches ONLY the URLs the caller supplied: direct image bytes sniffed
  via `cquarry.helpers.sniff_image_format`, an HTML page's
  og:image/twitter:image extracted (both attribute orders) and fetched
  as a second request, relative URLs urljoined against the page, 32 MB
  body cap, browser UA (calibre's recipes carry one for the same
  reason), timeout from the shared `--timeout` (default 60s; news keeps
  1200s). Network at `--apply` only; the dry run plans the row and
  touches nothing.
- **Dry run EVALUATES, apply writes.** The offline ladder runs its
  read-only spawns during the plan (the phase-1 ebook-meta precedent),
  so the plan names the actual cover bytes' provenance, not a guess.
  `--apply` is needs_backup class (closed Calibre, `--backup-dir`
  outside the library, `WritableCalibreDB.set_cover` one book per
  transaction, a failed fetch or write is a failed row and exit 1 but
  never stops the pass; declines are never failures, exit 0).
  The poppler spawns are module seams (`_run_pdftoppm`,
  `_run_pdftotext`, both errors="replace" per the decode blanket) and
  the live class drives the real binaries over crafted PDFs
  (skipUnless: CI has no poppler). cquarry floor unchanged: every API
  the verb touches (`set_cover`, `sniff_image_format`, `get_cover_bytes`)
  predates 1.28.2.

## Programmer-facing contract notes (3.79.0 onward, the refused-predictor self-heal, issue #44)

- **stamp_pdf's recovery family has a third predicate.**
  `_PREDICTOR_FAIL_RE` (`\bFlateDecode Predictor \d+ currently not
  supported\b`, IGNORECASE, stderr or stdout via `_predictor_detail`) is
  matched GENERICALLY over the predictor number: exiftool's PDF.pm
  supports exactly predictors 1 and 12 and refuses the rest, and the
  cure (a qpdf re-encode) is identical whatever the number. The
  recovery block is the three-predicate disjunction
  (`_is_parse_crash or _is_xref_failure or _is_predictor_failure`) over
  the SAME one-shot shape: one `qpdf --replace-input`, page count
  verified preserved (a changed count restores the backup), ONE retry,
  the sort-erase detection re-read after the rebuild, a failed retry
  never rebuilt. The LZWDecode predictor twin (PDF.pm:1330, which
  refuses ANY predictor) is deliberately unmatched: no live case,
  different filter family; add it to the same block if one ever
  arrives. Mechanism worth having on the record: the fatal is
  WritePDF.pl escalating the captured UnFilter warning to `Error:` when
  the pre-write capture loses Main/Root/xref -- in the live King of
  Sartar file that was a Predictor-2 ObjStm holding the Root, which is
  why a plain image- or XMP-stream predictor (warn-only shapes) never
  fails a stamp and cannot be used as a fixture. The live originals are
  all post-qpdf (healed in place by the manual recipe), so the pinned
  live shape is the crafted specimen: catalog in a Predictor-2 ObjStm
  over an xref stream, repro rc 1 pre-fix, self-healed rc 0 post-fix.

## Programmer-facing contract notes (3.78.0 onward, the printed-ISBN scan batch, issue #43)

- **audit_isbns.py's scan doctrine, restated for the record.** A
  labelled ISBN (the `ISBN_LABELLED_RE` shape) always counts as printed;
  corroboration (a `SELF_ID_RE` marker within `SELF_ID_WINDOW`, 260
  chars) decides self-identification, and only self-identified numbers
  count against the stored one. The separator class is now
  `[-\s\u2010-\u2015]`: whitespace plus the typographic dashes
  publishers actually set between digits (the Pushkin Press pages are
  all en dashes), shared by the labelled and bare patterns alike.
  cquarry's `isbn_normalize` strips those dashes, so the checksum gate
  accepts the separated forms unchanged.
- **The new `ISBN_BARE_RE` is corroborated-only.** It matches exactly
  13 digits on a 978/979 prefix, separators optional and
  single-character so the match ends at the check digit, with
  digit-run boundaries (`(?<![0-9])` / `(?![0-9])`) so a longer numeric
  token cannot donate a checksum-valid phantom; a bare run joins both
  sets only when copyright furniture sits in its window, so unlabelled
  numbers stay noise everywhere else in a book. This is the audit-side
  twin of `extract_stamp_evidence.py`'s issue #41 shape -- there the
  finds are snippets a research pass judges, here they are corroboration-
  gated verdict evidence.
- **The window is not the verdict.** The default read stays the
  head/tail window, but a book whose window yields nothing
  self-identified (`claimed` empty; a window of uncorroborated
  citations reads the same as an empty one) is rescanned whole:
  `epub_text(..., full=True)` reads the entire spine and
  `pdf_text(..., full=True)` one unwindowed pdftotext pass, both still
  `MAX_TEXT_BYTES`-capped; djvu has no full mode by design. The full
  text is a strict superset of the window, so the rescan only ever adds
  evidence; a verdict the window already settled never rescans.
- **`TestMidBookCopyrightPage` is the fixture contract**: a 15-doc EPUB
  whose copyright doc sorts at doc-09, outside the head-8/tail-3
  window, driven unit-side and end-to-end; beside it the pdf fallback
  through a mocked pdftotext, the citation-only-window rescan pin, and
  the no-ISBN-anywhere true negative (the rescan must never become a
  confirmatory bias).

## Programmer-facing contract notes (3.77.0 onward, the cquarry 1.28.2 floor, issue #42)

- **The floor is `>=1.28.2`, and the format-row extension guard is
  upstream behavior this repo only pins.** cquarry issue #9: a
  `name` ending case-insensitively with `.<fmt.lower()>` raises
  `ValueError` before any SQL in both `add_format` and `set_format`,
  naming the stem to pass; legitimate dotted stems pass, and an
  `ORIGINAL_<FMT>` row refuses its own `.original_<ext>` spelling.
  This frontend's only paths that can feed such a name are the
  free-text ones (`--add-format`, the TUI Add Format prompt), and
  `run_write` maps the raise to `ERROR: name must be the filename
  stem, not the filename: ...`, exit 1, nothing written -- desired,
  no code change. `run_polish`/`run_merge` take data-row-derived
  paths and stay legal on healthy libraries; on a library still
  carrying a pre-1.28.2 double-extended row they now raise where
  they previously re-registered the corrupt spelling (surfacing it;
  the remedy is fixing the row stem). `TestAddFormatExtensionRefusal`
  (version-gated, skipped below 1.28.2) pins both seams: the API
  refusal + dotted-stem pass, and the verb's ERROR/exit-1/nothing-
  written surface. The local `uv.lock` relock rode this same pass
  (the lock is untracked by the 3.21.0 always-latest policy, but it
  is the state `uv sync` resolves from): it had pinned cquarry 1.23.2
  against a leftover `>=1.22.0` specifier while pyproject said
  `>=1.28.1`, so the floor line and the lock had drifted two bumps
  apart -- after any future floor bump, `uv lock` runs in the same
  pass.

## Programmer-facing contract notes (3.76.0 onward, the screening-and-evidence batch, issues #40-#41)

- **The title judge strips ONE trailing parenthetical, and a
  disagreement over it is work identity.** `_judge_form()` (imprint
  tags, edition tags, then `_strip_trailing_paren`: one
  `(...)`/`[...]` group anchored at the end of the title, content free
  of nested brackets) is the string every compared form starts from
  (`normalize_title`, `_full_title`, `_subtitle`, and so `_core_title`).
  `classify_titles` judges the content: both sides' trailing-paren
  content reads from the NOISE-STRIPPED title (so a known imprint or
  edition tag's bracket never counts as content), a one-sided or equal
  qualifier strips silently and the pair binds (the issue-#40 ACOTAR
  duplicate), while both present, differing, over an equal base is
  `distinct` -- the check sits after the annotation/signature gates,
  which still read the RAW title, so a paren-wrapped "(Book 8)" keeps
  its volume rules (disagreement -> volume_sibling, one-sided arabic ->
  the None gap-fill). A non-trailing bracket is title text; differing
  qualifiers over DIFFERING bases fall through to the containment
  check. Retired pin: "The Mabinogion (Translated by Sioned Davies)"
  vs the bare held title was None, now duplicate; the strip's one
  widening beyond the issue is pinned too ("Foo (Bar)" vs "Foo: Bar" is
  now bare-base related, was None).
- **The evidence row's snips scan the FULL front text, and
  `copyright_snips` joins the field set.** `_epub_front` returns a
  third element: the same first-4-spine-docs text uncapped (`front`
  keeps its exact capped-sample shape: per-doc 1500, total 4000), and
  `_pdf_front` returns its pages-1-4 text uncapped with the row taking
  the 3000-char sample from its head. Both snip scans run over that
  full text (`scan = full_front`; an extraction failure leaves it
  empty, so the failed row snips empty as before). `isbn_snips` gains
  the label-free shape `_ISBN_BARE_RE` (`97[89](?:[ -]?[0-9]){10}`:
  exactly 13 digits on a 978/979 prefix, single-character separators,
  ends at the check digit -- no trailing-hyphen eat) beside the labeled
  shape, deduped through `_snip_digits` (digits plus an uppercased X;
  the lexicographically first spelling of each number wins the
  listing), cap still 6. `_copyright_snips` harvests the "First
  Edition" lines (`_EDITION_SNIP_RE`, optional month-word + year tail,
  edge punctuation stripped) and the LCCN in both printed spellings
  (`_LCCN_SNIP_RE`: the `LCCN` abbreviation OR the spelled-out "Library
  of Congress Control Number" the trade pages actually print), sorted,
  cap 6. Both stay snippet classes: the research pass checksum-validates
  before anything becomes a stamp. The row-shape pin test carries the
  new field.

## Programmer-facing contract notes (3.75.0 onward, the embed-scar batch, issue #37)

- **The embed's NCX half is healed by a third post-embed pass.**
  `normalize_epub_ncx` (epubdates.py) reads the freshly normalized OPF's
  unique-identifier element (`_opf_unique_identifier_value`: the element
  the `unique-identifier` attribute names, entity-decoded, stripped) and
  rewrites every `dtb:uid` meta's content in the NCX the OPF's manifest
  declares (`_ncx_entry_name`: media-type `application/x-dtbncx+xml`,
  the spine's `toc` attribute naming THE one when several, href
  resolved against the OPF's directory, fragment-stripped and
  percent-decoded). Regex surgery like the two OPF passes, precisely
  because a scarred OPF (an unbound ns0 attribute prefix) must stay
  rewriteable. Already-synced files are byte-identical no-ops, and the
  no-sync states (no unique-identifier, the dangling OPF-030 slot, no
  NCX declared or present, no `dtb:uid` meta) are True no-ops because
  none of them can mismatch epubcheck NCX-001. Refusals (unreadable
  zip, no container, no OPF entry) share the two OPF passes' surface:
  reconcile's normalization arbitration (note on in-sync, failure on
  residual) and flush's fail-the-verb arm. Both embed consumers run it
  after the identifier pass.
- **The verify grew a structural half, and a scar never arbitrates
  away.** After the passes, reconcile parses each embedded EPUB's OPF
  and NCX strictly (`epub_parse_errors`; expat's "unbound prefix" is
  exactly the embed-scar fatal class) and rows every refusal as a SCARS
  entry. Block order is RESIDUAL, SCARS, FAILURES, NOTES, DONE. A scar
  is structural, not drift, so the read-back's in-sync arbitration does
  not apply: scars fail the run unconditionally and join the summary as
  "N file(s) structurally scarred (unparseable OPF/NCX, follow-up
  above)". Beneath the block prints the exact scoped remediation, dry
  run as printed: `bindery library <root> --id <scarred ids>
  --fix-unbound-prefix`. A strict parser stops at a document's first
  well-formedness error, so a multiply-scarred document reports one row;
  the bindery probe enumerates the rest. A file that is not a readable
  zip scans EMPTY (the read-back's `<unreadable after embed>` residual
  owns that class; never double-reported). The `dc:date`
  element-prefix class has no bindery repair yet and the printed note
  says so (bindery-cli#22).
- **`run flush` runs the NCX pass too** (same seam, same order; refusal
  fails the verb like the other two) and its report carries the count
  (`epub_ncx_normalized` in JSON, an "NCX dtb:uid normalized in N EPUB
  file(s)." text clause). The scar scan stays reconcile-only: flush
  heals, reconcile verifies.
- **The reconcile floor is (3, 75, 0)** (the two new imported names,
  `normalize_epub_ncx` and `epub_parse_errors`; the 3.63.5
  identifier-synthesis floor is superseded). The import fallback EVICTS
  any cached `cquarry_cli*` from `sys.modules` before its retry: a
  stale installed copy satisfies the first import yet lacks the new
  names, and the failed from-import leaves it cached where a bare
  retry would find it again (a raw traceback instead of the polite
  floor refusal). A second failure (a lone deployed script over a
  stale package, no checkout beside it) leaves the names unbound;
  `imported_version()` then reads None and the floor refusal fires
  fail-closed. `run flush` needs no floor: integrate.py ships inside
  the package it imports.


## Programmer-facing contract notes (3.74.0 onward, the LoC-fallback batch, issue #36)

- **The work-level fallback queries a title fragment and filters records
  by author surname client-side.** `title_fragment()` (cut at the first
  colon, 45-char cap on a word boundary; an empty result falls back to
  the full title) feeds a single-clause `work_query()`, sent with
  `max_records=20`; `parse_mods_for_author()` donates classifications
  only from records whose `mods:name` headings match the book's author
  via `author_matches()` (heading == folded name, == a comma-form
  stored name's pre-comma heading, or a whole-token tail of the folded
  name, so "Le Guin, Ursula K." answers for "Ursula K. Le Guin").
  `author_surname()` is the cache-key half (pre-comma heading of a
  comma form, else last token; "" for empty/`Unknown`), and a usable
  surname GATES the query: unusable-author books skip the fallback
  entirely (the filter could never certify a record). Same-surname
  different-forename collisions pass by design; the work-level caveat
  is the boundary. Cache consequence: `work:` keys are now
  fragment|surname, so pre-3.74 work keys are inert dead weight, and
  two books sharing a fragment never share a verdict (the surname half
  separates them).
- **Only a well-formed `searchRetrieveResponse` can cache.** The shared
  `_parse_srw()` gate raises `SRUResponseError` (a `SRUDiagnostic`
  subclass) for an unparseable body or a wrong root element, and
  `fetch_codes()` retries that class like a network error to None: a
  throttle or proxy page can never fall through the parser as `{}` and
  cache as a permanent miss (the issue's 5,835-poisoned-entries
  mechanism). Genuine zero-hits are well-formed SRU with no records
  and stay cacheable misses. `SRUResponseError` is never
  strict-fatal (the query form cannot produce a non-SRU body; the
  oversize refusal moved to it), so the first-query abort fires only
  on real diagnostics.
- **`--refresh` reads past the response cache.** `read_cache` is `{}`
  under `--refresh` (both ISBN and work lookups) while cache WRITES
  still land on the loaded dict, so a refresh overwrites the poisoned
  entries and the accumulated cache file survives the run (it is NOT
  rewritten to just that run's entries). The DB-side `_needs_query`
  gate stays separate: `--refresh` still widens the target set.
- **The misses worklist appends timestamped sections and keeps the
  newest 8.** `write_misses_worklist(results, path, mode)` appends a
  `# --- run <UTC stamp> (<mode>): N miss(es) of M queried` section
  (`# ids:` comment lines, 16 ids per line, then the
  `id<TAB>isbn<TAB>ddc<TAB>title` rows); pre-marker content from the
  single-run era counts as one legacy section until pruned;
  `MISSES_RUN_SECTIONS_KEPT` bounds the file. Zero misses still
  touches nothing (the return-0/no-file contract). main() passes the
  mode and prints "appended". The append heals a missing trailing
  newline on prior content (a hand-edited file; an unhealed marker
  glues onto the last line and fuses every later read into ONE legacy
  section) and the legacy read carries errors="replace" (a stray byte
  must never kill a finished --apply pass at its tail).

## Programmer-facing contract notes (3.73.0 onward, the cquarry 1.28.1 floor, issue #35)

- **The floor is `>=1.28.1`, and the text-family custom-column writes
  preserve the three non-breaking spaces.** Calibre 9.17's
  `normalize_whitespace` is what 1.28.1's adapters normalize through:
  interior breaking-whitespace runs still collapse to one space and ends
  still strip (a trailing NBSP strips away with them), but U+00A0,
  U+2007, and U+202F survive interior runs in single-valued text,
  series, enumeration, multi-valued items, and appends. This frontend
  passes values verbatim (`--set-column` -> `set_custom_column`, the
  set-mode appends -> `add_custom_column_values`), so the fix is the
  floor bump alone (the issue-#12/#14 precedent): no frontend code
  changed. `TestSetColumnNbspParity` (test_write_flow.py, skipped below
  1.28.1) pins the round-trip through the CLI: an NBSP-bearing value
  stores with the three spaces intact, runs collapsed, ends stripped.
  Enumeration values are adapted before validation, so an NBSP spelling
  still matches no listed value and raises. Previously corrupted rows
  stay as stored; the fix changes new writes only. Also in 1.28.1,
  `add_data_file` writes through a temp file + atomic replace; this CLI
  has no consumer of that verb and it does not drive the floor.

## Programmer-facing contract notes (3.72.0 onward, the cover-import batch, issue #34)

- **`run phase2` extracts the source EPUB's declared cover and passes
  it to `add_book` in the same batch.** The extractor is
  `declared_epub_cover(path)` in `src/cquarry_cli/coverfind.py` (the
  epubdates.py sibling), tried in the issue's preference order: the
  EPUB2 declaration (`<meta name="cover" content="id">` resolved
  through the OPF manifest item that id names), then the EPUB3
  declaration (the manifest item whose space-separated `properties`
  carry `cover-image`), then the largest archive entry whose basename
  contains "cover" (case-insensitive) and whose extension is
  .jpg/.jpeg/.png. Preference is TIER-ordered, never size-ordered
  across tiers: a resolving declaration beats any named-cover image at
  any size; only the fallback tier compares sizes, and its name gate is
  what keeps a distributor logo (never cover-named) from being
  catalogued as the art (the issue's observed wrong-art trap). The
  fallback scans archive NAMES, not the OPF manifest, so it also finds
  covers the OPF never listed. The wiring gates on the entry's format:
  EPUB only, and a mocked seam test pins that non-EPUB imports never
  open the extractor.
- **The extraction is fail-open by contract, never a refusal.** Every
  candidate must resolve to real archive bytes AND sniff as JPEG/PNG
  (`cquarry.helpers.sniff_image_format`, the same gate `add_book`
  applies sniff-or-raise); a declared SVG, a declared path absent from
  the archive, a corrupt zip, a missing rootfile, or a malformed OPF
  falls through to the next tier or returns None, and a file with no
  usable cover anywhere imports uncovered EXACTLY as before
  (has_cover falsy in the DB; the library linter's EVERY_BOOK_COVER
  check is the surfacing mechanism, per the issue). Hrefs resolve
  against the OPF's directory inside the zip, percent-decoded,
  fragment-stripped. The manifest shape is unchanged: a cover that
  lands appends `declared EPUB cover applied` to the entry's existing
  `import.fixes` list; an absent cover records nothing (byte-identical
  to 3.71.0's manifest). Fixture note pinned by tests: `add_book`
  inserts without the has_cover column and the test schema carries no
  DEFAULT 0, so the uncovered assertion is falsy (NULL), not literal 0.

## Programmer-facing contract notes (3.71.0 onward, the notation-and-initials batch, issue #33)

- **ISBNs compare through their 13-form, and the conversion is
  shape-gated.** `_isbn13_form(value)` (screen_duplicate.py) returns
  the canonical comparison value: a shaped 13-form passes through, a
  shaped 10-form converts through the 978 Bookland prefix with a
  recomputed check digit, and ANY unshaped reduction is None (the
  `_ISBN_SHAPE_RE` gate runs BEFORE the arithmetic; a reduction like
  `X123456789` used to crash `int()`). No checksum requirement,
  matching the issue-#28 gate: a same-typo 10-form pair still converts
  to the same (wrong) 13-form and binds, exactly as it bound before;
  a 979-prefixed 13-form has no cross form. `_isbn_cross_form()` is
  the opposite-notation search spelling (10 -> 978-13, 978-13 -> 10
  with the X check digit possible). `_isbn_valid` now carries the same
  shape gate (a non-shaped reduction is simply not valid, never a
  crash).
- **The within-batch bind compares canonical forms; the evidence rule
  survives.** `isbn_bound` replaces the old `same_isbn`/`junk_isbn`
  pair: both isbns present, both shaped, canonical 13-forms equal.
  Raw-equal pairs quote `isbn <value>`; digit-differing cross-notation
  pairs quote `isbn <13-form raw>, 13-form of <10-form raw>`
  (`_isbn_pair_basis`, order-free, 13-form side always first);
  digit-IDENTICAL punctuation variants (`978-0-14-044568-8` vs
  `9780140445688`, which 3.70.0 read as a conflict) bind with the
  plain single-value basis. `isbn_conflict` still requires raw
  difference plus both checksums passing, so genuinely different
  editions stay suppressed; identical junk pairs (both canonical None)
  keep the plain `title+author` basis.
- **The library keypair search runs the cross notation second.** After
  the direct `isbn:VALUE` search, `_library_hits` searches
  `isbn:<cross form>` when one exists; the hit's basis comes from
  `_isbn_pair_basis` (the direct hit keeps `isbn <value>`), and `seen`
  dedup stays first-route-wins, so a book held in both notations
  reports the direct basis.
- **The first-author leg compares middle-initial-stripped token sets.**
  `_same_author_tokens(a, b)`: identical folded names match outright
  (the non-Latin names whose token form is empty still bind their own
  spelling, the 3.70.0 semantics), otherwise the `_author_tokens()`
  frozensets (folded, split on non-ASCII-alphanumerics, single-letter
  tokens DROPPED) must be equal and non-empty. "Christopher W.
  Alexander" == "Christopher Alexander"; "Ursula K. Le Guin" ==
  "Ursula Le Guin"; "Karl Marx" != "Groucho Marx"; initials-only names
  match only themselves. `_screen`'s within-batch `same_author` uses
  it on FIRST authors; the filename-seed branch is unchanged.
- **The library door's candidate supply is surname-wide, then gated.**
  `_author_surname()` returns the first author's last folded token when
  it is a real word (more than one letter; never a one-letter
  substring scan over the library), `_library_hits` searches
  `author:<surname>` with it, and every candidate passes
  `_same_author_tokens(first, any of the book's authors)` BEFORE
  classify_titles judges (the any-author check keeps the engine's
  author-search semantics, where a book matches on any author value).
  No usable surname (initials-only, non-Latin) falls back to the exact
  `author:=first` search, the 3.70.0 supply. Duplicate verdicts bind
  with basis `title+author`; related verdicts still surface as
  related candidates, now also gate-checked.

## Programmer-facing contract notes (3.70.0 onward, the staging-dir batch, issue #32)

- **`_inventory` skips the staging directory name `completed/` under the
  vetted root, and the root itself is exempt.** Staged files are the
  signed completed/ mint's job (step 5c mints over
  `~/Downloads/completed`), never the vetting pass's: the skip uses the
  same slash-anchored substring semantics as the `_quarantine`/
  `_stamp_backups` skips (`"/completed" in rel`, so a nested
  `completed/` is staging-shaped too) but only below the root, judged
  on abspath-normalized paths, so `cquarry run phase1
  ~/Downloads/completed` and its trailing-slash form still inventory
  the staging tree itself. The skip is silent (the `_quarantine`
  precedent). The inventory's consumers shrink with it (`_pdf_battery`,
  the duplicate screen); audit_drm's directory scan still walks the
  whole tree, and its extra verdict rows are inert because verdicts are
  consumed only per inventoried entry. A vetting manifest minted after
  staging now covers the top-level arrivals alone; the union of staged
  + new remains the completed/ mint's shape, minted over the staging
  root after the winners are staged.

## Programmer-facing contract notes (3.69.0 onward, the identifier-residual batch, issue #31)

- **Identifier values compare whitespace-collapsed on BOTH sides of the
  reconcile diff, and `db_record` is where the DB side collapses.** The
  stored `lcc` `PR6045.Y64 C48  1992` (double space) rides the embed and
  ebook-meta verbatim (calibre's OPF reader strips only element edges),
  but `parse_identifiers` collapses runs over the whole Identifiers line;
  the raw `.strip().lower()` DB compare could never match it, so the book
  reported `identifiers` drift on every pass and no writer could close it.
  `db_record` now returns `norm_text(val).lower()` per value, the same
  reduction `parse_identifiers` applies file-side and the one
  `canonical_dc_identifiers` builds its targets with (`_norm_ident`), so
  one pair has one comparison form. Consumers of `rec["identifiers"]`:
  `diff_fields` (both directions) and the normalize call, both of which
  want exactly this form; inserts into files were already collapsed by
  the writer and stay collapsed.
- **The package-slot rewrite precedes the writer-scheme keep.**
  `canonical_dc_identifiers` judges the package unique-identifier slot
  before `_WRITER_SCHEMES`: any slot content that is not already
  `<scheme="calibre"><books.uuid>` rewrites in place, so a slot typed
  `uuid` (or `calibre`) carrying a FOREIGN books-uuid converges like
  every other stale shape (the issue's live element; the keep used to
  shield it forever). The keep still covers every NON-package
  calibre/uuid element, and the empty-uuid edge is unchanged: with no
  books.uuid a writer-scheme slot keeps standing (the read seam never
  surfaces it) while any other stale slot still reaches
  `_rewrite_package_identifier` and refuses the pass. A pass over a file
  whose slot is already canonical is byte-identical without a rebuild
  (the keep fires before `changed` is set), so convergence is one
  one-time scheme flip at most.

## Programmer-facing contract notes (3.68.0 onward, the duplicate-triage batch, issues #28-#30)

- **Identifier bindings are shape-gated, and the gates live in
  screen_duplicate.py.** `_isbn_shaped` (10 or 13 ISBN characters once
  everything outside [0-9Xx] strips -- `_isbn_digits`, the house
  normalization, so dashed/spaced/dotted producer spellings compare
  equal; checksum NOT required: a same-typo pair out of one rip's
  source is still binding evidence), `_isbn_valid` (both lengths,
  checksum strict, the validate_metadata rule), and `_bindable_asin`
  (B + 9 alphanumerics case-insensitive, OR ISBN-shaped: the pre-2001
  ASINs are ISBN-10s and rips file ISBN-10 values under asin) gate
  EVERY identifier binding at BOTH sites: `_screen`'s within-batch
  isbn/asin intersection and `_library_hits`' two keypair searches (a
  junk URL in the isbn or asin slot searches nothing, so a held
  tutorial-conversion twin cannot be matched by its own junk). The
  issue-#28 mechanism, verified live on calibre 9.15: an amateur
  conversion's `<dc:identifier opf:scheme="ISBN">http://...`
  (the tutorial template's URL as the package unique-identifier)
  reports through ebook-meta as `Identifiers : isbn:http://...` and
  `_embedded_fields` collects it verbatim into the `isbn` slot; a
  scheme-less URL identifier reports nothing (calibre drops
  scheme-less values), so the junk only ever arrives TYPED.
  `_embedded_fields`' record shape is unchanged (raw values, display
  and evidence); only the binding is gated.
- **Two VALID but different ISBNs suppress the within-batch title
  refusal.** `_screen`'s title+author duplicate path refuses only when
  NOT `isbn_conflict` (both isbns present, different, BOTH
  `_isbn_valid`; the 2026-10-15 seven-volume stamp collapse). A
  valid-vs-junk difference is not evidence and still binds. THE
  ACCEPTED TRADE: a same-work, same-title pair that is genuinely two
  EDITIONS (paperback vs hardcover re-rip) also stops refusing -- it
  was a refusal in 3.67.0 and is now a silent pass; the backstops are
  the library screen (a held copy still hits) and phase 3's
  byte-identity floor (identical bytes refuse at add_book). The
  library-side title+author path is unchanged (the library hit
  descriptor carries no ISBN to compare), and the `related`/
  `volume_sibling` advisory classes are untouched: only the duplicate
  refusal reads ISBN evidence.
- **Every binding carries its evidence, and the refusals dict has a
  third key.** `_library_hits` descriptors gain `basis` (the first
  route that found the book: `isbn <value>`, `asin <value>`, or
  `title+author`; `_describe` passes it through). Within-batch records
  gain `batch_duplicate_basis` (sibling path -> basis string; the
  exact strings are `isbn <value>`, `asin <value>`, `title+author` (plain,
  the shared-identifier-equality state the shape gate refused to bind
  on -- identical junk values are NOT "differs"),
  `title+author, isbn absent on one side`, `title+author, isbn
  differs: <a> vs <b>` -- comma form, no nested parens). run.py's
  `_screen_duplicates` hands the map out as `refusal["basis"]` beside
  the issue-#18 `library`/`batch` split, and `_duplicate_detail`
  suffixes `(matched on <basis>)` onto library hits and `(<basis>)`
  onto batch siblings; a refusal without the basis (a mocked seam)
  renders byte-identical to 3.67.0, and the class-breakdown-unavailable
  neutral is unchanged. The screen's text report shows the evidence
  too (`on <basis>` after the library id, `(<basis>)` after the batch
  sibling).
- **`scripts/drive_stamps.py` is the wave stamp driver; its coverage
  assert is the incident protection.** Map shape: filename basename ->
  {title, authors (list), publisher, isbn, cut, notes}; None/""/"NONE"
  OMITS the flag (never the literal string); cut/notes ride for the
  record and never stamp (stamp --author REPLACES the list, so the
  cut is already applied in authors). The coverage assert runs after
  plan-time row validation and before any spawn: (map keys minus
  `--discard`) == the target dir's TOP-LEVEL ebook files
  (.epub/.pdf/.mobi/.azw3/.djvu), both diff directions named, exit 2;
  a discarded name still on disk is an extra. Rows with no stampable
  field (or a non-list authors) refuse at exit 2 before coverage;
  unknown fields warn and ride. Dispatch is stamp_epub.py (`.epub`)
  and stamp_pdf.py (`.pdf`) ONLY, sorted order, 300s per file,
  continuing past failures with the remainder named (exit 1);
  everything else in the map is a named skip (the phase-1 skill
  routes MOBI/DJVU by hand) and `--format epub|pdf` skips the other
  format named, coverage still whole. Defaults: dry-run (the tools
  run without `--apply`), results beside the stamps file
  (`stamp_results.json`; the association the oct-15 hand-rolled copy
  got wrong), `--results`/backup-dir refused inside the target, the
  results path refused equal to the stamps map. The spawn seam is
  `_spawn(cmd)` (text-mode, errors="replace", the AST tripwire's
  blanket); tests mock it and drive `main()` over a fake wave dir
  (`TestDriveStamps`).

## Programmer-facing contract notes (3.67.0 onward, the triage batch, issues #25-#27)

- **audit_isbns.py's machine formats own stdout exclusively.** Under
  `--format json` and `--format tsv` the script's stdout carries ONLY
  the payload: the vir_tui banner and the four setup-error prints ride
  stderr (`contextlib.redirect_stdout` over `print_header`, whose
  tqdm.write resolves sys.stdout at call time; a `prose` stream for the
  error prints), so `json.load` on captured stdout and a `tsv` redirect
  work without offset hacks. Text mode is byte-identical to before
  (banner and prose on stdout). `--json FILE` writes the same payload
  `--format json` prints (trailing newline included) beside ANY
  format's human output, the check_pdf.py `--json FILE` shape, with no
  path guard (matching that sibling deliberately); the exit contract is
  untouched and `--json` never changes what stdout carries. Pinned by
  `TestMachineOutput` driving `main()` over a fixture library whose
  files print their own stored ISBNs.
- **The fetched-record apply seams are field-limited by contract, and
  a test now refuses to let that rot.** `_apply_opf` writes
  title/authors/publisher/pubdate (date-only)/comments/identifiers and
  structurally ignores everything else a fetched OPF carries;
  `_apply_backfill` writes only its plan's requested fields; phase 2's
  import batch clears tags and rating BEFORE any fetch exists to
  re-add them. `TestApplyOpfWritesNoReaderCuratedFields` pins the
  seam: `dc:subject` elements and rating meta in a contaminated OPF
  never land on the book, pre-existing curated rows survive untouched,
  and nothing is added from zero. Issue #26's injections came from the
  manual import passes' own metadata download (calibre's source plugins
  write tags and average rating by default), never from this repo.
- **The phase-2 cc6 stamp is proven live; the wholesale-'Anna's
  Archive' waves never ran the verb.** All 17 manifests of the
  2026-10-10..14 waves carry zero `imported_id`s (the field phase 2
  itself writes and saves), so the six-wave symptom was the manual
  import path's own stamping, not this verb. The live drill (scratch
  sandbox library, real ebook-meta/calibredb/bindery, cquarry 1.28.0):
  phase-1 mint -> `run sign` -> `run phase2 --backup-dir` over three
  fixture EPUBs (an `-- Anna's Archive` trailer, a `(z-library.sk)`
  marker, a bare name) landed per-book provenance exactly
  (Anna's Archive, Z-Lib, Z-Lib) with `#audience` stamped. When a
  future wave reports wrong cc6 on imported books, check the manifest's
  `import.imported_id` fields FIRST: absent means the verb was not in
  the loop.

## Programmer-facing contract notes (3.66.0 onward, the wave-lessons batch, issues #21-#24)

- **`scripts/extract_stamp_evidence.py` is the research pass's evidence
  feeder, and its OPF parsing is attribute-order-independent by
  construction.** One JSON row per file, bare list (the wave consumers'
  shape): `file`/`path`/`fmt`, `seed` (the ebook-meta display dump
  restricted to title/author(s)/publisher/published/languages/isbn/
  identifiers -- raw display fields, NOT phase 1's filtered stamps: the
  research pass wants the ISBN/identifiers lines the stamp seeding
  refuses; a calibre-refused read is seed=None + error, the run.py
  traceback guard), `opf_ids` (first 8 dc:identifier values),
  `front` (first 4 spine docs joined " | ", or pdftotext pages 1-4;
  other formats carry no front and are NOT census-judged), `isbn_snips`
  (front-scanned shapes, <= 6; the label gap crosses the
  "ISBN-13:"/"ISBN 13:" spellings), `provenance` (run.py's
  `_provenance_from_filename`, imported at module load behind a
  3.66.0 floor check -- a stale user-site module still seeds None,
  so below the floor the vendored fallback runs; the fallback's
  default MUST track the bare-name ruling), `error` (also set when
  ebook-meta exits nonzero, the run.py guard).
  The manifest/spine parse through ElementTree local names (`id` and
  `href` are separate attributes of each `<item>`) -- the oct-14
  hand-rolled copy's id-first regex emptied front for 87 of 111 EPUBs
  and is the bug this script retires. The thin-front census (extracted
  rows with front under `--thin-chars`, default 200) is the
  extraction's quality gate: listed by name, exit 1. Directory inputs
  list TOP-LEVEL files only (a recursive walk would sweep a prior
  phase's `_quarantine/` in); `--out` is required and refused inside
  any scanned directory or on any scanned file (reads only). Exit
  codes: 0 clean extraction, 1 thin rows, 2 usage.
- **stamp_pdf's one-shot qpdf recovery now covers two write-failure
  classes.** The recovery block fires on `_is_parse_crash(proc) or
  _is_xref_failure(proc)`: a Perl-space parse error (3.54.0, 2026-09-26)
  or an output line matching `_XREF_FAIL_RE` ("Invalid xref", "xref
  [table] not found", case-insensitive, stderr and stdout; issue #21,
  the Language Implementation Patterns live shape). Shared shape:
  exactly one `qpdf --replace-input` rebuild, page count verified
  preserved (a changed count restores the backup and keeps the
  failure), one retry, and the sort-erase detection re-reads after the
  rebuild. Any other rc != 0 shape is an immediate STAMP_FAILED, and a
  failed retry is never rebuilt again. This supersedes the 3.54.0
  clause "any other nonzero exit (no Perl-space signature) never
  recovers". check_pdf's exit-code-only reading is unchanged (the
  issue named the battery gap cosmetic once the stamp-side heal
  landed).
- **A stamp_pdf verify mismatch is arbitrated by exiftool before it is
  a failure.** `_verify`'s failed fields go through
  `_arbitrate_with_exiftool`: one `exiftool -j -a -G1` read of
  `_ARBITER_TAGS` (author, creator, keywords, publisher, title --
  flattened by bare tag name, so any group's copy passes; list values
  count element-wise and as their " & " join) against the stamped
  values. Fields exiftool holds were a blind ebook-meta read (the
  2026-10-10..14 class) and the stamp verifies with a DIM note naming
  the blind fields; fields exiftool also fails to hold print
  "read-back and exiftool both disagree on: ..." and fail. An empty
  arbitration readback (exiftool died, unparseable JSON) confirms every
  disputed field -- fail-closed, a blind arbiter never certifies a
  stamp. The refused-set return contract of the mocked seam is
  unchanged; the arbitration rides the same `_run_exiftool` seam and
  its probes carry no `=`, so write-call counters in tests never see
  them. EPUB verification (stamp_epub) arbitrates nothing, by the
  issue's own evidence.
- **`_provenance_from_filename` has no None case.** The standing
  2026-10-12 ruling: marker files seed their site, bare names seed
  `Z-Lib` (`_PROVENANCE_BARE_DEFAULT`; issue #23). Supersedes the
  3.35.0 "absence of evidence is not a source" rule. Manifests minted
  before 3.66.0 may still carry None (signed history, untouched);
  extract_stamp_evidence's vendored fallback carries the same default
  and must keep step.

## Programmer-facing contract notes (3.65.0 onward, the version-skew batch, issue #20)

- **Every `scripts/` entry point announces its toolchain, and
  reconcile_file_metadata.py floor-checks the cquarry_cli module it
  actually imported.** The shared helper is `scripts/version_guard.py`
  (stdlib-only, no main; db_util.py's sibling, not an entry point).
  `announce()` prints ONE stderr line, `toolchain: cquarry X, vir_tui Y,
  cquarry_cli Z`, called right after `parse_args()` in every script's
  main() (check_pdf and comments_census included: the line is
  a uniform surface an agent can rely on). The version source prefers
  `sys.modules[...].__version__` (what the process actually imported; a
  checkout fallback's src/ copy reports itself) and falls back to
  importlib.metadata over `WORKSPACE_PACKAGES` (module -> dist names:
  cquarry->cquarry, vir_tui->vir-tui, cquarry_cli->calibrequarry);
  `absent` for a package neither imported nor installed; it never
  imports anything and never writes stdout, so machine-report contracts
  (check_pdf's JSON) stay clean. Every script imports the helper
  through a try/except ImportError whose fallback is a no-op
  `announce` (a lone deployed copy with no siblings -- the documented
  deploy-a-copy pattern -- runs exactly as 3.64.0 did, announcing
  nothing); reconcile's fallback additionally stubs
  `imported_version` (None) and `floor_refusal`, and that stub prints
  "NOTE: version_guard.py is not beside this script; the cquarry_cli
  floor check was skipped." once at the gate, so the strong half of
  the fix degrades visibly, never silently.
- **The floor is `(3, 63, 5)` and the honest version is the imported
  module's own `__version__`.** reconcile captures
  `_CQUARRY_CLI_VERSION = imported_version("cquarry_cli")` at its
  epubdates import seam (the try/except decided WHICH copy runs; the
  dist metadata can lag a checkout, so it is never the answer), and
  main() refuses through `floor_refusal()` before the tool probes and
  the library resolution: exit 2, naming the version found, the floor,
  the why (the identifier pass's default-namespace synthesis moved in
  3.63.5; an older module refuses files the current code handles
  silently -- the issue-#20 skew symptom), and the fix command
  (`pip install --user --upgrade calibrequarry`). An unparseable or
  missing version refuses too (fail-closed, the pgrep-guard shape).
  `version_tuple` compare is plain tuple ordering. New script-side
  dependence on moved module internals means bumping that floor in the
  same commit; the other fifteen scripts announce but floor nothing
  (none of them imports cquarry_cli).
- **reconcile's apply tail arbitrates a normalization refusal by the
  read-back re-diff.** Both normalization loops now append
  `(rec, fpath, line)` to a held `normalization_failed` list (no inline
  stderr print, no immediate `ok = False`); after `verify_embedded`
  returns, refusals on files in the residual set (keyed `(book id,
  "EPUB")`; unreadable read-backs are residuals) print to stderr and
  join `failures` with `ok = False` as before, and refusals on in-sync
  files become `normalization_notes` lines with the literal suffix
  " (already in sync)" -- printed as a `NOTES (N)` block after
  FAILURES and before the summary, never counted as failures, never
  blocking exit 0; the DONE line appends the demoted count when notes
  exist. Block order is fixed: RESIDUAL, FAILURES, NOTES, then
  DONE/COMPLETED WITH ERRORS (the summary's "(listed above)" and
  "(noted above)" both point backwards). The issue-#6 durable-record
  contract is unchanged for real failures; what changed, pinned by the
  rewritten tests: a refused normalization over an in-sync read-back
  used to fail the run, and is now a note at exit 0.

## Programmer-facing contract notes (3.64.0 onward, the evening-wave batch, issues #17/#18/#19)

- **The title judge strips ordinal edition tags, and the refusal detail
  tells the two refusal classes apart.** `_EDITION_TAG`
  (screen_duplicate.py) removes `, Nth Edition` / `: Nth Edition` /
  `Nth ed.` forms (ordinal digit + `edition`/`ed`, anchored to where an
  annotation can end: segment end, colon, comma, semicolon, closing
  bracket) at every comparison site via `_strip_noise` (imprint strip,
  then edition strip, so a tag the imprint removal exposes still
  fires); prose ("the 2nd edition of...") and non-edition shapes
  (`Version 2.0`) never strip. `_annotations` and `_volume_signature`
  still read the RAW title, so the series rules are untouched, and both
  curated sets (`_IMPRINT_TAG`, `_EDITION_TAG`) grow as rips surface new
  shapes. `_screen_duplicates` grew an optional `refusals` dict beside
  `notes` (path -> `{"library": [hit descriptors], "batch": [paths]}`);
  `_duplicate_detail` renders it as "matches an existing library book:
  #id title", "matches another file in this batch: file", or both. A
  refusal missing the breakdown (a mocked seam) reads the neutral
  "class breakdown unavailable": the old hard-coded "matches an
  existing library book" was the lie triage chased (issue #18). The
  refused-set return contract is unchanged.
- **The mint records a preempted lossy consent instead of letting the
  decision vanish.** `_note_preempted_lossy` (run.py, after the bindery
  mirrors in `run_phase1`) scans the earlier SAME-DAY manifests in the
  library's manifests dir (the `{today}-batch*.json` names only): a file
  recorded there with `lossy.flagged` and unapplied lossy repairs that
  THIS mint reads not-lossy-flagged gets a `repairs` note naming the
  earlier manifest, the pending strip summaries, and the cause (a
  repair sweep's `--all` applies the lossy strips with the structural
  set, so the consent gate was preempted; issue #19). Gates: a fresh
  battery must have run (`bindery_shape` non-empty; without one there
  is no evidence), the fresh read must actually be clean (a
  still-flagged file keeps its standing decision), and no same-day
  manifest may already record the path's lossy repairs as APPLIED
  (there the consent path ran and its own record is the history; the
  preemption claim would be a false WHY). Informational by
  design (the strips already happened), so it is a note in `repairs`,
  never a blocking decision; the phase-1 summary prints the preempted
  count. Same-day means the `{today}-batch*` names against
  `_now_stamp()` at scan time: a mint straddling midnight can miss a
  note for a manifest recorded minutes earlier (an absent note, never a
  wrong one).

## Programmer-facing contract notes (3.63.7 onward, the duplicate-screen keypair and imprint batch)

- **The duplicate screen matches ASINs and strips imprint tags.**
  `_embedded_fields` records carry `asins` (values of `asin`/
  `mobi-asin`-typed identifiers; both spellings, other types out), and
  `_library_hits` searches each via the exact-value keypair
  `identifiers:=VALUE` (cquarry's search grammar; matches ANY identifier
  type case-insensitively, so file-side `asin` meets library-side
  `mobi-asin`). Within-batch, a case-folded ASIN intersection binds
  `batch_duplicates` like a shared ISBN. `normalize_title` strips a
  curated paren-scoped imprint-tag set before judging (the list lives in
  `_IMPRINT_TAG` and grows as rips surface new tags); `_annotations` and
  `_volume_signature` still read the UNstripped title, so volume logic
  is untouched. The translator-form-author-vs-Anonymous gate is
  deliberately unsolved: the keypair path (ISBN, ASIN) is what surfaces
  those, and the phase-1 skill's hand-check covers the residue. Issue
  #13's live Mabinogion shape is pinned end to end through the real
  search engine.

## Programmer-facing contract notes (3.63.6 onward, the unreadable classification)

- **Unreadable phase-1 quarantines are `UNREADABLE`, not `DRM: ERROR`,
  and `_drm_verdicts` carries the audit's parse failure.** ERROR rows
  come back as `ERROR: {detail}` (`ERROR: bad zip: File is not a zip
  file`); every other status stays the bare class. The quarantine gate
  parses the class as the first token before the colon, so bare
  `ERROR`/`DRM` values (the mocked-seam shape) gate unchanged. The
  reason for an ERROR row is `UNREADABLE` + whatever followed the class
  (the audit's detail rides verbatim into the quarantines list, the
  `manual_repair` decision detail, and `entry["checks"]["drm"]`); DRM
  rows keep `DRM: DRM`. Quarantine behavior is unchanged: same
  is_problem set, same dry-vs-move rails. Issue #15's live class (a
  0-byte download read as "DRM: ERROR") is what this retires.

## Programmer-facing contract notes (3.63.5 onward, the default-namespace EPUB3 fix)

- **normalize_epub_identifiers no longer refuses the default-namespace
  EPUB3 OPF form, and its binding rules split in two.** The OPF
  namespace prefix is SYNTHESIZED when the surgery must name it (a
  scheme-less package slot to rewrite, or any insertion) and none is
  bound anywhere in the document: `_declare_namespaces` writes
  `xmlns:opf="http://www.idpf.org/2007/opf"` on the `<metadata>`
  opening tag (inside the block the surgery already owns, in scope for
  everything it emits, and found by `_opf_prefix_of` on the next pass,
  so converged files stay byte-identical). The dc binding check is
  document-scope: the literal binding may sit in the block OR anywhere
  before it (an ancestor; in an OPF, the `<package>` tag); a dc
  binding nowhere in scope still refuses (dc-namespaced content
  without the binding is malformed XML no embed could have produced).
  Removal-only passes synthesize nothing (`needs_opf_prefix` gates on
  the surgery actually naming an OPF-namespaced attribute), so the
  byte-exact no-churn contract holds there. The same scope hoist is in
  `canonical_dc_dates`'s insertion precondition. The 3.63.3 note's
  "insertions need both bindings" refusal is superseded for the OPF
  prefix and widened for dc.

## Programmer-facing contract notes (3.63.4 onward, the cquarry 1.28.0 floor)

- **The floor is 1.28.0, and case-variant entity writes consolidate.**
  A name matching an existing entity row only by CASE is a real write
  now (upstream `change_case`, the `allow_case_change=True` default):
  the shared row re-cases, every linked book is touched + queued for
  OPF resync, and the setter returns changed=True. Consequences: batch
  summaries count a re-case as "applied" where 1.27 read "already-so",
  and a re-case dirties MORE books than the calling one (the spelling
  propagating). Covered: `set_publisher`, `set_series`, `set_authors`,
  `add_tag`, and the text-family custom-column writes; authors keep
  hand-tuned `authors.sort` and apply upstream's strcmp rule to each
  linked book's `author_sort`. `add_tag` stops INSERTing duplicate
  case-variant rows; `remove_tag` gained a NOCASE fallback.
  `--rename-entity` remains the tool ONLY for PRE-EXISTING
  case-duplicate rows: cquarry no longer creates them and deliberately
  does not heal them. `TestSetPublisherCaseChangeParity`
  (version-gated) pins the seam at the verb.

## Programmer-facing contract notes (3.63.3 onward, the identifier-set convergence)

- **The embed writer does NOT regenerate the OPF's identifier set, and
  the post-embed pass is what converges deletions.** The 3.63.0 note
  below says "embed_metadata regenerates the OPF wholesale"; that was
  wrong and is superseded (issue #11's reopen, verified live on
  calibre 9.15/9.16 against `opf2.py`'s `set_identifiers`): the writer
  preserves the package's unique-identifier `dc:identifier` element
  verbatim (reusing its text only when the element's own scheme names
  a DB type) and never removes scheme-less elements, so a deleted type
  in either shape survived every re-embed and `--apply` oscillated.
  `normalize_epub_identifiers` (in `epubdates.py`, the dc:date pass's
  module; the zip rewrite is now the shared `_rewrite_opf`) runs after
  every EPUB embed in reconcile `--apply` AND `run flush`, and forces
  the file's identifier set to the DB's by the same rule `diff_fields`
  applies: matches kept (first wins), `FILE_ONLY_IDENTIFIERS` and the
  writer's `calibre`/`uuid` schemes kept (a DB row typed `calibre`/
  `uuid` is satisfied like any other entry, never re-inserted),
  everything else removed, unsatisfied DB entries inserted after the
  last identifier, and a stale package slot rewritten in place to
  `calibre:<books.uuid>` (id attribute and position kept; the
  reference never dangles). Scheme-less elements NEVER satisfy an
  entry: the reader check_isbn-normalizes scheme-less `urn:isbn:`
  values, so they are removed and the entry inserted scheme'd (raw
  round-trip). Refusals are scoped to what the surgery must name
  (insertions need both bindings; removals/rewrites proceed without),
  already-canonical files are byte-identical no-ops, and the read-back
  re-diff stays the arbiter. `db_record` selects `books.uuid`; flush
  JSON carries `epub_identifiers_normalized`. A DB row typed outside
  the reader's surface (`calibre`, `uuid`) reads as permanent drift:
  no writer can emit a value the reader never reports; the residual
  names it.

## Programmer-facing contract notes (3.63.2 onward, the cquarry 1.27.0 floor)

- **The floor is 1.27.0, and the 3.63.1 byline-repair caveat is
  retired.** The 3.63.1 note below says a reused piped row's sort
  repair takes the piped form, never the display comma name; that was
  true of 1.26.3 exactly and is WRONG on 1.27.0 (the display-form
  parity wave): `set_author_sort_name`, `rename_entity` (old-name
  lookup and merge detection), `set_link_map(kind="authors")`, and
  `remove_entity_everywhere` all resolve the display comma form now.
  The frontend's one consumer of the wave is `--rename-entity
  authors`, and `TestRenameEntityDisplayFormParity` (version-gated)
  pins both addressing directions at the verb: the display comma form
  reaches a piped-stored row, and the raw stored spelling still wins
  first, deliberately. Lane details with no frontend seam:
  `set_authors`/`add_book` display-normalize pipe-bearing inputs, and
  piped-stored authors' on-disk layout takes the display form on each
  book's next write (stored paths match until then, so the tree audit
  and reconcile are unaffected).

## Programmer-facing contract notes (3.63.1 onward, the cquarry 1.26.3 floor)

- **The floor is 1.26.3 for the piped-author resolution.** Every author
  write seam (`run phase2`'s import over verbatim creator strings, the
  set-write fixes path, `add_book`, the `--set-authors` verb) relies on
  cquarry resolving incoming author names through BOTH spellings: raw
  first, then the piped form the create path stores. Below 1.26.3 a
  comma-bearing byline over a piped artifact row dies on
  `UNIQUE(authors.name)`. `set_author_sort_name` still resolves STORED
  spellings only: repairing a reused piped row's sort takes the piped
  form (`'Name| Piped'`), never the display comma name.
  `TestSetAuthorsPipedRowParity` (version-gated) pins the seam.

## Programmer-facing contract notes (3.63.0 onward, the issue-#10/#11 fixes)

- **fetch_library_codes refuses placeholder classifications at every
  seam.** `valid_lcc`/`valid_ddc` (the issue's classification-shape
  regexes plus the MLCM/MLCS/CPB/`IN PROCESS` placeholder gate, which
  catches shapes the regex alone admits like `MLC 2024/...`) run in
  `parse_mods` per element (a junk 050 on the first record is skipped;
  a later record's real classification still wins), at both cache-read
  sites, and once as a catch-all at the single consumption point
  before values become writes/report/worklist (the point a mocked or
  future seam cannot bypass). Junk reads as a miss everywhere: nothing
  written, worklisted, and a sanitized junk-only entry fires
  `--sru-fallback` exactly like a fresh miss. Pre-guard cache entries
  need no bump; the read-side sanitize covers them.
- **reconcile's identifier diff is two-directional.** A file-side
  identifier type the DB lacks is drift (issue #11: after
  `clear_identifier` the OPF value stood and reconcile read in-sync),
  because `calibredb embed_metadata` regenerates the OPF wholesale and
  `--apply` removes it. `FILE_ONLY_IDENTIFIERS` (`uri`, `ean`) stays
  exempt: every embed re-adds the book uuid and publisher `ean`s were
  already recorded as legitimate, so strict equality is still not the
  rule and a freshly embedded book still reads in sync.
  `verify_embedded` shares `diff_fields`, so the post-embed read-back
  judges the removal direction by the same rule. PDFs are unchanged:
  their read-back never compares identifiers.

## Programmer-facing contract notes (3.62.2 onward, the decode blanket)

- **Every text-mode subprocess call carries errors="replace", and an
  AST tripwire enforces it.** `tests/test_scripts.py`'s
  `test_every_text_spawn_carries_errors_replace` walks every
  `subprocess.*` call under `src/` and `scripts/` and fails on any
  text-mode call (`text=`, `universal_newlines=`, `encoding=`) whose
  `errors=` is missing or is not the literal `"replace"`. New seams
  get the flag for free or the suite refuses; bare-name subprocess
  imports (`from subprocess import run`) and `import subprocess as
  sp` are outside the walk's shape and against tree convention. The
  3.62.1 note's "raised, not fixed" tail is hereby resolved: the
  sibling holes closed in this release (issue #9), decode only.

## Programmer-facing contract notes (3.62.1 onward, the battery-degrade fix)

- **check_pdf's `_run` never raises and never hides a timeout.** It
  decodes with `errors="replace"` (the crash that actually killed the
  2026-10-11 battery: `text=True` + strict decode turned qpdf's
  non-UTF-8 warning echo into an unhandled UnicodeDecodeError, exit 1,
  no JSON report, and `_pdf_battery`'s rc-in-(0,1) seam then died on
  the empty temp file) and returns a `_TimedOut` sentinel (returncode
  None, empty outputs) when a subprocess blows its budget: None still
  means no-binary/OSError, `_TimedOut` means out of time. Only
  check_file's `qpdf --check` caller names the cause (verdict
  "timeout" + advisory `qpdf_timeout` finding); every other caller
  treats the sentinel exactly like None. `qpdf_timeout` sits outside
  `_STRUCTURAL_KINDS` on purpose (environmental trigger, not file
  damage), so the exit contract is unchanged. The sibling `text=True`
  seams (run.py's `_run`, integrate.py, the other scripts) still carry
  the strict-decode hole; raised, not fixed in 3.62.1.

## Programmer-facing contract notes (3.62.0 onward, the three-issue fixes)

- **The screen's filename fallback feeds classify_titles parsed seeds.**
  For a file with no embedded metadata, ebook-meta reports the whole
  filename stem as the title and Author(s) "Unknown" (verified live,
  calibre 9.15). `_screen`'s within-batch loop now compares
  `_filename_seed()` output when BOTH records look metadata-less (no
  authors, or the placeholder): first parenthesized group = author
  segment (order-free token set, "Last, First" == "First Last"), text
  before it = title. A second gate requires the whole stems' token sets
  to agree, so a site-first `(z-library.sk)` group cannot over-match
  two different works. classify_titles stays the one title-pair judge;
  the seed only chooses WHICH strings it judges. Any real author
  (non-placeholder) on either side never takes the path, and a
  token-set disagreement falls through to the raw stem comparison,
  unchanged.
- **reconcile's apply failures collect into a `failures` list** printed
  as a FAILURES block on stdout immediately before the summary, and the
  summary carries the count (`COMPLETED WITH ERRORS: N failed
  operation(s) (listed above); M file(s) still drifted on read-back.`,
  issue #6). `embed_calibredb(ids, library_root, failures)` takes the
  list as a required third param and names the failed chunk's id span;
  `embed_pdf`/`embed_djvu` take an optional `failures=` kwarg and carry
  book id and format. The inline stderr lines stay. A residual-only
  failure (every embed rc 0, the #9177 class) prints no dangling
  "(listed above)".
- **fetch_library_codes' misses default is beside the script**
  (`default_misses_file()`), never CWD-relative: the documented
  invocation runs from the library root, and the worklist must not land
  inside the library (issue #7). `--misses-file PATH` overrides.

## Programmer-facing contract notes (3.61.0 onward, the EPUB3 dc:date round-trip fix)

- **The canonical dc:date is a full ISO instant, not date-only.**
  `canonical_date_target(pubdate)` in `src/cquarry_cli/epubdates.py`
  (`norm_date` + `T00:00:00Z`; '' stays '' -> zero dates) builds the
  target, and BOTH embed paths take it from there (reconcile's apply
  pass and `run flush`). Why: calibre's EPUB3 reader nudges a date-only
  dc:date off month boundaries (`fix_only_date`, calibre utils/date:
  day 1 becomes day 2, a month's last day pulls back one), so the
  3.56.0 date-only canonical read back one day off through ebook-meta
  for every day-1 pubdate and the read-back re-diff never converged
  (issue #4: five EPUB3 residuals, all day-1 pubdates; CBT 2020-10-01
  read back 2020-10-02T00:00:00+00:00). The EPUB2 reader uses the
  general date parser, which never nudges; that is why the EPUB2
  multi-date class converged and only EPUB3 residuals remained. A full
  ISO instant round-trips exactly under both readers (calibre's own
  EPUB3 writer emits full ISO via `isoformat`). The 3.56.0 surgery
  (`canonical_dc_dates`) is unchanged and still generic; books already
  carrying a date-only canonical stay in-sync when mid-month and keep
  reporting DRIFT when day-1/month-end until the next `--apply`/`flush`
  rewrites them.

## Programmer-facing contract notes (3.60.0 onward, run news)

- **`run news` addresses recipes by exact TITLE, and the seam cannot
  do better.** The verb spawns `ebook-convert "<Title>.recipe"
  out.epub` (what upstream's own help documents); upstream's internal
  id addressing (`builtin:<slug>` via the `CALIBRE_RECIPE_URN` env var
  its GUI sets) has no public enumeration, so title is the only honest
  key. Consequence pinned by tests: a title `--list` ships
  MORE THAN ONCE (calibre 9.15 carries 13 collisions; Deutsche Welle
  x7) is a usage refusal on an explicit `--recipe` (title resolution
  would silently fetch the first match), and inside the curated
  default or `--all` it degrades to a skip warning instead. The
  enumeration parse keeps the RAW post-tab bytes (titles with
  leading/trailing spaces resolve exactly); `_title_for` accepts
  stripped input and maps it back to the raw string.
- **The batch rails are the verb's own** (`news.py`, routed headless
  via dispatch_headless: no library, no db, no backup, no
  closed-Calibre guard): curated DEFAULT_RECIPES default (a stale or
  ambiguous entry warns and skips, never fatal), dry run by default,
  network at `--apply` only, strictly sequential spawns (no
  hammering), one report row per dead recipe with its PARTIAL output
  deleted (the catalog sweeps' stale-file rule: a resume must not
  skip on a half-written edition), resume = existing non-empty file
  unless `--force`, default dest `./news/<date>/` (date-scoped so
  yesterday's editions never shadow today's), default timeout 1200s
  (the live drill: BBC News = 128 MB in ~4.5 min). Progress lines
  print only in text mode; `--format json` output stays parseable
  (plan: `{plan:{dest,recipes,warnings}}`, apply:
  `{results,fetched,already,skipped,failed}`).
- **`run news` is the third network verb** (backfill --apply, phase2's
  post-commit downloads, news --apply) and the only one whose upstream
  seam ALSO phones home by design: ebook-convert refreshes the recipe
  source from calibre's server at fetch time ("Trying to get latest
  version of recipe"); that is upstream's default, kept deliberately
  (fresher recipes fail less), not a hidden fetch.

## Programmer-facing contract notes (3.59.0 onward, the truthed-up + json help)

- **Verb pages are claim-map truth.** `VERB_FLAGS` claims `backup_dir`
  for every verb whose `--apply` demands it (phase2 + the
  dispatch_integrate needs_backup set), and the per-verb shared footer
  is verb-aware via `shared_flags_for` + `APPLY_VERBS`: the
  acquisition-pathway verbs (phase1/sign/approve/phase2/phase3) have NO
  --apply and their pages must not advertise one. `takes_apply` in the
  json surface is the same table.
- **`--help json` is the machine surface**: the complete parser
  (groups, flags, run verbs with claimed flags + prose + shared) as
  JSON generated from the live parser, `sort_keys` deterministic, and
  NEVER painted (the intercept exempts the json topic from `paint()`
  so the output stays valid JSON under FORCE_COLOR. An agent's
  single-artifact CLI reference; the AI-grokability probe (2026-10-06)
  is what drove the truth-up.

## Programmer-facing contract notes (3.58.0 onward, the colored help)

- **Help pages paint at print time, never at layout time.**
  `helpcli.paint(text)` applies the CPython 3.14 argparse theme
  (lattice-music's shipped contract: FORCE_COLOR forces, NO_COLOR and
  PYTHON_COLORS=0 suppress, piped stays plain) to FINISHED layout lines;
  the renderers stay plain-text so column math never sees codes.
  `stripped(paint(x)) == x` is a pinned invariant. New help text needs
  nothing color-specific unless it must NOT be painted (avoid ALL-CAPS
  words you do not want yellow; the label regex paints them).

## Programmer-facing contract notes (3.57.0 onward, the two-level help)

- **The help surface lives in `src/cquarry_cli/helpcli.py` and answers
  before argparse.** `handle_help(argv)` runs first in `cli.main()`:
  `--help TOPIC` / `run --help VERB` / `run VERB --help` return
  `(exit_code, text)`, bare `--help`/`-h` returns None and lands on the
  parser's `_OverviewHelp` action, which prints `overview(parser)`.
  Flag tables are generated from the parser's argument groups (found by
  the title constants helpcli owns: MODES/SCOPING/OUTPUT/DISPLAY/
  MODIFIERS/WRITE/SET), so group assignment IS topic coverage. The
  curated layer is `VERB_FLAGS` (the verb claim map) + `VERB_PROSE`;
  tests/test_help.py pins every run flag claimed or shared, every mode
  in the overview, every choice paginated. New run flags must join the
  claim map or the pin fails.
- **The modes group is a titled regular group, not an argparse
  mutually exclusive group** (argparse gives exclusivity groups no
  title): the pick-one enforcement is the explicit post-parse check at
  the top of `cli.main()` (exit 2, names the picked flags). Do not
  re-add a second exclusive group for modes. The set-mode target
  sources keep their real exclusive group (untitled, inside the set
  section).

## Programmer-facing contract notes (3.56.0 onward, the dc:date convergence batch)

- **reconcile's EPUB embeds end with an OPF normalization pass**
  (`normalize_epub_dates`, after the calibredb chunks, before the
  read-back): every embedded EPUB's metadata block is forced to exactly
  one `dc:date` carrying `norm_date(db pubdate)`, or zero dates when the
  DB pubdate is the sentinel (matching diff_fields' comparison; the
  date-only target superseded 3.61.0 by `canonical_date_target`'s full
  ISO instant, see the issue-#4 note). The
  live class it closes (#9177/#9635): calibredb's EPUB2 writer rewrites
  only the EARLIEST dc:date in place and leaves the rest standing,
  while calibre's EPUB2 reader reports the MINIMUM, so multi-dated
  packages never converged. The surgery is text-scoped to the
  `<metadata>` block (`canonical_dc_dates`): dcterms:modified and
  everything outside the block are untouched; an already-canonical file
  is byte-identical (no zip rewrite); insertion goes after the last
  DTD-predecessor element (title/creator/subject/description/
  publisher/contributor). A file that cannot be safely rewritten (no
  metadata block, no `xmlns:dc` binding for insertion, unreadable zip)
  is a named failure (`dc:date normalization failed`, stderr) that
  fails the run; the read-back re-diff stays the arbiter. The zip
  rewrite is whole-archive (entry order and per-entry metadata
  preserved) through a temp file + os.replace in the file's directory.
- **The pass lives in `src/cquarry_cli/epubdates.py` and `run flush`
  runs it too** (the follow-up to 3.56.0, sharing the module; ships
  with the next release): after a green embed pass, every flushed
  book's EPUB is normalized the same way, a normalization failure
  fails the verb, and the report carries the count (text line;
  `epub_dates_normalized` in JSON). The script imports norm_date and
  normalize_epub_dates from the module (a checkout run without the
  package importable inserts the repo's src/), and a test pins the
  re-exports as the module objects, so a fork cannot rot flush.

## Programmer-facing contract notes (3.55.2 onward, the live-seam drill)

- **calibredb catalog's argv contract is unique and live-verified**: the
  output filename is the FIRST token after the subcommand and every
  option follows it, the library via `--library-path` (calibre 9.15).
  The placement every other calibredb command accepts (`--library` after
  the command) dies with "Must specify the catalog output filename
  before any options". tests/test_integrate.py asserts the full command.
- **Live-drill facts, calibre 9.15**: ebook-device's no-device answer
  ("Unable to find a connected ebook reader.") rides stderr with rc 0 and
  run device surfaces it; the BIBTEX catalog plugin omits any book
  missing title/authors/publisher/pubdate (README caveat); `calibredb
  fts_index reindex` only QUEUES extraction -- headless completion needs
  upstream's --wait-for-completion (a `--wait` passthrough is the
  recorded improvement candidate) or Calibre's next start. The drill ran
  every other Phase 20 verb against real binaries (scratch libraries,
  CALIBRE_CONFIG_DIRECTORY sandbox): clone, backup-metadata,
  restore-database, fts-index, catalog-epub, customize, debug-tools all
  verified end to end; run device without hardware is the one uncovered
  seam.

## Programmer-facing contract notes (3.55.1 onward, the audit batch)

- **Spawn-point refusals are now uniform**: run flush and run export moved
  their shutil.which checks after the dry-run return, so every verb's
  missing-binary refusal sits at its spawn (fts-index's --fts-status still
  refuses immediately because that action IS a spawn).
- **debug-tools' existence rules are per action**: explode checks its FILE
  and implode checks its DIR only (the other operand is upstream's output,
  created on demand); the other four tools check every path.
- **The schemawrite company guard consults all five dest lists** (book
  verbs, set sources, and both batch tuples); a batch flag beside a schema
  verb is a usage refusal, never a silent drop.
- **The SRU fallback fires on cached-out misses too**: the block sits at
  the top level of the target loop, not inside the network branch, so a
  resume re-run gets the work-level retry. work_query strips double quotes
  (a quoted CQL string cannot contain them, and a malformed query burns
  three retries plus abort-counter headroom).

## Programmer-facing contract notes (3.55.0 onward, the Phase 20 parity lane)

- **The headless verbs are subprocess seams with spawn-point refusals.**
  `integrate.py` hosts backup-metadata, restore-database, clone, fts-index,
  catalog-epub/bibtex; customize, debug-tools, and device need no library and
  are routed by `dispatch_run` before any database resolution
  (`dispatch_headless`). The missing-binary refusal (`shutil.which`) sits
  with the spawns, never ahead of a dry run: CI has no calibredb, and a
  verb-top check refused even the plans (339cb06's fix). restore-database
  CREATES a database: `--target` required, existing metadata.db replaced
  only under `--force`, an OPF-less target refused, no `--backup-dir`
  (upstream keeps its own `metadata_pre_restore.db`). clone's dry run says
  NO BOOKS copy; the target must not exist or must be empty and never
  collides with the source. catalog's output extension is enforced per verb
  (`_CATALOG_EXTS`): calibredb catalog silently falls back to the EPUB
  plugin on an unrecognized extension. fts-index's `--enable` writes a
  preference row and carries its OWN backup rule in-verb (the trash
  precedent); the reindex touches only the sidecar and needs none.
- **The library-schema writes are one dispatcher: `schemawrite.py`.**
  `SCHEMA_WRITE_DESTS` (dests.py) holds the five dests; they refuse the
  company of any book verb or set source, run one write per invocation, and
  take the full rails. The custom-column doors refuse the NON-NEGOTIABLES
  labels at the argument layer (`_check_column_label`); add sets
  update_all_last_mod_dates_on_start (named in the dry run), remove only
  flags mark_for_delete. `--column-is-multiple` is refused as an orphan
  modifier. The flags with no nargs (delete, remove) store plain strings,
  not tuples. The dry-run peek opens one read-only CalibreDB and must do
  BOTH reads inside its open block (the column read used to run after
  close). Test-fixture trap, now pinned: the preferences table needs
  `UNIQUE (key)` (Calibre's real shape) or INSERT OR REPLACE inserts second
  rows and every fetchone() sees the stale first one.
- **The sign/approve pair.** `manifest.approve_from_verdicts` REPLACEs the
  approved list from the per-file verdicts; `run approve` wraps it (loads
  with `check_approval_pairing=False`, the validate opt-out, because the
  repair door must load the broken pairing it fixes); `sign_manifest`
  replaces the pairing cross-check with the derived-vs-listed comparison,
  which covers BOTH divergence directions and names approve as the fix.
  Phase 2/3 loads keep the full validator.
- **Supersedes two stale notes below**: the 3.37.0 `--fts` route decision
  ("the one table cquarry 1.20 does not expose... read directly") and the
  3.44.0 "exactly one raw-SQL read left" note both describe the retired
  modes/fts.py sidecar read; the tier has zero raw-SQL reads since the
  get_dirtied_formats() adoption, and the floor line in the 3.44.0 section
  (cquarry >= 1.22.0) is superseded by pyproject's.
- **reconcile's verify-after-embed**: `verify_embedded` re-diffs every file
  a writer claimed; residuals fail the run (exit 1, the class phase 3's
  seam already tolerates). `run flush` reports `queue_remaining` in JSON.
  fetch_library_codes' `--sru-fallback` caches work-level lookups under
  `work:` keys that cannot collide with ISBN keys; fallback failures count
  toward the consecutive-failure abort.

## Programmer-facing contract notes (3.54.0 onward, the seed-and-recover batch)

- **The phase-1 author seed cuts the bracket BEFORE the split.**
  `_stamps_from_embedded` partitions the whole `Author(s)` display line at
  the FIRST ` [` and only then splits on `" & "`: calibre renders N authors
  as `A & B & C & D [SortA & SortB & ...]` with the bracket wrapping the
  LIST, and the old split-first order seeded the sort forms as phantom
  authors (live case: a correct 4-author stamp seeded 7). The single-author
  `Name [Sort, Form]` form and the Unknown drop are unchanged. A display
  name carrying a literal ` [` loses its tail by design, the same recorded
  trade as stamp_epub's `_display_author`; the manifest is the review
  step's to correct.
- **stamp_pdf's parse-crash class gets exactly one mechanical recovery.**
  When the exiftool write exits nonzero AND the output carries a Perl-space
  parse error (`_PARSE_CRASH_RE`; the live shape: "Can't find Root object"
  off a malformed catalog Names array, on a file `qpdf --check` passes),
  `_rebuild_in_place` runs one `qpdf --replace-input` rebuild gated on the
  page count (qpdf missing, unreadable either side, or a changed count:
  the already-made backup is restored and None comes back), and only a
  verified rebuild retries the stamp ONCE, re-reading
  `_has_calibre_authorsort` afterward because the rebuild rewrote the
  packet. The stubborn-XMP class (write rc 0, read-back disagrees) is
  untouched and never retries; any other nonzero exit (no Perl-space
  signature) never recovers either. `_run_qpdf` is a seam like the other
  subprocess helpers.

## Programmer-facing contract notes (3.53.0 onward, the EPUB stamp tool)

- **`scripts/stamp_epub.py` is stamp_pdf's EPUB sibling, CLI-shaped identically**
  (dry-run default; `--apply` demands a `--backup-dir` refused inside any
  target's directory; the `_check_isbn` checksum gate is exit 2, dry-run and
  apply alike; multi-author joins " & "). The write is ONE `ebook-meta`
  invocation over the fixed field set (title/authors/publisher/isbn); a
  field the caller leaves off is not passed at all. Two guards stamp_pdf
  does not have: a target named twice is refused (exit 2, one file one
  stamp), and a failed stamp STOPS the list with the remainder named AND
  recorded `left_unstamped` in the `--json FILE` report (statuses:
  `dry_run`/`stamped_verified`/`stamp_failed`/`left_unstamped`), the
  bijection record.
- **The EPUB verify contract is two-sourced on purpose.** Title/authors/
  publisher verify from the `ebook-meta` read-back with the author compared
  as the display segment before the ` [` bracket (`_display_author`; live
  files render `Name [Sort, Form]`). The ISBN NEVER verifies from the
  read-back: `_opf_identifier_candidates` reads the OPF via the container's
  rootfile entry (never the entry name) and collects every `dc:identifier`'s
  text AND `id` attribute; `_normalize_identifier` drops an optional leading
  `urn:`/`isbn:` (also the `isbn_` id spelling) then all non-alphanumerics,
  case-insensitive; the stamp verifies when ANY candidate equals it. This
  makes an already-right ISBN an honest no-op (the writer keeps the
  producer's spelling, sometimes adding its own canonical identifier
  alongside) and makes the wrong-ISBN replace verifiable; no `--isbn`
  requested skips the check entirely. Tests pin all of it against the REAL
  ebook-meta (`TestStampEpubLive`, skipUnless the binary is on PATH) plus a
  mocked-seam class, so the fixture zips are the verify inputs.

## Programmer-facing contract notes (3.52.0 onward, the screen-semantics batch)

- **`classify_titles` is the one title-pair judge.** Everything the
  screener (library path, within-batch path) decides about two titles
  goes through it; do not re-derive normalized comparisons at a call
  site. Verdicts: `duplicate` (equal base, equal core subtitle), `related`
  (colon-boundary containment: one full title equals the other's
  pre-colon base or post-colon subtitle; a masked duplicate as often as
  two products of one series), `volume_sibling` (both sides declare
  volume annotations and they disagree, or the cores differ by one
  trailing bare ordinal), `distinct` (shared base, differing real
  subtitles), None (no opinion). The arabic-signature gate
  (`_volume_signature`, the 3.25.0 shape, raw token keys) is unchanged
  and deliberately stricter than the annotation comparison
  (`_annotations`, canonical kinds, roman-aware): a one-sided arabic
  declaration stays a silent no-match because surfacing every sibling is
  the recorded 19-candidate Wandering Inn flood. `_annotations` values
  are ints (roman parsed), so "Vol. 1" and "Volume I" agree; the
  signature keeps string values and its `{("book", "8")}` shape is
  pinned.
- **The screen's report has two refusal classes and three advisory
  classes.** Refusals: `library_hits`, `batch_duplicates` (run.py's
  `_screen_duplicates` refused-set contract, unchanged). Advisories:
  `related_hits`/`batch_related` (candidate pairs, count toward exit 1,
  land in the manifest's `checks.related_works`) and `batch_volumes`
  (multi-volume set members, informational, never exit 1, land in
  `checks.volume_siblings`). NO advisory sets a file's verdict; phase 1
  passes a notes dict into the seam to receive them. A test pins the
  masked-duplicate pair (library "Mothership: Wages of Sin" vs the bare
  "Wages of Sin" file) as `related`, not a pass.
- **stamp_pdf's `--isbn` is checksum-gated at the boundary**
  (`_check_isbn`, exit 2, dry-run and apply alike, separators tolerated).
  The roadmap box's Hewitt "valid form" 1-59863-503-5 also fails its
  check digit; the guard refuses it, so that number needs re-sourcing.
- **`_apply_opf` writes pubdate date-only** (`_date_only`): a downloaded
  OPF has no trustworthy time-of-day, so `YYYY-MM-DDThh:mm...` truncates
  to `YYYY-MM-DD` before `set_pubdate` (which canonicalizes to midnight
  UTC). Bare years and unparseable forms ride through and fail
  `set_pubdate` exactly as before.

## Programmer-facing contract notes (3.50.0 onward, the calibre-touched PDF fix)

- **stamp_pdf's author_sort erase rides calibre's own writer.** exiftool
  cannot write the calibre XMP namespace (not in its tables; a
  user-defined `-config` table registers but never associates with the
  packet parse, so deletes find nothing). When the stamp sets authors
  and `exiftool -s3 -Author_sort` shows the property,
  `_erase_ebook_meta_args` builds a value-preserving `ebook-meta` pass
  whose `--author-sort ""` (empty is null, so calibre writes no sort of
  its own) makes calibre's PDF rewrite drop EVERY calibre-namespaced
  XMP element from the old packet; docinfo Keywords (the ISBN carrier)
  survive the rewrite. Detection reads the raw property, not the
  rendering, because an author NAME can legitimately contain a bracket.
  `_verify` remains strict equality: the file is cleaned, the comparison
  is not loosened. The calibre facts behind it, verified on 9.15:
  `create_book_entry` honors an embedded author_sort verbatim (the
  import-poison half), and `ebook-meta --authors` auto-computes a sort,
  which is why the null override is load-bearing.

## Programmer-facing contract notes (3.49.0 onward, the roadmap findings batch)

- **audit_drm's N/A rows reach the CSV.** The directory- and library-scan
  loops used to `continue` past N/A verdicts (DJVU) before the CSV
  append, so `_drm_verdicts` missed them and the manifest recorded
  `unscanned` for a format that was judged. N/A rows are now written
  (still excluded from the counters/summary), and the instrument test
  pins `"N/A"` in the verdicts dict. N/A remains no quarantine reason
  (only DRM/ERROR are).
- **Phase-1 stamps seed from embedded metadata first.**
  `_stamps_from_embedded` reads the `ebook-meta` display output
  (padded labels, `" : "` separator, authors joined `" & "`); the five
  fields title/authors/publisher/pubdate/language merge per-field over
  the filename parse, and ISBN is deliberately never seeded. A pubdate
  that fails `datetime.fromisoformat` is dropped (a bare year would fail
  cquarry's `add_book`); a read with `Traceback` on stderr returns no
  data (calibre exits 0 on unparseable files and prints its own
  reversed-order filename guess, which must never beat the decided
  "Author - Title" parse); `Unknown` placeholders are dropped; a missing
  binary degrades to filename-only with one warning; a per-file failure
  lands in the entry's `repairs`. `_drive_stamp` is unchanged.
- **The phase-2 `#source` stamp is verified in-batch.** A fresh book's
  first `set_custom_column` must return `changed=True`; `False` raises
  inside the one `batch()`, rolls the import back, and exits 1 with the
  library unwritten. This is the effect flag, not a read-back
  (WritableCalibreDB has no custom-column reader; a true read-back would
  need a cquarry API and is a recorded future option). The 2026-09-18/19
  "all Anna's Archive" observations were an out-of-verb door: both signed
  manifests carry zero `imported_id`s, and the DB showed the reviewed
  provenance landed on 77 of 79 books (the mismatches were the
  manifest-None files).
- **Only lossy-marker bindery repairs consent-gate.** `_mirror_lossy`
  records every gate-accepted repair with a `"lossy"` class judged by
  `_LOSSY_REPAIR_MARKERS` (the five fix keys bindery's own gate treats as
  lossy strips), and only those set `flagged`; structural-only files stop
  firing `lossy_consent` decisions. The decision detail carries the lossy
  summaries. Phase 2's consent re-drive flips and refuses over every
  recorded repair (bindery applies all of them), not just the flagged
  ones. Since 2026-09-21 the class is judged against the repair record's
  structured `fixes` dict (bindery-cli v0.45.0's structured-fix records),
  never against the rendered summary string; the summary rides along as
  the display line. `_BINDERY_MIN_VERSION` probes the PATH bindery and
  hard-errors below 0.45.0 naming the upgrade: an older binary would
  class every strip as structural (the vacuous-consent hole again), so
  too old is never a silent downgrade.

## Programmer-facing contract notes (3.48.0 onward, the wave-2 refactor + consent batch)

- **The write-verb dest lists have one source: `dests.py`.**
  `SINGLE_BOOK_DESTS`, set mode's target sources (`SET_MODE_SOURCES`),
  and the `--batch-*` verbs (`BATCH_VALUE_DESTS` counted by presence,
  `BATCH_BOOL_DESTS` by truthiness) live there; `WRITE_FLAG_DESTS` is
  the restrict-refusal aggregate over all four. writeops re-exports the
  single-book list (setwrite's combination guard and the tests read it
  as `writeops.SINGLE_BOOK_DESTS`); tests/test_dests.py pins every
  member against build_parser(), so a dest that exists only in a list
  (or only in the parser) cannot rot.
- **One backup helper: `backups.make_backup`** (run phase 2, the
  integrate verbs, and set mode's `--apply` all call it). The recorded
  error-mapping decision: a `--backup-dir` inside the library is a
  USAGE problem (exit 2), so the shared helper raises the
  stdlib-neutral `ValueError` and each dispatcher keeps its own
  usage-path mapping; unwritable destinations and sqlite failures raise
  `ValueError` too (setwrite already wrapped them into its usage path;
  run/integrate previously propagated a traceback).
- **bindery's `manual_watermark_repair` decisions mirror into
  `decisions_needed` as `manual_repair`** (`_mirror_bindery_decisions`,
  the sibling of 3.43.0's `_mirror_lossy`): books bindery refuses to
  auto-strip used to vanish from the durable record entirely.
- **A dry phase 1 emits a `lossy_consent` decision per lossy-flagged
  file, and the resolution lives in the manifest.** The reviewer sets
  the decision's `"resolution"` to `"apply"` and re-signs; phase 2 then
  drives `bindery run phase1 --apply-lossy` itself (before the import
  batch opens), flips the lossy records to applied, and consumes the
  decisions. Consent is all-or-nothing: a partial resolution refuses
  before anything runs, a failed strip fails the verb with the library
  unwritten, and an unresolved lossy_consent still blocks like any open
  decision. The old path (re-run phase 1 with `--apply-lossy`) still
  works; it just no longer orphans the dry manifest.

## Programmer-facing contract notes (3.45.0 onward, the curation + trash batch)

- **The write verbs keep step with three new dests**: `--rename-entity
  KIND OLD NEW` (kinds: authors/series/publishers/tags, refused at
  builder time otherwise; a rename into an existing row MERGES and the
  moved-book count is the changed signal; a no-match old name is
  cquarry's ValueError -> exit 1) and `--set-author-sort` /
  `--set-title-sort BOOK SORT` (verbatim passthroughs). restrict's
  `_WRITE_FLAG_DESTS` and writeops' `SINGLE_BOOK_DESTS` both carry
  them; a test pins the restrict refusal so the list cannot rot.
- **The trash surface is two-sided.** `--trash` is a read mode over
  pure filesystem inventory (`modes/trash.py:collect_trash_entries`,
  upstream's `b/<id>/`+`f/<id>/` layout); it opens no write handle and
  is library-shape, so `--restrict` does not scope it (tree-audit
  precedent). `run trash --empty|--expire DAYS` owns the lifecycle
  through cquarry 1.20's verbs: dry-run listing by default, `--apply`
  executes, `--format json` carries `{plan, results}`. The apply half
  opens metadata.db writable to reach the upstream methods, so the
  closed-Calibre guard applies in dispatch_integrate; NO backup is
  required (the database never changes). `run trash` sits in
  `INTEGRATE_PHASES`, outside `verbs_need_targets` and `needs_backup`.

## Programmer-facing contract notes (3.44.0 onward, the truth-and-hardening batch)

- **The frontend tier has exactly one raw-SQL read left, the recorded
  one.** `_precedent_tags` delegates to cquarry 1.22's
  `CalibreDB.precedent_tags` (the 4-table JOIN lives upstream; results
  come back alphabetized), and `_remove_book_dry_run` reads through
  CalibreDB (`get_book` + `get_formats`). `modes/fts.py`'s
  dirtied-formats sidecar read remains the only recorded exception.
  Floor: cquarry >= 1.22.0.
- **The publish path is hardened** (SHA-pinned actions, top-level
  contents: read, concurrency no-cancel, pinned ruff + suite before
  build, twine --strict + wheel smoke, and a create-release job minting
  the Release from the tag): the same shape shipped in cquarry 1.22.0
  and vir-tui. The pypi-environment deployment-policy idea is RECORDED
  AS REVERTED: REST-created policies are branch-type only and reject
  tag deployments outright (cquarry's v1.22.0 publish proved it);
  tag policies are UI-only today.
- **The version-sync set is wider than the pin test used to check.**
  tests/test_version.py now also guards spec.md's `**Version:**`
  header, the spec Dependencies line's cquarry floor against
  pyproject's, and roadmap.md's `Updated as of` stamp. A release bump
  touches: `src/cquarry_cli/__init__.py`, `VERSION`, `pyproject.toml`,
  the newest patchnotes heading, `spec.md`'s Version header, and
  `roadmap.md`'s stamp.
- **GitHub repo surfaces**: an actions-only dependabot keeps the new
  SHA pins current; a `release-tags-protected` ruleset blocks deletion
  of `refs/tags/v*`.

## Programmer-facing contract notes (3.43.0 onward, the record-integrity batch)

- **The phase-1 manifest filename is unique per batch.**
  `{date}-batch.json` collides only on the date, so a second same-day
  batch takes `{date}-batch-2.json` (the `_backup_db` exists()-loop);
  the fixed name let two batches silently destroy the durable record
  phase 2 resume and phase 3 consume.
- **Provenance seeds `Z-Lib`, the renamed enum value.** The 2026-09-13
  ruling renamed the 3.40-era `Z-Library` #source value to Brandon's
  spelling; the library's enum carries `Z-Lib` only, so the seeder,
  the fixture, and the skills all track `Z-Lib` now (3.40-3.42
  manifests say `Z-Library` and need the hand-correction before
  signing).
- **Bindery's gate-accepted EPUB repairs are mirrored into the per-file
  `lossy` records** (`_mirror_lossy`: repair status accept/partial ->
  `flagged: true` plus the named repairs and an `applied` flag), which
  is what the seal binds; before 3.43.0 sign consented to repairs the
  manifest never carried.
- **The Calibre-running refusal is lock-class exit 1 everywhere** (set
  mode, phase 2, phase 3, dispatch_integrate): usage problems exit 2,
  an open Calibre is not a usage problem. dispatch_integrate runs its
  usage guards BEFORE `find_db`, so a missing `--ids` is exit 2 however
  resolvable the library is.
- **`--export` propagates its refusals** (unknown `--format` 2, bad
  `--show-custom` 1; run_export returns them like run_search_export),
  and the implicit `--wing` fallback passes `fmt=args.format`.
- **The TUI's `_restricted` parse-failure notice goes through
  `_notify`**, which blocks on Enter: every caller resets the terminal
  right after the prompt, and a bare print was erased before it could
  be read (a typo'd scope ran UNRESTRICTED silently).
- **RestrictedView scopes `get_tag_counts`** (the last read mode
  reading a global aggregation): recounted from the scoped rows like
  `get_entities`, uncarried tags absent. NOTE the ratings recount key
  is `str(b["rating"])` and CORRECT: get_all_books rows carry the raw
  0-10 int, matching `CAST(rating AS TEXT)` entity names. THE FINAL
  AUDIT's L2.2 "4.0 key" finding was a misdiagnosis (it assumed star
  floats); the `int(round(stars*2))` formula it suggested would key
  "16" for a rating of 8, and test_restrict pins the correct key.

## Programmer-facing contract notes (3.42.0 onward, the blitz candidates)

- **`--audit` and `--health` share one derivation.**
  `modes/audit.py:collect_issues` returns every row plus the non-row
  extras (staleness, dirtied queue, the named metadata rows the prose
  blocks use); `run_audit` renders CSV + prose, `show_health` renders
  counts. Exit 0 always for --health (a dashboard, not the audit's
  CSV contract). Never derive an audit row in either renderer.
- **The catalog Markdown shape is `fmt="md"`** on write_catalog and
  both sweeps: `#` header (same provenance content), `##` per author,
  `- ` bullets with bold titles, hr + bold total. `--format` accepts
  `md`; the sweeps name files `.md`; json/csv/ai on a catalog stay
  silently-ignored text (pre-existing). Text form is unchanged.
- **Reading analytics' era split fires only when negative spans
  exist**: library-era spans (finished >= added) and pre-library
  reads report separate medians; a clean library keeps the old
  single-median line byte-for-byte.
- **The TUI's scope prompt is `_restricted(db)`**: blank = whole
  library, an expression resolves once through RestrictedView, a
  parse failure notifies and stays unrestricted (the CLI would exit
  1; the session has nowhere to exit to). Menu structure lives in
  `_menu_sections()` and Settings must stay the last section with
  Change Database/Quit first/second: the s/q aliases pin those
  coordinates.

## Programmer-facing contract notes (3.41.0 onward, the six-lens batch)

- **calibredb id lists are space-separated, never ranges.**
  `run flush` joins each chunk's ids individually: calibredb reads
  `5-900` as EVERY book between the endpoints, and the dirtied queue
  is generally non-contiguous (the range form embedded metadata into
  books the queue never named). `run flush --ids/--search` resolution
  failures are usage errors (exit 2), matching the other verbs.
- **fetch-ebook-metadata's `-o/--opf` is a store flag.** The OPF
  arrives on stdout; both call sites (`run._fetch_metadata` in phase
  2 and integrate's `run_backfill`) stage stdout to a temp file. The
  phase-2 ambiguity sniff reads "multiple" only: the no-result log
  says "No matches found", so bare "matches" classified every empty
  lookup as ambiguous. The seam tests mock subprocess, not the verb,
  so a regression cannot hide behind a mocked `_fetch_metadata`.
- **`run convert` skips already-has-target at plan time** (the merge
  verb's shape); apply counts those already-so, not failed. A
  registration failure after a successful conversion is a failed
  report row, never a traceback.
- **`dispatch_run` refuses `--restrict` (exit 2).** main() dispatches
  the run subcommand BEFORE the read-surface refusal gate, so the
  check lives at the top of dispatch_run; new run-verb plumbing must
  keep it there.
- **integrate's pgrep guard is fail-closed**: timeout or OSError
  means assumed-RUNNING (refuse --apply), matching run.py's recorded
  semantics. The old cut inverted it and proceeded against live
  Calibre.
- **Backfill apply failures are counted and fail the verb (exit 1)**;
  `_apply_backfill` wraps parse and write like run.py's `_apply_opf`
  (a malformed OPF is a failed row). ISBN selection prefers
  `opf:scheme=ISBN` and falls back to an ISBN shape through cquarry's
  `to_isbn13` (recomputed check digit; the first `dc:identifier` may
  be a Goodreads id).
- **The catalog sweeps propagate per-file failures (exit 1)**:
  `--all-wings`/`--all-saved-searches` count only files that exist,
  drop a failed entry's stale file (it must not stand in for the
  fresh write), warn regardless of `--quiet`, and report "N of M
  written". A saved search that no longer parses stays a
  warning-and-skip (the A.5 contract); a WRITE failure is not.
- **Set mode's backup takes the sqlite-API route** (run.py and
  integrate.py share the shape): timestamped, outside the library,
  `_UsageError` on failure. No copy2 anywhere on a write door.
- **`--audit` carries the metadata-quality rows** (the bindery-routed
  item): `find_invalid_uuids`, `find_sentinel_pubdates`,
  `find_bad_language_codes` as advisory `issue_type` rows with value
  brackets and summary blocks. False-positive notes live in the
  renderer comments (none by construction for uuids; year-1/101
  pubdates indistinguishable by design; the 3-letter shape check
  never flags a rare valid code). Real-library probe 2026-09-13: all
  three classes CLEAN at the DB level; bindery's 51 OPF-085s were
  file-side (stale sidecar OPFs), not DB drift.
- **Test guards stay below the last class.** Three files had suites
  appended after `if __name__ == "__main__"` (invisible to direct
  file runs, caught by the same repair as 0dc4789); appended classes
  go at file end.

## Programmer-facing contract notes (3.39.0 onward, Phase 19 C)

- **The integration verbs live in `src/cquarry_cli/integrate.py`** and
  dispatch through `run`'s subparser (`INTEGRATE_PHASES` in run.py).
  They are write-path code: read modes never import them. The shared
  lifecycle is `dispatch_integrate`: usage guards (exit 2 before the
  library opens), read-only target resolution (`--search`/`--ids`,
  unknown ids abort), then dry-run plans or the guarded `--apply`
  (anchored pgrep, timestamped `_backup_db` outside the library for
  convert/polish/cover/merge/flush; export touches nothing and needs
  no backup).
- **External programs are subprocess seams**: ebook-convert,
  ebook-polish, calibredb, fetch-ebook-metadata. Every seam tolerates
  the binary being missing as a setup refusal (exit 2), never a
  traceback. **[SUPERSEDED 3.59.1: `run phase2`'s post-commit download
  segment also touches the network; backfill is no longer the only one.
  SUPERSEDED 3.60.0: `run news` --apply is the third network verb.]**
  `run backfill` is the only verb that touches the network,
  and only at `--apply` (fetch-ebook-metadata).
- **run merge sends the duplicate to the trash**
  (`remove_book(..., delete_files="trash")`, cquarry 1.20's
  `.caltrash/b/<id>/`); `run flush` is the only verb that consumes a
  queue rather than a target list, and an empty queue is exit 0.
- **`run` accepts `--db` after the subcommand** (argparse SUPPRESS so
  the pre-`run` form still wins); the facility-run doc has been
  suggesting that shape all along.

## Programmer-facing contract notes (3.38.0 onward, Phase 19 B)

- **The audit-depth classes host their logic deliberately.** B.3
  (author-sort sanity), B.5 (cover aspect bands), and B.6 (FTS
  coverage rows) were routed "to cquarry" by the deep dive, but
  cquarry never boxed them; per the lane decision they are implemented
  locally (validate_metadata check, scripts/audit_cover_aspect.py,
  modes/fts.py staleness helper reused by modes/audit.py) and the
  cquarry-predicate promotion remains a recorded future option. Do not
  assume a `find_bad_author_sorts`/`find_distorted_covers` predicate
  exists.
- **audit_isbns' year_mismatch is advisory and additive:** it rides
  the per-result records and the exit-1 findings contract but never
  alters the ISBN verdicts. The acceptable multi-author author_sort
  shape is the `" & "` join of per-author sorts in book order
  (Calibre's own form).
- **check_pdf's new findings (text_layer_partial, low_dpi) are
  advisory:** the structural total (header, qpdf_errors) and the
  exit contract run.py's seam honors are unchanged, so phase-1
  manifests keep their shape.

## Programmer-facing contract notes (3.37.0 onward, Phase 19 A)

- **`--restrict` is a scoping view, not per-mode filters.**
  `src/cquarry_cli/restrict.py` holds `RestrictedView`, a `CalibreDB`
  subclass built over an already-open connection (`__dict__` copy) whose
  collection methods filter to the resolved id set. Analytics,
  integrity predicates, and the series rollup run unchanged over the
  view, so cquarry still derives everything; the frontend only scopes
  inputs. The two SQL-level aggregations (`get_entities`,
  `get_format_stats`) are recounted from the scoped rows and merged
  with the real rows' secondary columns; `get_all_tags` derives from
  scoped rows (distinct on-book tags, a different semantic than the
  global tags table). `view.origin` is the unrestricted database: the
  tree audit's orphan classes need it because orphans are library
  shape, not restriction shape. The refusal gate (`restrict_refusal`)
  checks an explicit write-flag dest tuple that must keep step with
  `build_parser()`'s write/set groups; new write verbs must be added
  there. Resolution happens once in `cli.main` (parse failure exits 1,
  matching `--search`); write verbs, the run verbs, and `--book`/`--id`
  refuse the combination (exit 2; the run verbs in `dispatch_run`,
  see the 3.41.0 notes).
- **`--fts` route decision (recorded).** Content search goes through
  cquarry's `search_book_text`; coverage flows through cquarry's
  `get_text_extractions`; the sidecar's `dirtied_formats` queue is the
  one table cquarry 1.20 does not expose, so `modes/fts.py` reads it
  directly with a `db_uri_ro` connection, confined to that module.
  Promoting a staleness predicate to cquarry remains a future option.
  `TEXT_INDEX_FORMATS` is deliberately conservative (a format outside
  it is never "never indexed"); the real library has never built the
  sidecar, so the degrade path is the common case here.
- **The tree audit is CQ-native by decision.** `modes/treeaudit.py`
  walks the library tree read-only (upstream check_library's CHECKS is
  the class checklist, not a subprocess to run; this package carries no
  calibredb). Whitelists: `metadata.opf`, any `*.opf` (legacy
  per-book metadata), `cover.jpg/jpeg/png` (extra only when
  `has_cover` is false), `data/`; name comparison is case-insensitive;
  the known-extension set mirrors upstream `BOOK_EXTENSIONS`. Tolerate
  `failed_folder` rows in unreadable dirs instead of letting the walk
  die.
- **`--analytics reading` is read-only by charter** (the
  NON-NEGOTIABLES `#reading_status` ban is untouched; an mtime-pinned
  test proves it). The funnel renders in the column's configured enum
  order. NOTE for searching enum columns: prefer the exact form
  (`#reading_status:=Read`) -- the contains form honestly substring-
  matches every value containing the word (in this library "To Read",
  "Reading", and "Read" all contain "read", so the contains form
  matches the whole library). The 3.37-era note calling this a cquarry
  engine issue was a MISDIAGNOSIS, retracted 2026-09-12 after
  instrumented comparison with upstream's CONTAINS_MATCH
  (calibre/db/search.py: `query in t`): cquarry is faithful.
- **`@Name` user-category resolution was skipped by its own gate:**
  the real library's preferences carry zero user categories (read-only
  peek, 2026-09-12). If categories ever appear, the right home is the
  cquarry search engine, not this frontend.

## Programmer-facing contract notes (3.35.0 onward)

- **The filename-stamp convention is "Author - Title" (decided, not
  open).** `_FILENAME_STAMP` is the seed parser and `_drive_stamp` the
  writer; the observed corpus (libgen.li names) confirms the direction.
  Calibre's filename fallback reads the OPPOSITE order and stamp_pdf's
  `_derive_from_filename` preview deliberately mirrors Calibre (it
  previews what an unstamped import would guess); do not "align" either
  to run.py's reading.
- **`run phase1` seeds `provenance`.** `run._provenance_from_filename`
  maps the filename's site markers onto the #source vocabulary
  (Anna's Archive trailer -> "Anna's Archive"; z-library.sk/1lib.sk ->
  "Z-Lib", the renamed enum value of the 2026-09-12/13 ruling; libgen.* ->
  "Library Genesis"; no marker -> None). The value is sealed:
  `manifest._seal_payload` binds provenance alongside stamps and lossy
  flags, so a post-sign provenance edit fails every load until
  re-signing. Phase 2's cc6 stamping is unchanged (it always consumed
  `entry["provenance"]`; it was the phase-1 half that was dead).
- **check_pdf's qpdf class reads the exit code alone** (qpdf's
  documented contract: 0 clean, 3 warnings, 2 errors). qpdf writes
  warnings to stderr; never reintroduce a stdout marker gate, and never
  count `qpdf_warnings` findings in the structural total.
- **`--audit` renders conversion overrides (3.36.0).** The
  `conversion_override` rows and the summary block consume cquarry's
  `get_conversion_profiles` (the predicate's library home; never
  re-derive it inline), while `scripts/audit_conversion_overrides.py`
  remains the standalone, pipeable form (exit 1 on findings). The mode
  keeps `--audit`'s exit-0 reporting contract.

## Programmer-facing contract notes (3.33.0 onward)

- **The single-verb path batches.** `run_write` wraps every action in
  `wdb.batch()`, so an interrupt mid-verb cannot commit a torn edit (the
  guarantee used to differ between single and batched paths).
- **`--commit-per-book` is real.** Each book is its own outermost batch;
  a failing book rolls back alone, its result entries read
  `status: "rolled_back"` with `book_committed: false`, and the pass
  continues. Exit 0 only when every book committed.
- **Empty-string flag values are refused (exit 2)** by
  `setwrite._reject_empty`; `_has_verbs` counts value-bearing flags by
  presence (never truthiness), so the refusal message is what the user
  sees. The store_true `--batch-clear-*` flags still count by truthiness.
- **`writeops.FORBIDDEN_COLUMNS` is the one banned-columns tuple.** The
  builders (`action_set_column`/`action_clear_column`/
  `action_add_column_value`) refuse it at builder time; set mode imports
  the same tuple; run.py's answer-file gate checks it too.
- **The `--batch-clear-rating` manifest gate validates.** The
  `--from-manifest` file must load through `cquarry_cli.manifest`
  (structure + seal) and the targets are exactly its imported ids; a
  plain id file is refused.
- **Read-only means read-only for dry runs.** `--remove-book`'s dry run
  (CLI and TUI) goes through a `mode=ro` connection, never
  WritableCalibreDB. Set-write backups are timestamped, so a second run
  never destroys the first restore point.
- **Run-verb rails:** phase 1's quarantine moves only audit_drm's
  `is_problem` set (DRM, ERROR) and only under `--quarantine`; the
  PDF battery runs the recursive inventory and honors check_pdf's exit
  codes; phase 2 saves the resume record before the download segment,
  takes timestamped sqlite-API backups, defaults `#audience` to
  `DEFAULT_AUDIENCE` when the flag is absent, and defers downloads if
  Calibre opens after the commit (no calibredb anywhere: downloaded OPFs
  apply via `run._apply_opf`); phase 3 enforces the closed-Calibre guard
  and the banned answer-file fields, and mechanical-pass trouble
  (bindery/reconcile rc 2) fails the verb and lands in the batch record.

## Programmer-facing contract notes (3.32.0 onward)

- **The manifest signature is an HMAC seal, not a boolean.** `manifest.sign()`
  seals the approved set, the per-file stamps, provenance, and lossy
  flags, and the decisions list (HMAC-SHA256 over canonical JSON; the key
  is a schema
  constant, so the seal is tamper-EVIDENCE, not secret authentication).
  `validate()` checks the seal by default; `check_seal=False` exists for
  exactly one caller, the `run sign` verb, so a deliberate post-sign edit
  can be re-approved instead of dead-ending. `save()` re-seals signed
  manifests (the writer owns its state; phase 2's appends stay verifiable
  for phase 3). `approve()` refuses any file whose verdict is not
  `approved_for_import`. Do not hand-set `signed`; sign via
  `cquarry run sign --manifest FILE`.
- **All read-mode file output goes through `src/cquarry_cli/output.py`.**
  `open_output()` refuses the database path and its `-wal`/`-shm`/`-journal`
  sidecars and stages through temp + `os.replace`;
  `ensure_output_dir()` additionally refuses the library root for directory
  exporters (exportlt sweeps stale csv files, and none of that may land
  inside the library). Never `open(path, "w")` a user-supplied output path
  in a mode; the refusal surfaces as `OutputRefusedError`, mapped to exit 2
  in `cli.main()`.
- **Run-verb seam contracts are pinned by tests.** `_screen_duplicates`
  returns the set of hit paths: screen_duplicate's JSON report is a bare
  list holding every screened file, and only records with `library_hits` or
  `batch_duplicates` count; run.py pre-filters the inventory with
  `_SCREEN_EXTS` (keep in step with screen_duplicate's `EBOOK_EXTENSIONS`).
  `_bindery_phase1` passes `--json FILE` (a temp report read back) and
  honors bindery's exit contract (0 clean, 2 trouble found with report, 1
  invocation problem without; anything else, or a missing report on 0/2, is
  a hard error). If an instrument's shape changes, its seam test fails
  first; fix the seam and the test together.
- **The TUI probe-opens the database every menu iteration** (`_db_opens`,
  which relies on CalibreDB's constructor running `SELECT 1 FROM books`).
  Change Database requires a real open before `set_db_path`, and a
  `sqlite3.Error` mid-session degrades to the re-prompt. Keep the
  construction inside those boundaries.

## Programmer-facing contract notes (3.24.0 onward)

- **Detail/audit/analytics modes render; cquarry derives.** `--book` is a renderer over cquarry 1.8's `get_book_dossier()` (batch forms compose it in a loop; `--book --untagged` sources ids from `cquarry.integrity.find_untagged`); `--audit`'s per-book predicates come from `cquarry.integrity`; `--analytics`/`--stats` consume `cquarry.analytics`. Do not re-derive a predicate or a stat inline in this repo: promote it to cquarry (the frontend-only split, now enforced by usage). The one deliberate exception: `--audit`'s duplicate grouping stays inline because the CSV joins ids in scan order and `find_duplicate_books()` sorts numerically.
- **`--analytics genres` is a pure renderer over cquarry >= 1.12's `analytics.genre_distribution()`.** That function owns the rollup semantics (genre = first dot-path segment; a book counts once per node even when its tags share an ancestor; shares are fractions of the whole library, so multi-root books push the sum over 1.0; `"untagged"` last). The renderer slices to `--genre-depth N` (default 1 = roots only; deeper levels indent under their parents with the last path segment as the label) and does formatting only: %, bars, the sums-over-100% caveat. Every rendered level stays a share of the whole library, not of its parent.
- **Set mode (Phase 16, `src/cquarry_cli/setwrite.py`)**: one target source (`--ids`, `--from-search`, `--from-untagged`, `--from-manifest`; hand-supplied ids are validated read-only and unknown ids abort exit 2 before anything opens writable) feeds id-less `--batch-*` verbs. `dispatch_set_write` runs BEFORE `dispatch_write` in `cli.py` so a single-book/set combination is refused before anything executes. Dry-run by default; `--apply` demands a closed Calibre (`pgrep ^calibre` guard, the `fetch_library_codes.py` precedent) and a `--backup-dir` outside the library directory (the `stamp_pdf.py` precedent), then ONE `batch()` transaction; any per-(book, verb) failure rolls the whole pass back (exit 1, `committed: false`). `--batch-clear-rating` is manifest-only, mechanically enforced; column verbs refuse `#reading_status`/`status`/`date_read`; there is deliberately no `--batch-remove-book` and no set-mode rating SET. Verb actions reuse the writeops action builders quieted; new set verbs should do the same rather than opening connections inline.

## Programmer-facing contract notes (cquarry >= 1.7)
- `db.get_all_books()` rows expose `authors`, `tags`, `languages`, and `formats` as native `list[str]`. Never `.split(",")` them; comma-containing author/tag names are preserved by the link-table hydration. `normalize_author_display()` accepts both the legacy joined string and the list form.
- Every book row also carries `size` (total `data.uncompressed_size` bytes, may be None) and, since cquarry >= 1.3/1.4, `pages` (native `books_pages_link`), `author_sorts`, and `author_links`.
- `search()` raises `ParseException` for unknown virtual libraries or saved searches; only `resolve_vl()` / `resolve_saved_search()` raise `ValueError` (with an available-names message).
- Raw comments payloads are HTML; run them through `cquarry.helpers.strip_html()` before terminal output.
- **Write verbs** (`--set-*`, `--add-tag`, `--remove-tag`, `--clear-*`, `--remove-book`) are opt-in and funnel through `run_write()` in `src/cquarry_cli/writeops.py`, dispatched by `cli.py` for flags and called directly by `tui.py` for menu flows; it owns the WritableCalibreDB lifecycle and the error-to-exit-code mapping (argument problems exit 2, lock/write errors exit 1). Action builders return `(exit_code, status)` tuples, status `"applied"` or `"already-so"` from cquarry's `changed` returns, and the batch summary reports real outcomes instead of a blanket ok. Read modes never import `cquarry.write` or `writeops`; keep it that way.
- **Dependency policy.** `cquarry` and `vir-tui` ride PyPI floors (see `pyproject.toml`; bump a floor deliberately when adopting new features of that library), never git deps, and `uv.lock` stays out of the repo so installs resolve the floors fresh. CI pre-installs cquarry from git `@main` so main is tested against the library's head.

## cquarry adoption notes before 3.0

What each cquarry floor from 1.12 to 2.18 changed here, newest first. They
moved from `spec.md` in 5.26.0.

- **2.17.0-2.18.0** (issues #282/#283): `list_books()` text sort keys fold case/accent and sort blank builtin values last (ordering changes for mixed-case libraries; `picker.py`/`modes/export.py`/`restrict.py` ride it); `tag_rollup_ids()`/`tags_to_tree()` keep empty-level values as one opaque node; `genre_distribution()` returns `GenreDistribution` (`.untagged`/`.total`, the library's tags separator, no literal-`untagged` overwrite; 2.17.2 with the rest of cquarry's audit sweep) and this frontend renders all of it; `detect_series_gap_runs()` gives the compact missing-index runs this frontend now displays (2.17.2; the list form stays capped); `strip_html()` keeps literal `<` text (2.17.2; the BibTeX writer escapes the angle brackets); `restore_database()` scans at every depth and skips sidecars whose OPF Calibre id disagrees with the folder suffix; `backup_to()` gained `leash=` and raises under a held lock; the export planner resolves any `#` reference; `annotation_search_count()` takes the row search's scope keywords (2.18.0; the restricted view's count override); trash verbs refuse symlinked roots and restore skips unresolvable files.
- **2.15.0**: the opt-in notes sidecar writer (`cquarry.writenotes`, issue #113 seam 3; the 4.21.0 record). **2.16.0**: `WritableCalibreDB.book_dir_path`, shipped unconsumed here (the 4.21.0 record). The annotations surfaces the 4.22.0 wave renders predate this window (1.31.0's portable annotations FTS search and read-only entity notes).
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
- **1.34.0**: transactional book-path repair through `WritableCalibreDB.update_path`.
- **1.33.0**: gated replacement of verified files through `WritableCalibreDB.replace_format_file`.
- **1.32.0**: issue #35 deepening completion and #36 mixin decomposition (CalibreQuarry #111). Composite custom columns wire into `custom_locations()` and evaluate lazily per book for `#label:query` and bare-term `all:` sweeps; `WritableCalibreDB.add_book(..., apply_defaults=True)` honors `preferences.new_book_tags` and editable non-composite custom-column `display.default_value` (phase 2's immediate `clear_tags` clears auto-applied tags while non-tag defaults land before `#source`/`#audience`); `_ascii_filename` applies NFKD diacritic decomposition before ASCII encoding (`Le Carré` becomes `Le Carre`); `helpers.title_sort()` uses Calibre's per-language article table and library preferences on read and write; author-like custom columns (`display.is_names`) split on `&` and compute author-sort keys; `get_annotations(..., sort_by_cfi=False)` and `export_annotations_markdown()` add reading-order CFI sorting and Markdown export; `get_categories()` gains `sort='name'|'popularity'|'rating'` and hierarchy-aware `.` -> `\t` sorting; and `db.py`/`write.py` decompose into private mixins with unchanged public imports. Pinned by `TestCquarry132Seam` (version-gated at 1.32.0).
- **1.29.6-1.31.0**: the 2026-12-01 six-release day (#107 named 1.29.7; the wave continued through 1.31.0 the same day and the bump adopts the day's head). Search fidelity (1.29.6, cquarry #30/#32/#33): quoted operands bind to their match-kind/relational/count operator prefixes keeping the operator (`title:~"Foo Bar"`, `tags:=."Sci Fi"`, `pubdate:>"2020-01-01"` parse as single queries), integer locations compare as exact Python ints (`id:=9007199254740993` no longer matches the adjacent id above 2^53), absolute date overflow raises `ParseException`, and empty stored VL/saved-search expressions follow upstream's shapes; pinned by `TestQuotedOperatorSearch` (version-gated at 1.29.6). Batch commit integrity (1.29.7, cquarry #24/#28): a rejected outer `batch()` commit compensates like a failed pass (rollback + queue drop + directory compensation, no stranded format files, no dead pass publishable through the writer exit) and a savepoint rollback discards its setter's queued fs ops; the named impact was this repo's phase-2 import, and the regression contract is the existing phase-2 suite. Write-side file safety (1.29.8): the relayout preserves a same-stem occupant beside the book instead of deleting it, a same-size `set_format` still queues the FTS/pages/OPF follow-ups (the polish/flush class named verbatim in its notes; the identical-row `False` return keeps its meaning), and bulk imports build their duplicate-candidate map once per writer. Read parity and the snapshot raw-fallback removal (1.29.9): highlights read their real `highlighted_text` key, custom highlight styles survive, `book_storage` caps at upstream's code-unit arithmetic, the bare-term sweep reaches every custom column, and a lock past the snapshot leash raises an actionable `OperationalError` instead of serving a mixed uncommitted copy. The scale wave (1.30.0): integrity's N+1 queries gone, search regex compile-once with the ASCII fold fast path, `color()` honors `NO_COLOR`, series-gap and facet-count bounds. The deepening wave (1.31.0): `refresh_format_sizes`/`has_format` (the size sync lives on the write module per the read-only constraint), portable annotations FTS search, read-only entity notes over the `.calnotes/notes.db` sidecar, the restricted `conversion_options_payload` unpickler, `__class__`-tagged preference revival, VL-scoped renames, the housekeeping trio (`tags_older_than`, `find_identical_books`, `get_plugin_data_for_book`), and the minimal read-only composite evaluator (spec §7's blanket GPM decline moved to a SCOPED commitment upstream). The stored-size repair here consumes 1.29.8's `set_format` semantics (#102 part 3, `TestRefreshFormatSizeAction`).
- **1.29.5**: the read/write/batch fix wave from cquarry's own issue-sweep audit (#16-#23, the #52/#49/#42/#35/#14 precedent), adopted as one floor jump because none of the three releases required code here. Read side (1.29.3): piped-stored comma authors answer on every read surface (`authors:="Last, First"` search, `get_categories` nodes, facet counts, link-map keys, `find_candidate_duplicates`, `get_entity_book_ids`, `precedent_tags`) while the hydrated rows stay raw piped, so existing `unpipe_author` display sites are unaffected; derived `#<series>_index` cache fixes (a real `<label>_index` column no longer gets clobbered, and index searches stop re-running a full-table JOIN per book); three N+1 loops removed (`get_custom_columns` cached, comments bulk-loaded; `get_book(include_comments=True)` and `get_book_dossier` comment reads stay lazy per book); and `get_all_link_maps_for_book` returns per-value links (the one observable return-shape change, zero call sites here, recorded for completeness). Write side (1.29.4): trash restores stop promoting editors/translators to authors (namespaced `opf:role` now parsed); entity resolution is exact-spelling first (no more `IntegrityError` on tables holding legacy case-variant rows); author re-cases store the piped create shape. Batch semantics (1.29.5 proper): one causal-ordered FIFO queue for deferred filesystem work (covers no longer land in ghost directories; trashed books no longer strand on disk) and per-setter SAVEPOINTs inside `batch()` -- a caught setter failure commits nothing partial while the rest of the pass still commits. The adoption here is the floor plus the pins (`TestPipedAuthorReadSurfaces`, version-gated: the quoted `authors:=` search shape, the raw-piped hydration the `unpipe_author` display sites ride, and the `precedent_tags` call the run tier makes through its own wrapper answering on both spellings).
- **1.29.2**: three audit-wave fixes the write wrappers consume (the #52/#49/#42/#35/#14 precedent): `set_series`/`set_publisher` clear on an empty or whitespace-only name (the series row prunes and `series_index` resets to 1.0) instead of INSERTing a ghost entity row -- the flag help already documented `"" clears`, so documented intent became truth -- with the same NBSP-preserving `single_text` collapse the custom-column writers have had since 1.26.2/1.28.1; format writes flip `books_pages_link.needs_scan` BEFORE the FTS-sidecar gate, so a library without `full-text-search.db` still gets the pages rescan on every format add/change (`remove_format`'s unconditional-rescan shape); and `get_entity_book_ids("publishers", ...)` returns real ids (no CQ call site; recorded for completeness). The adoption here is the floor plus the pin (`TestSetSeriesPublisherEmptyNameClears`, version-gated at the writeops pass-through seam).
- **1.29.1**: the author_sort flip assembly matches upstream verbatim (cquarry issue #11, this repo's own live report: the 1.26 port comma-joined every flipped token, so the phase-2 import stored `Kemp, Paul, S.` where Calibre writes `Kemp, Paul S.`, and suffixes landed as `Egremont, Carlton, III`; two-token names never diverged, which is why the suite and the live library missed it). Every phase-2 import creating a three-or-more-token author through `add_book`/`set_authors` gets Calibre-shaped row sorts and book-level `author_sort` from 1.29.1 on; the adoption here is the floor plus the pin (`TestImportAuthorSortFlipParity`: the Kemp shape and the trailing-suffix shape at the seam the verb rides, both `authors.sort` and the book's `author_sort` asserted together). Rows written by 1.26-1.29.0 keep the broken sorts (author-row reuse stores the row's sort verbatim by design); the repair is one `set_author_sort_name(display_name, proper_sort)` call per affected row.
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
