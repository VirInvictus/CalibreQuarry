# AGENTS.md (CalibreQuarry)

Per-project guidance. Overrides the global file where they conflict.

## What this is
A CLI and TUI toolkit for Calibre users who treat their libraries as curated collections. It provides a purely terminal-driven interface for analyzing and exporting from Calibre databases.

**CLI surface contract:** this workspace's CLI machine-surface contract lives in `~/.gitrepos/AGENTS.md` (Throughlines).

## Hard constraints
- **Frontend Only.** The core database logic and search evaluation are delegated to the external `cquarry` shared library. Do not add database reads or search parsing logic here; contribute them to `cquarry` instead.
- **Minimal Dependencies.** Python dependencies are `cquarry`, `vir-tui`, `tqdm`, and `Pillow` (covers on book cards only, imported when one is drawn). Basic reports, search, and native database edits run without Calibre's binaries. Selected intake and integration commands require `calibredb` or other external tools.
- **Immersive Output.** In the TUI, use `vir_tui.run_with_capture()` to show extensive command output in the pager. CLI redirection stays available.

## Conventions
- Single source of truth for version is `src/cquarry_cli/__init__.py`; `tests/test_version.py` pins it equal to the root `VERSION` file, `pyproject.toml`, and the newest `patchnotes.md` heading.
- Run tests with `./run_tests.sh`. Test the CLI, not just the functions.

## Release flow

Implementation or review alone is not release authorization. Confirm the branch, version, and which pushes, tags, publications, and issue closures are in scope. Verify CI on the exact release commit before tagging and verify publication before closing issues as shipped.

1. Synchronize the version carriers and add a titled `# N.N.N (YYYY-MM-DD): Title` patchnotes entry. Verify all three CI jobs (`published`, `upstream-main` and `minimum`) on the landed release commit. The `qualification` job tests the published packages and doesn't block.
2. Extract the full entry to a file. At that commit create an annotated tag with `git tag -a vX.Y.Z --cleanup=verbatim -F NOTES SHA`. Verify the tag message with a LITERAL comparison before pushing: `diff <(git cat-file tag vX.Y.Z | sed '1,/^$/d') NOTES` must be empty; the tag message must equal the extracted entry byte for byte, its single title line included. A shape-only or eyeball read-back is not enough: the v4.22.0 tag shipped a duplicated title block because the check judged shape and content separately instead of diffing (issue #268). A duplicated heading, a truncated entry, or a paraphrase all fail the diff; retag rather than push a mismatch.
3. Push the verified tag. The publish workflow builds and publishes the wheel and source distribution and creates the GitHub Release. Check the published artifacts, release notes, and display title against the tag and patchnotes before closing issues.

## Standing contracts (the load-bearing digest)

The release-by-release notes live in [programmer contracts](docs/programmer-contracts.md) and the [older archive](docs/contract-notes.md). This section carries the
invariants that still bind; the archive carries the full narrative, the
recorded trades, and the issue-by-issue archaeology behind each line.

- **Frontend-only split.** cquarry owns the database, search, helpers, and
  config; vir-tui owns the curses/UI primitives. Never re-derive library
  behavior inline: promote it to cquarry. The one recorded exception is
  --audit's inline duplicate grouping (the CSV joins ids in scan order;
  cquarry's find_duplicate_books sorts numerically).
- **Version sync is test-guarded** (tests/test_version.py): VERSION ==
  pyproject == src/cquarry_cli/__init__.py == spec.md's Version header ==
  spec.md's cquarry floor == spec.md's vir-tui floor == spec.md 2.1's floor
  sentence == roadmap.md's "Updated as of" stamp == the newest patchnotes.md
  heading. Bump all carriers in the same pass.
- **Plugin compatibility.** The host supports plugin API versions 1 through 4. Plugin manifests declare the minimum cquarry and CalibreQuarry versions.
- **Dependency policy.** cquarry and vir-tui ride PyPI floors (bump a floor
  deliberately when adopting a library feature; relock uv.lock in the same
  pass), never git deps; uv.lock stays untracked; CI's `upstream-main`
  job tests against cquarry's git head, `published` against PyPI and `minimum`
  against the declared floor.
- **The NON-NEGOTIABLES hold at every door** (single-book, set, and run
  verbs; plugins ride the same seams): `#reading_status`, `status`, and
  `date_read` are refused by label (writeops.FORBIDDEN_COLUMNS).
- **The write rails:** closed-Calibre guard (anchored `pgrep ^calibre`,
  fail-closed on probe trouble), mandatory out-of-tree timestamped backups,
  dry-run default, exit 0/1/2 (argparse misuse is 2 before validation), one
  `batch()` per pass, HMAC-sealed acquisition manifests.
- **Read/write separation.** Read modes never import `cquarry.write` or
  `writeops`. `output.py` guards report destinations. `writeops.py`,
  `setwrite.py`, and `schemawrite.py` route changes through the shared
  preflight checks in `guards.py` and the backup helper in `backups.py`.
- **The decode blanket.** Every text-mode subprocess call carries
  errors="replace"; tests/test_scripts.py's AST tripwire
  (test_every_text_spawn_carries_errors_replace) refuses any new seam
  without it. Bare-name subprocess imports are outside the walk's shape and
  against tree convention.
- **Engine facts.** Book rows expose authors/tags/
  languages/formats as native lists (never .split(",")); search() raises
  ParseException for unknown virtual libraries/saved searches while
  resolve_vl()/resolve_saved_search() raise ValueError; raw comments
  payloads are HTML (strip_html before terminal output).
- **Tests.** ./run_tests.sh; test the CLI, not just functions; floor-pin
  tests are version-gated (skipped below the floor); shared fixtures import
  plainly from tests/_fixtures.py (tests/ is on sys.path), while standalone
  script modules load by path via importlib; after any verb wave, run the live-seam drill
  (real calibre binaries over a scratch calibredb library in a
  CALIBRE_CONFIG_DIRECTORY sandbox) for what mocks cannot cover.
- **Docs discipline (2026-11-24 role split).** README is user-facing;
  spec.md is the contract and must never be stale; roadmap.md is collapsed
  into its ledger every pass; patchnotes.md is the versioned record tied to
  the tags. Keep the root digest focused on active rules. Record current release contracts in
  docs/programmer-contracts.md and preserve older material in docs/contract-notes.md. The README's help paste moved to docs/cli-reference.md (the
  regen duty is unchanged) and the intake migration and command reference to
  docs/companion-scripts.md.

## Layout
- `src/cquarry_cli/cli_parser.py`: Parser construction (`build_parser`, the per-verb `run` subparsers, the plugin subparser); `cli.py` re-exports `build_parser` (#153).
- `src/cquarry_cli/cli.py` & `tui.py`: CLI dispatch (the declarative `_READ_MODE_SPECS` read-mode registry) and the Curses UI menu.
- `src/cquarry_cli/modes/`: Implementations for each CLI flag (`catalog.py`, `export.py`, `stats.py`, `detail.py`, `card.py`, `info.py`, etc). `epub_quality.py` grades EPUBs through Bindery, `relations.py` reads the relationship catalogue, `summarize.py` is `--search --summarize`, and `treeaudit.py` compares the folders with the database.
- `src/cquarry_cli/writeops.py`: Shared write-verb plumbing: `run_write()` owns the WritableCalibreDB lifecycle; `dispatch_write()` maps CLI flags onto per-verb executors the TUI also calls; the notes sidecar seam (4.21.0) adds `NotesWriteOp` + `run_notes_write()`/`preview_notes_write()` beside them, the only sanctioned `.calnotes` write path.
- `src/cquarry_cli/run.py`: The run facade: `dispatch_run`, the `_run` spawn helper, `INTEGRATE_PHASES`, and the patched-seam surface; every historical name resolves from the phase modules via a lazy module `__getattr__`, and moved callers reference the patched names as `run.<name>` so `mock.patch("cquarry_cli.run.<name>")` keeps intercepting (#153).
- `src/cquarry_cli/run_phases/`: The acquisition-phase bodies (#153): `phase1` (vet a downloads directory, emit the manifest), `phase2` (the signed-manifest import), `phase3` (curation, reconcile, re-validation), `sealing` (`run approve`/`run sign`). They coordinate the `acquisition-manifest/2` format in `manifest.py`, the installed intake commands, Bindery's checks, and the engine's `add_book`. `run approve` rebuilds the approved list from per-file verdicts. Phase 1 is read-only against `metadata.db`; `run sign` seals the reviewed manifest (structure checks only, so re-signing after a deliberate edit works); phase 2 requires a SIGNED, SEALED manifest, no blocking decisions, Calibre closed, and `--backup-dir`, then commits as one `batch()`. Metadata download decisions wait for phase 3, and phase 2 can consume resolved lossy consent or honor a recorded duplicate refusal. Phase 2 verifies reviewed files and writes an import receipt. Phase 3 verifies the receipt and all selected artifacts, requires an out-of-tree backup, applies reviewed answers and re-validates.
- `src/cquarry_cli/tui_batches.py`, `tui_plugins.py`, and `tui_common.py`: The menu's Workflows section. It runs `cquarry` command lines and holds no workflow rules. `run_phases/review.py` settles manifest decisions.
- `src/cquarry_cli/run_phases/curation.py`, `checkpoints.py`, and `status.py`: Curation plans for phase 3, the per-stage evidence that `--resume` relies on, and the read-only `run status` report.
- `src/cquarry_cli/stagedwrite.py` and `content_proof.py`: External metadata writers run on copies here, and a copy replaces the library file only when its content is proven unchanged (#386). Never point an external writer at a library file.
- `src/cquarry_cli/setwrite.py`: Set-oriented writes (Phase 16): target-set resolution, `--batch-*` verbs over the writeops action builders, the dry-run/apply lifecycle, and the set-mode report (text + `--format json`). Write-path code; read modes never import it.
- `src/cquarry_cli/preview.py`: The structured write previews (#214): the isolated-snapshot runner over cquarry's `dry_run()`, the action-shape normalizer (writeops tuples and schema verbs), the typed `unsupported`/`failed` row mapping, the ChangePlan JSON serializer, and the Preview report renderer. Write-path code; read modes never import it.
- `src/cquarry_cli/preserve.py` and `run_versions.py`: Preservation receipts behind `--preservation-store`, and `run versions` over cquarry's version repository.
- `src/cquarry_cli/plugins/`: Manifest parsing, verb declarations (`schema.py`), source registry, approvals, verification, and read, plan, write, and network gates.
- `src/cquarry_cli/intake/`: DRM audit, PDF checks, duplicate screening, download staging (`stage.py`), reconciliation, validation, and stamping.
- `src/cquarry_cli/schemawrite.py`, `guards.py`, and `backups.py`: Library schema edits, write preflight, and database snapshots. `vlwrite.py` holds the virtual-library changes `schemawrite.py` dispatches; `modes/virtual.py` holds the virtual-library reads.
- `src/cquarry_cli/targets.py`: How every flag reads book ids, and how a run verb turns `--search` and `--ids` into books. A blank one is refused, never read as every book. Use it instead of parsing ids in a verb. `-` reads standard input, once.
- `src/cquarry_cli/setreview.py`, `textdiff.py`, `modes/template.py`, `run_config.py`, and `toolcheck.py`: The `--select` questions, how a changed value is shown, `--template`, `run config`, and `--check-tools`. A new external tool goes in `toolcheck.TOOLS`.
- `src/cquarry_cli/completion.py`: `run completion`, made from `build_parser()`.
- `src/cquarry_cli/integrate.py`, `integrate_verbs/`, `db_*.py`, `headless.py`, and `news.py`: Run verbs for book files, library maintenance, Calibre tools, and recipe downloads. `integrate.py` holds the dispatch and the names tests patch; the verb bodies in `integrate_verbs/` read those as `integrate.<name>` (#453). Library maintenance lives in `db_lifecycle.py`, `db_fts.py`, `db_files.py`, `db_maintain.py` and `db_annotations_notes.py`, with shared plumbing in `db_ops_common.py` (#327).
- `src/cquarry_cli/run_add.py` (the direct book-add verb, #186), `run_edit.py` (the `$EDITOR` metadata-curation verb, #330), `run_editplan.py` (its `--export`/`--plan` file form, #373), `picker.py` (the interactive book picker), `bibtex.py` (the BibTeX catalog writer), `manifest.py` (the `acquisition-manifest/2` format), `acquisition.py` (import receipts and file evidence), `coverfind.py` (declared-cover extraction), and `httpfetch.py` (the metadata-source fetch helper).
- `src/cquarry_cli/coversource.py`, `coverdupes.py`, `opf_apply.py`, `epub_archive.py`, `epubdates.py`, `streams.py`, and `dests.py`: Cover lookup, the shared-cover report, metadata import from OPF, the shared EPUB readers, EPUB normalization, chunked hashing, and destination checks.
- `src/cquarry_cli/helpcli.py`, `restrict.py`, and `style.py`: Help and machine contracts, read scopes, and terminal formatting.
- `src/cquarry_cli/operations.py`, `contract.py`, and `scoped.py`: The typed operation descriptions behind `--help operations`, the JSON Schema checker, and `ScopedLibrary`, the typed reads of a fixed set of books (#399, #402). Never hand out a `RestrictedView` or `CalibreDB` where a scope is meant.
- `src/cquarry_cli/output.py`: The read surface's output guard (`open_output`, `ensure_output_dir`, `OutputRefusedError`). Read-path code; see the 3.32.0 contract notes.
- `tests/`: End-to-end integration tests using `cquarry_cli` directly against the database (the unit tests for `cquarry.db` and `cquarry.search` were moved to the `cquarry` library). `test_qualification.py` drives the installed `cquarry` and `bindery` commands and skips when they are missing.

> **Important:** The core database logic (`db.py`, `search.py`, `helpers.py`, `config.py`) was extracted into the `cquarry` shared library, and the generic UI formatting and curses menu primitives were extracted to the `vir-tui` shared repository. CalibreQuarry is a frontend over both; do not re-derive database logic inline that the library provides.

## Programmer reference

Read the relevant [programmer contracts and decisions](docs/programmer-contracts.md) before changing behavior. Earlier release notes remain in [the contract archive](docs/contract-notes.md).
