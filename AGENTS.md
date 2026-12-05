# AGENTS.md (CalibreQuarry)

Per-project guidance. Overrides the global file where they conflict.

## What this is
A CLI and TUI toolkit for Calibre users who treat their libraries as curated collections. It provides a purely terminal-driven interface for analyzing and exporting from Calibre databases.

**CLI surface contract:** this workspace's CLI machine-surface contract lives in `~/.gitrepos/CLAUDE.md` (Throughlines). The 2026-11-13 live audit's two named open follow-ups are closed as of 3.89.0: issue #57 (the compact overview wraps instead of truncating, one "also:" block, the exit legend on the surface) and issue #58 (`topic_details` in `--help json` carries the exit contracts and gate annotations; additive-only, `topics`/`groups` untouched).

## Standing contracts (the load-bearing digest)

The release-by-release contract notes live in `docs/contract-notes.md`
(3.93.x back to 3.24.0, verbatim, newest first). This section carries the
invariants that still bind; the archive carries the full narrative, the
recorded trades, and the issue-by-issue archaeology behind each line.

- **Frontend-only split.** cquarry owns the database, search, helpers, and
  config; vir-tui owns the curses/UI primitives. Never re-derive library
  behavior inline: promote it to cquarry. The one recorded exception is
  --audit's inline duplicate grouping (the CSV joins ids in scan order;
  cquarry's find_duplicate_books sorts numerically).
- **Version sync is test-guarded** (tests/test_version.py): VERSION ==
  pyproject == src/cquarry_cli/__init__.py == spec.md's Version header ==
  spec.md's cquarry floor == spec.md 2.1's floor sentence == roadmap.md's
  "Updated as of" stamp == the newest patchnotes.md heading. Bump all
  carriers in the same pass.
- **Dependency policy.** cquarry and vir-tui ride PyPI floors (bump a floor
  deliberately when adopting a library feature; relock uv.lock in the same
  pass), never git deps; uv.lock stays untracked; CI pre-installs cquarry
  from git @main so main is tested against the library's head.
- **The NON-NEGOTIABLES hold at every door** (single-book, set, and run
  verbs; plugins ride the same seams): `#reading_status`, `status`, and
  `date_read` are refused by label (writeops.FORBIDDEN_COLUMNS).
- **The write rails:** closed-Calibre guard (anchored `pgrep ^calibre`,
  fail-closed on probe trouble), mandatory out-of-tree timestamped backups,
  dry-run default, exit 0/1/2 (argparse misuse is 2 before validation), one
  `batch()` per pass, HMAC-sealed acquisition manifests.
- **Read/write separation.** Read modes never import `cquarry.write` or
  `writeops`; the read surface's output guard lives in output.py; set-mode
  and write plumbing live in setwrite.py/writeops.py.
- **The decode blanket.** Every text-mode subprocess call carries
  errors="replace"; tests/test_scripts.py's AST tripwire
  (test_every_text_spawn_carries_errors_replace) refuses any new seam
  without it. Bare-name subprocess imports are outside the walk's shape and
  against tree convention.
- **Engine facts (cquarry >= 1.7).** Book rows expose authors/tags/
  languages/formats as native lists (never .split(",")); search() raises
  ParseException for unknown virtual libraries/saved searches while
  resolve_vl()/resolve_saved_search() raise ValueError; raw comments
  payloads are HTML (strip_html before terminal output).
- **Tests.** ./run_tests.sh; test the CLI, not just functions; floor-pin
  tests are version-gated (skipped below the floor); sibling test imports
  load by path via importlib; after any verb wave, run the live-seam drill
  (real calibre binaries over a scratch calibredb library in a
  CALIBRE_CONFIG_DIRECTORY sandbox) for what mocks cannot cover.
- **Docs discipline (2026-11-24 role split).** README is user-facing;
  spec.md is the contract and must never be stale; roadmap.md is collapsed
  into its ledger every pass; patchnotes.md is the versioned record tied to
  the tags. New releases append contract notes at the TOP of this file;
  when the live notes stack past ~10 sections, fold everything older than
  the current minor era into docs/contract-notes.md (verbatim, order
  preserved). The README's help paste moved to docs/cli-reference.md (the
  regen duty is unchanged) and the intake migration and command reference to
  docs/companion-scripts.md.

## Programmer-facing contract notes (3.96.3 onward; the 3.94.0-3.96.2
plugin-era notes folded to docs/contract-notes.md on 2026-12-01, the
~10-section threshold)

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
  flagged lambda is invoked within the same loop iteration by `_run_with_capture`,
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
## Hard constraints
- **Frontend Only.** The core database logic and search evaluation are delegated to the external `cquarry` shared library. Do not add database reads or search parsing logic here; contribute them to `cquarry` instead.
- **Minimal Dependencies.** Only `cquarry`, `vir-tui`, and `tqdm`. No `calibredb` required.
- **Immersive Output.** All commands that dump extensive output must be wrapped in `_run_with_capture()` so they display in the curses pager, unless redirected.

## Layout
- `src/cquarry_cli/cli.py` & `tui.py`: Core CLI arguments and the Curses UI menu.
- `src/cquarry_cli/modes/`: Implementations for each CLI flag (`catalog.py`, `export.py`, `stats.py`, `detail.py`, `info.py`, etc).
- `src/cquarry_cli/writeops.py`: Shared write-verb plumbing: `run_write()` owns the WritableCalibreDB lifecycle; `dispatch_write()` maps CLI flags onto per-verb executors the TUI also calls.
- `src/cquarry_cli/run.py`: The acquisition run verbs (Phase 17): `cquarry run phase1/sign/phase2/phase3` orchestrate the manifest (`manifest.py`, `acquisition-manifest/1`), the companion `scripts/` tools, bindery's run slices, and cquarry 1.14's `add_book` into the three-phase pathway. Phase 1 is read-only against `metadata.db`; `run sign` seals the reviewed manifest (structure checks only, so re-signing after a deliberate edit works); phase 2 requires a SIGNED, SEALED manifest, no blocking decisions, Calibre closed, and `--backup-dir`, then commits as ONE `batch()`; `metadata_download` decisions are phase 2's own product and never block a resume, every other kind blocks; phase 3 writes only what its answer sources decided, then re-validates to 0 errors or exits 1.
- `src/cquarry_cli/setwrite.py`: Set-oriented writes (Phase 16): target-set resolution, `--batch-*` verbs over the writeops action builders, the dry-run/apply lifecycle, and the set-mode report (text + `--format json`). Write-path code; read modes never import it.
- `src/cquarry_cli/output.py`: The read surface's output guard (`open_output`, `ensure_output_dir`, `OutputRefusedError`). Read-path code; see the 3.32.0 contract notes.
- `tests/`: End-to-end integration tests using `cquarry_cli` directly against the database (the unit tests for `cquarry.db` and `cquarry.search` were moved to the `cquarry` library).

> **Important:** The core database logic (`db.py`, `search.py`, `helpers.py`, `config.py`) was extracted into the `cquarry` shared library, and the generic UI formatting and curses menu primitives were extracted to the `vir-tui` shared repository. CalibreQuarry is a frontend over both; do not re-derive database logic inline that the library provides.

## Conventions
- Single source of truth for version is `src/cquarry_cli/__init__.py`; `tests/test_version.py` pins it equal to the root `VERSION` file, `pyproject.toml`, and the newest `patchnotes.md` heading.
- Run tests with `./run_tests.sh`. Test the CLI, not just the functions.

## Release flow
Commit and push verified work (the standing push grant in the global file; force-pushes still need approval), wait for CI to go green, then tag: annotated `vX.Y.Z` at the release commit, message = that release's `# N.N.N` patchnotes entry verbatim (`--cleanup=verbatim`; the full tag procedure lives in `~/.zcode/AGENTS.md`). The tag drives `publish.yml` (PyPI), and the `release-tags-protected` ruleset means a bad pushed tag needs the documented force path, so verify the tag message (`git cat-file tag`) before pushing. Version carriers are pinned by `tests/test_version.py` per the Conventions above.
