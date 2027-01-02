# CalibreQuarry Roadmap

What's done, what's next. Updated as of v5.35.3.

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
  `~/docs/Calibre Library/.agents/skills/`) are synced in the same release as
  any behavior change they touch, predicted or not.

## Completed phases (ledger)

[Patch notes](patchnotes.md) list every release. Each row here covers a group of them.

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
| Installed tools | The intake commands move into the package, with plugin migration APIs, shared write and plugin guards, resumable imports, and cquarry 2.0 (#101-#168) | 2026-12-04..12 | v3.103.0-v4.3.0 |
| Reliable intake | One EPUB normalization pass, compiled searches, actionable findings, the terminal book picker, native maintenance and exports, and file recovery (#145-#213) | 2026-12-13..18 | v4.4.0-v4.9.1 |
| Calibre parity | Hierarchy settings, structured previews, `run add`, `run maintain`, format files, metadata setters, entity scoping, notes and annotations, on split `cli.py` and `run.py` modules (#113, #153, #186-#188, #214) | 2026-12-18..20 | v4.10.0-v4.24.0 |
| Audit fixes | Deferred downloads, intake stamps, the editor verb, machine output on every verb, and EPUB preservation (#287-#385) | 2026-12-20..26 | v4.25.0-v4.31.4 |
| Reviewed batches | Approvals and receipts tied to file contents, seal checks, JSON help for read modes, virtual-library tools, plan files, and full-text coverage (#341-#423) | 2026-12-26 | v5.0.0-v5.5.0 |
| Verified files | PDF comparison, staged file writes, staged intake, curation plans, batch status and resume, the book card, workflows in the menu, scoped reads and typed operations (#362, #377-#404) | 2026-12-27 | v5.6.0-v5.13.0 |
| Fixes and recovery | Exact selections, safer paths and reports, crash recovery for every file change, quiet run verbs, shared book selection, and corrected docs (#427-#459) | 2026-12-27 | v5.13.1-v5.14.1 |
| Pick, review and format | Ids from a pipe and the picker, `--select`, line templates, `run config`, the built-in field list (#448, #449, #451, #454) | 2026-12-27 | v5.15.0 |
| Receipts, covers and quality | `--preservation-store`, covers on the book card, `--epub-quality` with its review queue and CSV, `run versions`, the qualification tests, `--relations` (first parts of #362, #374, #388, #389, #391, and #460, #469, #471) | 2026-12-27..29 | v5.16.0-v5.24.0 |
| Audit fixes, round two | Reports and receipts that can't overwrite the library, clean refusals, quiet run verbs, one EPUB reader, real-schema test fixtures (#491-#503, #506-#509) | 2026-12-29 | v5.24.1-v5.25.0 |
| Merge, rename and summarize | `run merge --merge-missing`, tag renames and templates for a set, `--search --summarize`, `plan_create_book`, current docs (#504, #505, #510-#513) | 2026-12-29 | v5.26.0 |
| Data-safety refusals | `run status` reports refused over a library, `audit drm` refuses escaping catalogue rows, `run merge` refuses an unsafe keeper path, honest rollback rows, docs truth (#524, #528-#530) | 2026-12-29 | v5.26.1 |
| Robustness ring | Real `run versions --output`, stricter ledger probe, epub-quality degradation and early refusals, piped authors everywhere, NaN-safe summarize, surrogate refusals, canonical rename-tag labels, internal-IP fetch discipline, TTY-proof diffs (#521-#523, #527, #531, #532, #534-#536, #542) | 2026-12-29 | v5.26.2 |
| Plugin selectors | `plugin remove`, `update` and `run` refuse two selectors at once (#533, #550) | 2026-12-29 | v5.26.3 |
| Guides refresh | Corrected and regrouped guides; `run add`, `run refresh-sizes` and the plugin commands documented (#555) | 2026-12-30 | v5.26.4 |
| Batch-54 pipeline fixes | `run phase3 --resume` names drift and gains `--rebaseline`, the bindery stage classifies seal-adjudicated residuals as advisory, staging preflights the backup filesystem, `run phase1` heartbeats, and the lossy-marker vocabulary is a published surface (#543, #544, #546, #547, #548) | 2026-12-30 | v5.27.0 |
| DNS-rebinding window closed | Every `open_http` hop resolves once at connection time and dials the address the guard checked (#552) | 2026-12-30 | v5.27.1 |
| Floors and cquarry 3.14 adoption | cquarry 3.14.0 and vir-tui 2.14.2 floors (both pinned in the CI minimum lane), the preservation-ledger verify read, digest-sidecar defects in `run versions --verify`, the enforced split-plan floor with boundary counts, and the width-24 card regression (#519, #520, #545) | 2026-12-30 | v5.28.0 |
| Notes snapshot refusals | `run notes` previews render NotesSnapshotError as exit-1 refusals and the JSON apply refuses to dispatch over an unreadable sidecar (#560) | 2026-12-30 | v5.28.1 |
| cquarry 3.15 and test gaps | The cquarry 3.15.0 floor, a derived read/write import check, and the masked or missing test assertions (#537, #562) | 2026-12-31 | v5.28.2 |
| Shared parsing, checks and output | One reading of book ids, the shared write checks for notes, one JSON printer for the run verbs, and dead code removed; `reconcile --force` and `--wings --counts` stay (#540, #541) | 2026-12-31 | v5.28.3 |
| Quiet and lookups | `--quiet` in the trash, EPUB quality, relationship and news commands; one lookup per command where there was one per book, and no hashing without a use for it (#539, part of #538) | 2026-12-31 | v5.29.0 |
| Setup help | `run config --check-tools` for the optional tools, and `run completion` for bash, zsh and fish (#525, #526) | 2026-12-31 | v5.30.0 |
| Automatic covers | `--show-card` shows the cover in Ghostty and Kitty with nothing to set up (#554) | 2026-12-31 | v5.31.0 |
| Https and sizes | https downloads for covers and plugins, text in a stored format size, and the cquarry 3.18.0 and vir-tui 2.19.0 floors (#563, #570, #572) | 2026-12-31 | v5.31.1 |
| One disk walk | `--health` lists each folder once for both of its disk checks (the rest of #538) | 2026-12-31 | v5.31.2 |
| Mouse and shared covers | The book picker works with the mouse, and `run cover-duplicates` lists books with the same cover image (#564, #571) | 2026-12-31 | v5.32.0 |
| Renames with several parts | `--rename-entity` splits like Calibre, `--entity-literal` keeps one name, and plugins stay literal (#579) | 2027-01-01 | v5.33.0 |
| Merges keep highlights | `run merge` copies highlights, bookmarks and extra files, and refuses when they don't fit the keeper's file (#580) | 2027-01-01 | v5.34.0 |
| Downloads that get through | Every address of a site is tried, and https works through a proxy (#577) | 2027-01-01 | v5.34.1 |
| Outdated grades and printed ISBNs | `--epub-quality` marks grades from another Bindery, and `run status` counts printed ISBNs that weren't stamped (#575, #578) | 2027-01-01 | v5.35.0 |
| Shared folders in merges | `run merge` refuses when another book uses the duplicate's folder, from cquarry 3.21.1 (#585) | 2027-01-01 | v5.35.1 |
| Plugin source and conversion format validation | The host loads approved Python source, and conversion refuses invalid format names (#596, #603) | 2027-01-02 | v5.35.2 |
| Acquisition evidence and recovery | Keep printed ISBN evidence, resume reviewed Bindery results, skip empty backups, and verify page-cache invalidation (#587, #597, #609, #619, #622) | 2027-01-02 | v5.35.3 |

## Open work

CalibreQuarry's own open work is in
[its issue tracker](https://github.com/VirInvictus/CalibreQuarry/issues).

- [ ] **Parked proposal block (#374, #387-#405)**: the research,
      preservation, and MCP design family filed 2026-12-25/26. Roadmap-scale
      work with its own cross-repo sequencing (cquarry, bindery-cli,
      cquarry-plugins, Athenaeum), not scheduled; a dedicated design session
      picks it up. First parts of #374, #388, #389 and #391 already shipped
      (5.20.0 to 5.24.0).

These items span several repositories:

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
