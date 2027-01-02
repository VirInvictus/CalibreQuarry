# CalibreQuarry programmer contracts

Start with [AGENTS.md](../AGENTS.md) for the rules required in every session. This reference keeps the detailed contracts and recorded decisions. Paths mentioned in the notes are relative to the repository root.

## Current programmer contracts

These cover the 5.x releases. [The archive](contract-notes.md) holds the 3.24
to 4.31 contracts, which still apply unless a newer note replaces them.

- **Acquisition checks (5.35.3, #587, #597, #609, #619, #622).** Phase 1
  records suffix-labeled ISBNs only if their check digit is valid. Status
  reports the imported catalogue's ISBN separately from decisions about
  other identifiers. The checkpoint predicate accepts only Bindery's
  explicitly advisory exit 2. Phase 2 validates the backup destination
  upfront and copies the database only before a write. Reconcile captures
  detail for its target books without narrowing the catalogue snapshot.
  It permits page-cache changes only when the old and new format sizes
  match the verified file versions and the page cache keeps its contents
  with `needs_scan` set. Recovery verifies the same transition.
- **Plugin source and conversion formats (5.35.2, #596, #603).** Plugin
  entry points and Python modules imported under their package compile
  source even when cache files exist. Keep the package finder available
  for imports inside verb handlers. Cache files are still outside the
  approval digest. Validate the conversion target before resolving IDs
  or building the destination path.
- **Printed ISBNs (5.35.0, #578).** Phase 1 records what `printed_isbns()` finds
  in `checks.printed_isbns`, which the seal covers. `[]` means the file prints
  none; no key means it couldn't be told. It never fills `stamps.isbn` or blocks
  signing, since the number can belong to another edition. On 35 EPUBs and 15 PDFs
  the scan took 4s in total.
- **Dialling (5.34.1, #577).** The guarded connections replace only
  `http.client`'s `_create_connection`, so the stdlib still opens proxy tunnels
  and checks certificates. All addresses are checked before the first is tried.
  Through a proxy the connection goes to the proxy, so `_may_dial_internal()`
  checks the site's name instead. The proxy does its own lookup, so a name that
  changes its answer in between isn't caught there.
- **`run merge` (5.34.0, #580).** cquarry's `merge_books(metadata=False)` moves
  the formats, extra files, highlights and bookmarks. Never pass
  `metadata=True`: it also fills custom columns, the protected ones included.
  `--merge-missing` runs after it, in the same batch. The preview uses
  `planning_writer()`, so Calibre may stay open. A format whose file is missing
  always stops the merge, even with `--drop-uncarried`. `incomplete` means the
  commit landed and a later file move failed, so nothing was rolled back. When
  another book uses the duplicate's folder, cquarry 3.21.1 refuses and lists no
  formats, so `plan_merge()` doesn't call them missing (5.35.1, #585).
- **Entity renames (5.33.0, #579).** `action_rename_entity()` always passes
  `split_multi`, because cquarry 3.19.0 changed its default. The CLI and the
  menu split, as Calibre does. `PlanGate.plan_rename_entity()` stays literal
  unless asked, because existing plugins rely on that.
- **Mouse in the picker (5.32.0, #571).** `pick_books()` builds its `HitMap` in
  the draw loop, next to each row and hint. A click on a hint becomes that
  hint's key, so the key handling stays in one place.
- **`run cover-duplicates` (5.32.0, #564).** It compares every cover even when
  `--ids` or `--search` is given, because a wrong cover can come from any book;
  only the report is narrowed. Volumes of one series are `needs-eyes`. A cover
  with a file size of its own is never read. A cover that can't be read exits 1,
  so a partial check doesn't look clean.
- **One listing for `--health` (5.31.2, #538).** `show_health()` makes one
  `LibraryListing` and hands it to `tree_audit()` and `check_library_disk()`. Its
  entries are sorted, so `--audit` doesn't use it and keeps its row order. Read
  folders in `tree_audit()` through `_entries()`, which handles the names a
  listing refuses.
- **Https fetches (5.31.1, #563).** `tests/test_https_fetch.py` runs
  `open_http()` against a TLS server on localhost, whose throwaway key is in
  `tests/localhost-test.pem`. Test a change to `httpfetch.py` there: a mocked
  `open_http()` can't show that the connection works.
- **Stored sizes (5.31.1, #572).** `get_formats()` returns `size_bytes` as stored,
  which can be text. Read it through `restrict.stored_size()` before doing
  arithmetic, ordering or formatting. `get_book()` needs cquarry 3.18.0 to
  survive the same value.
- **Tool checks (5.30.0, #526).** `toolcheck.TOOLS` names every program the code
  starts, and a test compares it with the calls. A probe is `ok` only with the
  expected exit code and a version. The DjVuLibre tools have no version option,
  so their help's exit code and banner are matched instead.
- **Completions (5.30.0, #525).** The three scripts share one table and one awk
  program; only the last lines differ. Keep the awk to POSIX. `--check` and
  `--help` take fixed values that argparse doesn't know, so `_values()` adds them.
- **`--quiet` on read modes (5.29.0, #539).** A mode takes `quiet` and drops
  headings, totals, tips and empty notices; rows that were asked for stay.
  `plan_epub_split()` prints the plan's path alone, and a refusal goes to stderr.
- **Hashing for grades (5.29.0, #538).** `show_epub_quality()` hashes a file only
  to look a grade up or to store one. The row keeps its `epub_sha256` key, as
  null. Paths come from one `get_formats_bulk()` call.
- **Book ids (5.28.3, #540).** Every flag reads them through `targets.py`:
  `parse_number()` for one, `parse_id_text()` for a list in a text, and
  `parse_ids()` where `-` means standard input. An id is digits, 1 or higher,
  and a repeated one counts once. The callers only choose the message.
- **Notes rails (5.28.3, #540).** `run_notes_write()` calls
  `guards.preflight_write_rails(make_backup_now=False)`, because the engine takes
  its own snapshot.
- **Flags that stay (5.28.3, #541).** `reconcile --force` does nothing and
  `--wings --counts` repeats `--vl-sort sidebar`. Removing either breaks scripts,
  so they wait for a major version.
- **Plugin selectors (5.26.3, #533).** `plugin remove`, `update` and `run` refuse
  two selectors at once with exit 2, before the registry loads. A new selector
  pair needs the same check at the top of its `cmd_*` function.
- **The batch-2 robustness ring (5.26.2, #521-#523, #527, #531-#532, #534-#536,
  #542).** `run versions --output` is a real flag in both formats and the
  dispatch tests identity, so a blank value reaches its own validator. The
  preservation-ledger probe requires receipt-structured JSON (an `event_id`
  plus an outcome/action/library key), so a config dump or a `{}`-bearing
  text file refuses. `--epub-quality` degrades unreadable cache and EPUB
  files to report rows and refuses negative windows before any sweep.
  Unknown XML encodings in container and package documents surface as
  `EpubInspectionError`, never a bare LookupError. `--template` and
  `--summarize` unpipe stored author spellings; `--summarize` conflicts on
  `--limit 0` (checked by identity: 0 == False) and treats NaN as missing.
  Manifest, seal and evidence writers refuse surrogate-escaped text through
  `acquisition.encodable` (ValueError, an `EVIDENCE_ERRORS` member), and
  phase 1 refuses such names before any work. `_RenameTag` canonicalizes
  its label at bind and the spec tuples refresh from the verbs, so every
  report shows the library's spelling; a separator-only template rendering
  refuses instead of clearing. `--batch-set-custom-series-index` normalizes
  its label once. Destination-IP discipline (#535): redirects and
  og:image hops refuse loopback/link-local/unspecified/multicast targets
  unless the chain started at an internal literal; `httpfetch.internal_literal`
  judges the origin from the URL's own spelling, adding no DNS. TestDiffs
  isolates its terminal and NO_COLOR state (#542).
- **Data-safety refusals (5.26.1, #528-#530).** `run status --output` refuses
  any target whose resolved path has an ancestor directory holding a
  `metadata.db`: the staged view discovers no library, so the
  database-sidecar guard alone had nothing to compare against. `audit drm`
  in library mode refuses a catalogue row before reading it when
  `is_safe_book_path`/`is_safe_file_name` fail, the format is unusable, or
  the joined path's realpath leaves the library; refusing rows are ERROR
  verdicts, and the display path is joined from the raw spellings so NULL
  columns surface as rows, never as a crash. `run merge` refuses a keeper
  whose catalogued path is unsafe (`_keeper_directory`, at the plan through
  the `ValueError` door); the
  refusal names the STORED spelling, because cquarry's reader blanks an
  escaping path to `""` at hydration. `remove_book` failures are a failed
  merge with exit 1, and an abort rewrites its earlier move rows to
  `rolled_back` to match what the rollback actually left.
- **`run merge --merge-missing` (5.26.0, #511).** `plan_metadata()` decides
  everything and the apply step only runs its answer, so the plan can't promise
  something else. Ratings and custom columns are listed under `not_copied` and
  never written; that is what keeps the protected columns out. Without the flag
  the plan has no `metadata` key.
- **Templates that write (5.26.0, #512).** `setwrite._FromTemplate` reads every
  value before the writer opens, so verbs in one pass don't see each other's
  changes. A book lacking a named value is skipped, never given half a value.
  `_RenameTag` takes the library's own spelling of the new tag, because adding
  another spelling changes every book that has it.
- **`--summarize` (5.26.0, #513).** `summarize_field()` compares lists whole and
  counts them by item. `False` and `0` are values, not gaps.
- **`plan_create_book` (5.26.0, #510).** The new id is unknown until the write
  runs, so anything else the book needs must be an argument of the plan.
- **Reading an EPUB's package (5.25.0, #508).** Read-only code calls
  `epub_archive.read_package()`, which takes the first declared package and
  bounds every read. Code that goes on to write calls `package_member()`, which
  refuses an ambiguous book. Both raise only `EpubInspectionError` for bad
  content. Resolve an href with `member_name()`.
- **Hashing (5.25.0, #508).** `streams.py` holds the only chunked read loop.
  Every tier may import it, so it must never import another module of ours.
- **JSON from the run verbs (5.25.0, #508; 5.28.3, #540).** Print it with
  `db_ops_common.emit_verb_json()`. Three keep their own shape: the set verbs'
  one-line report, `plugin list` with sorted keys, and the intake commands.
- **Test fixtures (5.25.0, #507).** `tests/_fixtures.SCHEMA` is read from
  `create_library()`. It leaves out four triggers that need the engine's SQL
  functions. Don't create a Calibre table in a test: it already exists.
- **Read and write modules (5.25.0, #507).** `tests/test_suite_hygiene.py`
  works out the write modules from the imports (5.28.2, #537). A module that
  writes files without the engine's write modules goes in `_WRITE_ROOTS`.
- **`run versions` output (5.25.0, #506).** `_summary` lines say what an action
  did and `--quiet` drops them. `_lines` hold what was asked for.
- **Dry plans that need a writer (5.24.2, #501).** Use `backups.planning_writer()`.
  It opens a copy of the database and keeps the library's path, so the engine
  still checks the real folders.
- **The end of a receipt (5.24.2, #501).** `acquisition.last_catalogue()` gives the
  digest an import receipt ends at. A batch may skip curation and Bindery, so
  the history can be empty.
- **Identifiers from the database (5.24.2, #502).** `epubdates._fold_ident()` is
  for library values, `_norm_ident()` for text from an OPF. Only the second one
  decodes entities.
- **Preservation stores (5.24.1, #496).** The engine's store appends to any file
  it is given. A verb with `--preservation-store` calls `preserve.refuse_store()`
  before it does anything, and `emit_receipt()` checks again.
- **Restoration receipts (5.24.1, #492).** `recover_interrupted()` reports every
  settled journal as `recovered`. Which bytes survived is known only from the
  verdict `interrupted_transactions()` gave before that, so `run recover` keeps
  those verdicts and passes them on.
- **Plugin payloads (5.24.1, #499).** Only `.pyc` and `.pyo` files directly in a
  `__pycache__` folder, and `.git` internals, stay out of `payload_hash()`.
- **`--relations` (5.24.0, #388).** It only reads. A missing `.calrelations`
  sidecar is an answer (`absent`), not an error, and no claim in the catalogue
  doesn't mean the books are unrelated.
- **The EPUB quality cache (5.20.0 to 5.23.0, #374).** Reports are keyed by the
  file's SHA-256 only. Each keeps its `bindery_version`, and a grade from another
  version is marked, never regraded without `--epub-quality-refresh`, because a
  sweep takes about 0.75s a book (5.35.0, #575). The cache
  and `.cq-quality-work/` sit in the library folder but outside every book. A
  drafted plan is never overwritten, and this repo never approves or splits.
  Counts and the CSV cover the whole sweep; only the rows are paged.
- **The qualification tests (5.22.1, #391).** `tests/test_qualification.py` runs
  the installed commands, never this tree's code, so its subprocesses must not
  inherit `PYTHONPATH`. In CI it reports without blocking.
- **`run versions` (5.22.0, #389).** The folder always comes from
  `--versions-root`. The verb only reads the library, never deletes a version,
  and restores into an empty folder.
- **Automatic covers (5.31.0, #554).** Only the card calls
  `configure_images(auto=True)`. vir-tui decides from the environment and never
  queries the terminal. Import Pillow inside `_cover_png_bytes()`, so other
  commands don't load it, and check the size before decoding.
- **Covers on the card (5.19.0, #362).** The cover is text: vir-tui sends the
  image once and each output row ends in placeholder cells. Don't move the
  cursor. Never write one to an `--output` file.
- **Preservation receipts (5.16.0, #460).** `preserve.py` appends a receipt only
  after the work has committed. A receipt that can't be written prints an
  `ERROR` line and leaves the exit code alone.
- **Standard input as ids (5.15.0, #454).** `parse_ids()` reads it, so a verb
  resolves its targets once. The parser never reads it, because `main()` can
  parse the arguments twice. A door that asks questions refuses `--ids -`.
- **`--select` (5.15.0, #448).** `setreview.choose_books()` runs two previews:
  one for the questions, one for the books that were kept. Keep the second. It
  catches a re-spelled name that also changes a left-out book, and a library
  that changed while the user was reading.
- **Templates (5.15.0, #449).** `modes/template.py` parses with
  `string.Formatter` but never calls `format()` on a book. Every value is text
  before a width applies. Add a field to `FIELDS`, not to the parser.
- **`run config` (5.15.0, #451).** It must not call `find_db()` without a path:
  that saves the library it finds, and can ask for one.
- **`BUILTIN_FIELDS` (5.15.0, #451).** The engine has no public list of its
  fields. `modes/info.py` keeps one, and `tests/test_sweep_5150.py` fails when
  the engine gains a field or a row is wrong.
- **Choosing books (5.14.1, #453).** `targets.resolve_selection()` is the only
  code that turns `--search` and `--ids` into book ids. It lets a search that
  doesn't parse raise `ParseException`, which `run edit` reports as exit 1.
  `resolve_targets()` turns that into the usage error the other verbs give.
  `parse_ids()` reads any comma-separated id list.
- **The integrate split (5.14.1, #453).** Verb bodies live in
  `integrate_verbs/`. They read `WritableCalibreDB`, `normalize_epub`,
  `inspect_metadata_edit` and `_flush_read_back` as `integrate.<name>`, so a
  patch on `cquarry_cli.integrate.<name>` still works. Old names resolve through
  the module's `__getattr__`.
- **Interrupted writes (5.14.0, #459).** `cli.main()` turns an uncaught
  `RecoveryPendingError` into one line and exit 1, so a new write door needs
  no handler. A door that catches `Exception` for a failed row uses
  `guards.write_error()`, which keeps the command name whole.
- **`--quiet` on run verbs (5.14.0, #444).** Plans and summaries stay silent,
  JSON and requested data print, failed rows go to stderr. New verbs get a
  case in `tests/test_quiet.py`.
- **Text reports are buffered (5.13.3, #430).** `_text_to_file()` in
  `modes/virtual.py` writes `--output` after the report ran, and only when it
  succeeded or printed something. A mode that can refuse after opening its
  output must do the same: `open_output()` replaces the file on any normal
  return.
- **Skipped checks (5.13.3, #431).** Text for a check family goes through
  `run_audit()`'s `ran()`; an empty result isn't a clean one.
- **A failed stamp restores the original (5.13.2, #442).** Every `return False`
  after a write in `stamp_pdf._stamp_one()` first copies the backup back. Stamp
  maps are checked whole, check digits included, before the first tool runs.
- **Library paths (5.13.2, #432).** Never join `books.path` or `data.name` by
  hand. `get_formats_bulk()` drops rows that leave the library or run through a
  link, which is also what the engine's writes do.
- **Unset dates (5.13.2, #439).** Compare with `SENTINEL_DATE_PREFIXES`; there
  are two sentinels.
- **Plugin gate (5.13.2, #434).** `WriteGate.apply()` turns the actions into a
  list before looking at them. No backup folder is a `PermissionError`, a blank
  one a `ValueError`. `plugin verify` hashes the payload again after running it.
- **Report destinations (5.13.2, #441).** `validate_output_file(...,
  create_parent=False)` checks a destination without creating its folder, for
  commands that can still refuse their inputs.
- **Selectors (5.13.1, #433).** The engine reads a blank search as every book,
  so a run verb never passes one on. `targets.selector_problem()` holds the rule
  for `--search` and `--ids`: blank or combined is a usage error, before the
  library opens. Test selectors with `is not None`; truthiness turns an empty
  variable into no selector at all. The read mode `--search ''` keeps its
  documented meaning. The same goes for guards such as `--vl-expect` (#435).
- **Series numbers in edit plans (5.13.1, #427).** `set_series()` without an
  index resets the number. A plan that changes `series` but doesn't list
  `series_index` reads the stored number, passes it on, and checks it again
  under the write lock. The plan file's format doesn't change.
- **Scoped reads (5.13.0, #399).** `scoped.ScopedLibrary` composes a private
  `CalibreDB`; never make it inherit from, return or accept one, and never build
  it on `RestrictedView`, which narrows reports and isn't a boundary. Its whole
  surface is the `OPERATIONS` table plus `run()` and `close()`. A new field or
  operation needs an entry there, a limit, and a test with the out-of-scope
  sentinel in `tests/test_scoped.py`. Freshness is checked by file signature and
  SQLite's change counter before each read, and every refresh intersects with
  the original books. Only its owner constructs it: no flag, and no tool argument
  may name the library or the selector.
- **Operation descriptions (5.13.0, #402).** `operations.py` derives the command
  line entries from the parsers and dispatch tables; only the effects are
  written by hand, in `RUN_EFFECTS` and `INTAKE_EFFECTS`, and a new verb without
  one fails the tests. State the most a verb can do. Raise an operation's
  version when its meaning changes. `contract.py` refuses keywords it doesn't
  check, so extend the checker before using one in a schema.
- **Plugin operations (5.13.0, #404).** Descriptors come from the manifest and
  only for the payload that is installed or approved now. They describe and
  never authorize; don't dispatch plugin verbs for an agent from them.
  `Manifest.capabilities_of()` decides what a running verb gets, in `plugin run`
  and in probes.
- **Workflows in the TUI (5.12.0, #381, #382).** `tui_batches.py` and
  `tui_plugins.py` hold no workflow rules. State comes from `batch_status()` and
  `installed_plugins()`, and every step runs a `cquarry` command line through
  `tui_common.run_command()`, so the menu can't do what the CLI refuses. Never
  start a command there that asks questions itself: its prompts would be
  captured. Two things are done directly. `run_phases/review.py` settles
  manifest decisions; it always removes the signature, moves what it settled to
  the sealed `settled` list, and refuses an imported or changed manifest.
  Approving a plugin records exactly the payload that was checked.
  `manifest.open_decisions()` is the only rule for what blocks an import; phase
  2, `run status` and the review all use it. Plugin code that isn't approved in
  its present form, or that needs a newer host, is never loaded.
- **Verb declarations (5.12.0, #382).** `plugins/schema.py` owns the optional
  `[verbs.NAME]` tables. They are data: reading them never imports the plugin.
  An effect needs its capability. `argv()` checks the values and builds the
  command line, one `--flag=value` per value, so a value can't become a flag.
  Hosts before 5.12.0 ignore the tables.

- **Book card (5.11.0, #362).** `modes/card.py` is a view over
  `get_book_dossier()`, and `--book` stays the full record. A new optional field
  is one entry in `FIELDS`, off by default, plus a line in the example in
  `docs/book-card.md`, which a test compares. Descriptions go through
  `html_to_document()`; nothing else may turn stored HTML into styled text.
  Rows are measured before they are colored. The frame and cell-width helpers
  come from `style.py`, the only module that touches vir-tui's private names.
  Settings live in cquarry's `config.json`, and unknown ones are refused.
- **Batch status and resume (5.10.0, #379).** `run_phases/status.py` only
  reads, and keeps no state of its own: every verdict comes from the staging
  receipt, the manifest or the import receipt, checked against the files and the
  library. New stages need a record in one of those first.
  `run_phases/checkpoints.py` owns the evidence phase 3 stores per stage:
  `when`, `tools`, and `state_before`/`state`, one digest per book over its
  catalogue record and files. Reconcile rewrites what Bindery checked, so
  `current_books()` carries a result forward through later recorded stages. A
  version that can't be read never counts as unchanged. `running` in the receipt
  marks a mechanical stage that hasn't reported back. `--resume` may skip
  Bindery, so recovery finds the last entry with an `after` digest instead of
  assuming that Bindery ran last.
- **Curation plans (5.9.0, #378).** `run_phases/curation.py` checks
  `curation-plan/1` files and builds the actions; `_run_phase3` runs them in
  the same batch, with the same catalogue evidence, as answer files. The eight
  `run edit` fields go through `run_edit`'s checks and builder. A new field
  needs an entry in `_CATALOGUE`, or the evidence check rolls the batch back.
  Before the commit, `prepare()` saves the outgoing entry as `pending` in the
  receipt; `settle()` compares the catalogue digest on the next open and must
  run before `check_receipt()`, because a new cover changes the artifacts.
  Export, preview and apply all include tagged books: only recorded decisions
  say that a book was curated.
- **Staged intake (5.8.0, #377).** `intake/stage.py` owns the plan
  (`intake-plan/1`) and the receipt (`intake-receipt/1`). A receipt row's
  `original` never changes; `current` is what the staged copy should hold now.
  Any command that edits staged files must hold the receipt's `batch_lock`,
  call `Batch.require_exact()` first and `Batch.advance()` afterwards, or the
  next consumer refuses the batch. The digest in both files catches edits, not
  forgery. Copies are installed with `os.link`, so an existing name always
  wins. An interrupted step is recognized by comparing content, never by the
  receipt alone. Phase 1 stores each file's `origin` in the manifest; the seal
  covers it only when present, so older seals still verify.
- **Staged file writes (5.7.0, #386).** `stagedwrite.StagedWrite` is the only
  way an external metadata writer may touch a library format. It gives the
  writer a stand-in library (a catalogue snapshot, the wanted files and
  `cover.jpg`), so `calibredb` never opens the real one and Calibre's trash
  clock doesn't move. Pass a new writer to `embed()` or `edit()`; don't call it
  on a library path. `content_proof.prove()` raises `Unproven` when in doubt: a
  new format needs a comparison there before it leaves `held`. Installs are one
  batch per file, because an install is a file change that a later file's
  failure must not undo. `prove` allows cover changes and lists them, and
  `keep_better_cover` decides which cover wins. Calibre's EPUB writer exits 0
  without writing when `container.xml` has no namespace, so a zero exit is
  never treated as a write. `guards.RecoveryPendingError` re-exports
  cquarry.write's public `RecoveryPendingError` (the switch off the private
  name landed in 5.16.0).
- **PDF comparison (5.6.0, #380).** `intake/compare_pdf.compare()` is the one
  PDF preservation check; writers that need the proof call it and accept only
  the results in `PROVEN`. Structure decides: text and raster can turn a
  result into `changed`, never into `preserved`. Page entries it skips
  (`_PAGE_SKIPPED`) must appear in `limits`. Object digests number objects in
  the order the walk meets them, so cycles end and renumbering doesn't
  matter; a page met inside another object counts as its position. The tests
  run every case against stand-in tools and again against the real ones,
  because CI has no qpdf or poppler.
- **Floors and the structural marker ruling (5.5.0, #421-#423).** The
  cquarry floor is 3.0.0: `genre_distribution()` maps only real tag
  paths, so `show_genre_breakdown` no longer filters a synthetic
  `"untagged"` key and `TestGenreAdoption` pins the attribute-shaped
  output on both sides. `--fts-evidence` rides the engine's
  `search_text_evidence()`: the frontend owns the scope resolution
  (restricted-view ids, else the whole library), the `--fts-max-books`
  pre-check, and the report rendering, including the `books` map the
  engine's `to_dict()` payload does not carry. `_BINDERY_MIN_VERSION`
  is (1, 47, 0) since 5.27.0 (#543): the release line whose lossy
  vocabulary the public surface publishes (the 1.36.1 predecessor
  pinned the expanded opt-in repair set). `LOSSY_REPAIR_MARKERS` (the
  public name since 5.27.0) keeps its
  1-to-1 mirror of bindery's `LOSSY_FIX_MARKERS`:
  `inline_dead_font_faces_stripped` stays out (upstream classes it
  structural; only provably dead inline `@font-face` blocks strip),
  and `missing_file_hrefs_stripped` stays out too (reclassified
  structural upstream during the 1.47.x line). Every other repair key
  bindery may report is structural by the same rule. When bindery adds,
  reclassifies, or renames a marker, the tuple, the floor, and the
  phase-1 skill's vocabulary move in the same release -- that contract
  note is what keeps lane pre-authorizations from silently decaying
  (#543) -- and `test_lossy_marker_set_matches_bindery_when_importable` proves
  the parity wherever bindery imports.
- **Plan files for `run edit` (5.4.0, #373).** `run_editplan.py` shares
  `_validate` and `build_actions` with the editor, then adds stricter value
  checks the editor doesn't have. The dry run goes through
  `preview.preview_pass`, so an engine refusal shows up before `--apply`, and
  so do books reached by a changed spelling. The first action of the batch
  re-reads the baseline while the write lock is held. A plan without
  `original` has no baseline of its own, so `--apply` requires `--expect`.
  The error codes are part of the JSON contract and are listed in
  docs/library-maintenance.md; a test compares the two.
- **Virtual libraries (5.3.0, #369-#372).** `modes/virtual.py` reads through
  `inspect_definitions`, `analyze_membership` and `export_definitions`, always
  on the unrestricted database with the restricted ids as candidates, because
  the engine opens its own view of the connection. It passes
  `safe_regex=False` so a definition Calibre accepts isn't reported invalid.
  An incomplete analysis leaves partition counts null and exits 1; pairs over
  the limit are null, never a partial list. The legacy `--analytics overlap`
  report is unchanged.
- **Virtual-library writes (5.3.0, #371).** `vlwrite.VLChange` is the action
  for every `--vl-*` verb. Lifecycle, layout and import verbs plan and apply
  inside the same batch. `--vl-add` and `--vl-edit` use
  `virtual_library_add`, because a definition plan validates every stored
  definition and one broken library would block repairing another. Names the
  planner calls ambiguous (a quote at either end) also take the
  one-definition writer. The plan id is a hash of the change set, so an
  unrelated preference edit doesn't make a reviewed plan stale.
- **The read-mode contract in JSON help (5.2.0, #365).** `read_modes` comes
  from `cli.read_mode_contracts`, which reads `_READ_MODE_SPECS`,
  `_MODIFIER_RULES`, `restrict_refusal` and the attribute names each handler
  reads from `args`. A new mode or modifier appears there without a second
  edit. A handler must therefore read its flags as `args.<dest>`, or pass
  `args` to a helper in `cli.py`. A default report path belongs in the row's
  `default_output`. `tests/test_sweep_5200.py` compares the map with real
  dispatch and runs every command in `docs/automation.md`.
- **Seals, reviewed candidates, and evidence scans (5.1.0).** `run verify-seal`
  uses the same `manifest.validate` call that phase 2 loads through, so the
  two can't disagree; an unsigned manifest is a failure there. Phase 1
  records Bindery's `candidate_sha256` and version in `checks`, which the
  seal covers. Phase 2 compares the produced file's own hash and skips the
  summary and fix-breakdown comparison, which stays only for manifests made
  before 5.1.0. In the whole-archive evidence scan, a copyright notice or
  edition line counts only in a document of 8000 characters or fewer; an
  ISBN or LCCN counts at any length.
- **Stamps change metadata only (5.0.3).** After `ebook-meta` writes the staged
  EPUB, `epubdates.restore_resources` returns every member except the package
  document to its original bytes; members the writer added stay. Covers in
  library files still come from the database, so `embed_metadata` isn't
  covered by this rule. A failed PDF stamp restores its backup, except when
  only the read-back disagrees. `manifest.manifests_dir` is the one place that
  picks `.agents/manifests` or an existing `.claude/manifests`; the phase 3
  record goes beside it. An unpadded `ebook-meta` label ends a comment only
  when the comment's HTML elements are closed.
- **Blank arguments and one-document output (5.0.2).** Test a value flag for
  presence (`is not None`), never truthiness: `--restrict ""` and the
  `--batch-set-*` flags both skipped their refusals that way. Set-mode dates
  go through the engine's own ISO parse at the door. `run edit` runs its
  write rails twice: before the editor without a backup, then with one after
  the edits build. A verb with `--format json` prints one document per run.
  An unrun health check reads `null`; the `books` total isn't a finding and
  is always present.
- **Reconcile bookkeeping and recovery (5.0.1, #412).** `calibredb` stamps
  `last_expired_trash_at` at most hourly when it opens a library. Phase 3
  reads that clock before reconcile and allows one forward move, recorded
  as `calibre_bookkeeping`. The Bindery stage gets no allowance.
  `--recover-reconcile` anchors on the catalogue digest recorded after
  Bindery: reconcile's own backup must reproduce it. A recovered entry
  carries `recovered: true` and a null exit code, because the original
  exit was never recorded.
- **Acquisition evidence (5.0.0, #375, #376).** The v2 approval seals
  reviewed inputs and repair evidence. Import runs on private candidate
  files and records the committed book UUIDs and installed hashes in a
  separate receipt. Interrupted imports recover from a journal only when
  exact identities verify. Phase 3 checks the full scope, backs up the
  database and artifacts, and records catalogue and file changes for
  each mechanical pass. The seals detect drift in the local evidence.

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
  stays non-interactive); manifests are KEPT in `.agents/manifests/` as the durable
  machine-readable record.
- **The lossy classification record** (cited by tests/test_run.py): bindery's
  gate-accepted repairs are classed lossy via marker keys, first five
  (`stripped_pagination`, `stripped_broken_tags`, `stripped_watermarks`,
  `dropped_marker`, `stub_docs_dropped`) and later also
  `dead_font_faces_stripped`; `LOSSY_REPAIR_MARKERS` is the current list,
  public and published through `--help operations`'s
  `lossy-repair-markers` fact since 5.27.0, and each mirrored repair
  record names its markers with their class (#543).
  `_mirror_lossy` records the class per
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
