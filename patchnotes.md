# CalibreQuarry Patch Notes

# 5.35.3 (2027-01-02): Fix acquisition evidence, resume and reconcile recovery

- Phase 1 records printed ISBNs followed by edition labels such as `(HBK)` and `(EBK)`. Batch status checks the catalogue for an imported book's ISBN. It keeps printed numbers visible when phase 3 sets only other identifiers (#587, #619).
- Batch status and phase 3 resume count a recorded advisory Bindery result as complete. Genuine Bindery failures still need attention (#597).
- Phase 2 makes no database copy for an empty batch or an already completed import. If a resumed download needs to apply metadata, it makes the backup before that write. Receipt failures stop the download cleanly and remove its temporary OPF (#609).
- Phase 3 reconcile and recovery accept page-cache invalidation for a verified format rewrite when the stored size matches the installed file and the page count and algorithm are preserved (#622).

# 5.35.2 (2027-01-02): Load approved plugin source and reject invalid conversion formats

- Plugins load Python source for their entry point and relative imports. Cached bytecode is ignored, so it cannot change what an approved plugin runs. Existing approvals still match unchanged source (#596).
- `run convert --to` accepts format names made of ASCII letters and digits. It refuses other values before drafting paths, making a backup, or starting the converter (#603).

# 5.35.1 (2027-01-01): Refuse to merge a book whose folder another book uses

- `run merge` refuses when another book in the library uses the duplicate's folder, even with `--drop-uncarried`. In a damaged library two books can point to the same folder, and merging one used to move the other's files to the trash with it (#585).
- To repair such a library, remove the extra record with `--remove-book ID --confirm-remove`. That leaves the files where they are, and the merge works again.
- The check is in cquarry, so the floor is now `cquarry >= 3.21.1`.

# 5.35.0 (2027-01-01): Show outdated EPUB grades and printed ISBNs that weren't stamped

- `--epub-quality` marks saved grades that came from another version of Bindery than the one you have, and says how many there are. Nothing is graded again until you add `--epub-quality-refresh`. Grades saved before this release have no version, so they are marked too (#575).
- The JSON and CSV reports gain `bindery_version` and `outdated` for each book, and the JSON gains `outdated_grades`. The new CSV columns come last (#575).
- `run phase1` notes the ISBNs that each EPUB and PDF prints, and `run status` counts the books that print one you haven't stamped. They used to be counted as having no ISBN. The number is never filled in for you, because it can belong to another edition (#578).
- `run status` no longer treats an empty identifiers field as reviewed because you kept every field. Add a note to the decision to accept a book without an ISBN. Batches you already finished this way show as undecided until then, and the batch itself isn't affected (#578).
- Manifests made before this release still work. Their books say it isn't known whether the file prints an ISBN (#578).

# 5.34.1 (2027-01-01): Fix downloads through a proxy and to sites with a dead address

These affect `run cover-source --url` and plugins that download.

- When a site has several addresses, each one is tried until one answers. Only the first was tried before, so a site with a broken IPv6 address failed (#577).
- https downloads work through `https_proxy`. They used to start TLS with the proxy instead of asking it for a connection (#577).
- A proxy on your own computer, such as `http://127.0.0.1:8080`, is no longer refused as an internal address. The site you download from is still checked (#577).

# 5.34.0 (2027-01-01): Keep highlights and extra files when merging books

- `run merge` copies the duplicate's highlights, bookmarks and extra files, such as `data/notes.txt`, to the keeper. They used to go to the trash with the duplicate, and the preview didn't say so. An extra file whose name is taken goes in a `merge conflict` folder (#580).
- Highlights and bookmarks only fit the exact file they were made in. When the keeper has a different one, the merge is refused and the preview exits 1. `--drop-uncarried` merges anyway and loses them. Last-read positions are never copied (#580).
- The preview lists everything that is copied, lost or in the way. In JSON these are `files`, `annotations`, `lost` and `problems` (#580).
- A format that moves to the keeper is named like the keeper's other files.
- If the duplicate's folder can't be moved to the trash after the merge is saved, the result is now `incomplete` and points to `run recover`. It used to crash and delete the formats it had just copied.
- Plugins can merge books with `PlanGate.plan_merge_books()` and check first with `PlanGate.preview_merge_books()`. Neither touches metadata (#580).
- The floor is now `cquarry >= 3.21.0`.

# 5.33.0 (2027-01-01): Split multi-part renames like Calibre, or keep the name literal

- `--rename-entity` makes several names when the new one has several parts, as Calibre does. Tags and multi-value text columns split on commas, authors and name columns on `&`. Renaming the tag `Fiction` to `Modern Art, New` gives two tags. With cquarry 3.19.0 or newer this already happened, with no way to turn it off (#579).
- The new `--entity-literal` keeps the name whole, such as the author `Simon & Schuster`. `--entity-split` still works, but it asks for what is now the default (#579).
- A blank new name is refused with exit 2. With cquarry 3.19.0 or newer it exited 0 and said the spelling was already current (#579).
- Plugins rename to the literal name again, as they did before cquarry 3.19.0. `PlanGate.plan_rename_entity()` takes `split_multi=True` to split (#579).
- The floor is now `cquarry >= 3.19.1`. Renaming an author also gives them a new sort name made from the new name, and replaces one you set by hand.

# 5.32.0 (2026-12-31): Use the book picker with the mouse and find shared covers

- The book picker works with the mouse, in `--pick`, `--from-pick` and the menu. Click a row to move to it, double-click to pick it, and use the wheel to move through the list. When you can pick several books, click a `[ ]` box to mark one; a double-click doesn't finish. The hints on the bottom row are buttons. The keyboard works as before, and `VIR_TUI_MOUSE=0` turns the mouse off (#571).
- `cquarry run cover-duplicates` lists books that have exactly the same cover image, which is how a cover on the wrong book shows up. A group is `same-work` when its titles match and the books share an author, and `needs-eyes` when not. `--ids` or `--search` shows only groups with one of those books, compared with the whole library. It only reads, so Calibre can stay open, and `--format json` works (#564).

# 5.31.2 (2026-12-31): Walk the library once for --health

- `--health` reads each folder of the library once. Two of its checks used to walk the whole library separately. The counts are the same as before (#538).

# 5.31.1 (2026-12-31): Fix https downloads and bad format sizes

- `run cover-source --url` and plugins can download over https again. Every https download has crashed since 5.27.1. Certificates are checked against the site's name, as before (#563).
- `--book`, `--format-stats` with `--restrict`, and `run convert` no longer crash when a damaged database holds text instead of a format's size. `--book` shows the size as `?`, and the other two count it as 0. Part of the fix is in cquarry, so the floor is now `cquarry >= 3.18.0` (#572).
- In the menu, typing `y` and pressing Enter at a question now means yes. With vir-tui older than 2.19.0 it counted as no, so the action you asked for didn't happen. Long warnings are no longer cut off, and control characters in file names and errors no longer reach the terminal. The floor is now `vir-tui >= 2.19.0` (#570).

# 5.31.0 (2026-12-31): Show book-card covers automatically

- `cquarry --show-card ID` now shows the cover beside the card in Ghostty and Kitty, with nothing to install or turn on. Other terminals, tmux, screen, Zellij and SSH still get the text-only card and one line that says why (#554).
- `VIR_TUI_IMAGES=1` still asks for a cover in any terminal. `VIR_TUI_IMAGES=0` and `"cover": "off"` turn covers off, now without printing a note. A Kitty older than 0.28 can't show these covers and needs one of them.
- Large covers are scaled down first, so one that used to be too big to send now shows. A very tall or wide cover no longer stops the command, and images over 50 million pixels are skipped.
- Pillow 12.0 or newer is now a normal dependency, and the vir-tui floor is 2.15.0.

# 5.30.0 (2026-12-31): Add a tool check and shell completions

- `cquarry run config --check-tools` shows which optional tools work here: Calibre's command-line tools, Bindery, the PDF and DJVU tools, and Pillow. Each one is `ok`, `missing`, `outdated` or `error`, with its path, version and the commands that need it. `--format json` lists them under `tools`. Without the flag, `run config` still starts no program (#526).
- `cquarry run completion bash`, `zsh` or `fish` prints a completion script for commands, flags and fixed values. It comes from the parser, so it always matches the installed version. Pressing Tab never starts `cquarry` or opens your library. The README shows where to save it (#525).

# 5.29.0 (2026-12-31): Finish --quiet and cut repeated lookups

- `--quiet` works in the commands that still ignored it (#539). JSON never changes:
  - `--trash` prints only the entries, without the count, the tip or the empty notice.
  - `run trash` says nothing for a plan or a change that worked. Items it couldn't restore or delete go to stderr.
  - `run news` drops its totals, and failed recipes go to stderr.
  - `--epub-quality` and `--relations` print only their rows.
  - `--epub-quality-plan` prints only the path of the plan, and a refusal goes to stderr.
- `--epub-quality` looks up every file path at once. Without Bindery and without saved grades it no longer reads each EPUB just to report that it can't be graded; `epub_sha256` is `null` in that case (#538).
- `--book ID,ID --format json` works out virtual libraries once for all the books, and `run versions` and `--epub-quality-plan` load one book instead of the whole library (#538).

# 5.28.3 (2026-12-31): Share book-id parsing, write checks and JSON output

- Every flag reads book ids the same way: whole numbers of 1 or higher, each counted once. `0`, negative numbers and forms such as `1_0` are now a usage error with exit 2 everywhere. Before, `--book 0` looked for the book and exited 1, and `--book 5,5` showed it twice (#540).
- `run notes` uses the same backup and closed-Calibre checks as the other write commands, with the same messages (#540).
- `run add`, `run cover-source`, `run news`, `run verify-seal` and the library schema commands print JSON through one function. Their output is unchanged (#540).
- Code that nothing used any more is gone: two helpers that only tests called, fallbacks for cquarry versions older than the required one, and a second `--restrict` check. `reconcile --force` and `--wings --counts` still work (#541).

# 5.28.2 (2026-12-31): Raise the cquarry floor to 3.15.0 and close test gaps

- `--restrict` closes the full-text index and the notes file when a command ends. The restricted view opened its own copy of each and left it open, which added up in the menu (#537).
- The floor is now `cquarry >= 3.15.0`, for fixes that existing commands use (#562):
  - `run versions` keeps every manifest, object and restore path inside its repository, and reports unreadable data as a defect.
  - `run recover --preservation-verify` checks the latest eligible receipt for each object, and reports a file it can't stat as a finding.
  - The category facets count a name once per category when its spellings differ only by case or accents.
- The read/write import check works out which modules can write, instead of naming six of them, and also covers the read-only helpers (#537).
- Tests that passed without checking what they claimed now do: the LibraryThing self-check, a value an enumeration column refuses, reading reports without reading columns, and the reasons behind several refusals (#537).
- New tests cover `run merge --merge-missing` JSON and its rollback, `--select` with tag renames and templates, and planning a new book from a plugin. The suite no longer reads your settings, your plugins or the terminal's input (#537).

# 5.28.1 (2026-12-30): Report notes snapshot refusals from the previews

- `run notes`' dry-run preview and the JSON apply preflight now render cquarry's `NotesSnapshotError` (a linked `.calnotes` path, planning I/O or lock failures) as a one-line refusal at exit 1, like the plan refusals they sit beside; they used to escape as tracebacks (#560). An unreadable or refused sidecar in the JSON apply path also stops the verb before the write dispatches: no envelope over an unapplied write.

# 5.28.0 (2026-12-30): Raise the floors and adopt the cquarry 3.14 surfaces

- The floors move together: `cquarry >= 3.14.0` and `vir-tui >= 2.14.2`, and the CI minimum lane now pins BOTH floors instead of cquarry alone, so the card renderer's fix verifies against the advertised minimum (#519, #520).
- `run recover --preservation-verify PATH` runs one structured, read-only verification pass over a preservation ledger: stat fixity (presence and size per active object, sub-second over large libraries) by default, `--fixity full` to hash, and the report names its mode so a stat pass is never mistaken for cryptographic fixity (#519).
- `run versions --verify` counts cquarry 3.14's manifest digest sidecars as defects: a missing or mismatched sidecar digest fails the verify exit (#519).
- `--epub-quality-plan` refuses any bindery older than 1.47.7 (the split that keeps links, splits inside `<div>` headings, and keeps the `opf:` prefix on author roles), names the upgrade, and reports the drafted boundary count and the headings Bindery left out; a document with no boundaries says so plainly instead of printing review steps for an empty plan (#545).
- The book card holds its frame width for deeply nested list descriptions at 24 cells in ANSI and plain modes alike, riding vir-tui 2.14.2's shared-prefix width fix; a synthetic regression pins it with CJK and combining marks in the body (#520).

# 5.27.1 (2026-12-30): Close the httpfetch DNS-rebinding window

- Every fetch through `open_http` (cover sources and plugin downloads) now resolves its host ONCE at connection time and dials the address the guard checked, instead of checking before connect and letting urllib resolve again. A DNS-rebinding answer, public to the guard and internal to the connection, can no longer reach an internal target (#552). The redirect and og:image pre-checks keep their refusals; an explicitly internal chain still connects internally.

# 5.27.0 (2026-12-30): Keep phase 3 resumable and surface intake failure causes

- `run phase3 --resume` no longer dead-ends on its own committed work. The refusal names the drifted artifact, and a new `--rebaseline` flag (resume-only) adopts the library's current files into the receipt: every identity check still holds, and the adoption is recorded per book (#546).
- The phase-3 bindery stage passes bindery's `--json` and writes the report beside the receipt. An exit 2 whose report names no decision and nothing new (only `nochange`/`equal` books) is the seal's own adjudicated residuals: the stage counts as advisory, not trouble (#548).
- Staging refuses before it starts when the backup directory's filesystem cannot hold the batch, and a quota-refused copy gets its own `backup_fs_full` failure class naming the free space. Stage records keep 200 lines and 20000 characters of a failed tool's output instead of cutting tracebacks mid-path (#547, #548).
- `run phase1` prints a stage banner and a per-file `[i/N]` heartbeat, and bindery's own progress bars stream through, so a tee'd run log never goes silent across the sweep; `--quiet` suppresses the decoration (#544).
- The bindery lossy-marker vocabulary is a published surface: `--help operations` carries a `lossy-repair-markers` fact with the marker list and the floor, each lossy record names its markers with their class, and the mirror's hard floor moves to bindery 1.47.0 (#543).

# 5.26.4 (2026-12-30): Correct, fill and regroup the guides

Documentation only. No command changes its behavior (#555).

- The library maintenance guide now covers `run add` and `run refresh-sizes`. The plugin guide lists the plugin commands and explains how to write a manifest.
- The automation guide says which `run` commands write without `--apply`, and where `--epub-quality` keeps its cache and draft plans.
- The book card guide gives the Pillow install that works with `uv tool`. The EPUB quality section recommends Bindery 1.47.7 or newer before splitting a book.
- Database maintenance, file versions and receipts have their own sections instead of sitting under the download review. Help for reading reports is beside the reports, and the 4.0 migration tables are at the end of the intake guide.
- The specification lists `plugin add` and `plugin update` among the commands that use the network, and no longer mentions cquarry versions older than the required one.

# 5.26.3 (2026-12-29): Refuse conflicting plugin selectors

- `plugin remove` refuses a plugin name together with `--source` instead of silently removing the whole source and its plugins.
- `plugin update` refuses explicit plugin names together with `--all`; `plugin run` refuses simultaneous `--db` and `--library`, even if both name the same path. All three return usage exit 2 before loading the registry (#533).
- Thanks to @4onv for the fix and regression coverage (#550).

# 5.26.2 (2026-12-29): Robust refusals across the read and write seams

- `run versions --output` really exists now, in JSON and in text mode, guarded like every other report destination. A blank flag value such as `--acquire ""` reaches its own validator instead of the needs-one-action refusal (#521).
- `--preservation-store` accepts only files that hold preservation receipts. A config dump, a manifest, or a text file with `{}` on a line is refused before anything appends (#522).
- `--epub-quality` treats a damaged cache file as a cache miss, an unreadable EPUB as an `unknown` row, and refuses a negative `--epub-quality-limit` or `--epub-quality-offset` before the sweep starts, without hashing anything. The split-plan verb refuses an EPUB it cannot read (#523).
- An EPUB whose container or package document declares an unknown XML encoding is refused with the inspection error, never a bare LookupError traceback (#527).
- `--template {authors}` and `--search --summarize` show piped-stored authors in their display spelling and count equivalent spellings together. `--summarize` now refuses `--limit 0` like any other paging option (`--offset 0` stays the default), and a NaN from a float column counts as missing instead of producing invalid JSON (#531).
- Filenames with surrogate-escaped bytes are refused by `run phase1` before any work, and every manifest, seal, and evidence writer refuses such text with a clean error instead of a UnicodeEncodeError traceback (#532).
- `--batch-rename-tag` reports the library's own spelling of the new tag in the dry run, the preview, and the apply. A template that renders only separators (for authors or tags) is refused naming the book instead of silently clearing them, and `--batch-set-custom-series-index` accepts a label written with stray spaces or an extra `#` consistently (#534).
- The DJVU metadata writer keeps its temporary file in UTF-8 regardless of the process locale, so non-ASCII titles and authors embed under `LC_ALL=C` (#536).
- Cover-source fetches refuse redirects and og:image hops that resolve to loopback, link-local, or multicast addresses, unless the chain itself started at an explicitly internal URL. Local test fixtures and explicit `localhost` URLs keep working (#535).
- The changed-part diff tests now pin both the piped and the interactive terminal branches instead of depending on how the suite is run (#542).

# 5.26.1 (2026-12-29): Data-safety refusals in run status, audit drm, and run merge

- `run status --output` refuses any path inside a Calibre library. With `--staged` and no `--db` the verb knows no library, so a report over `<library>/metadata.db` used to replace the database and exit 0 (#528).
- `audit drm` in library mode refuses a catalogue row that would leave the library: an absolute or `..` book path, a `data.name` with a separator, a blank format, or a book folder whose links resolve outside the library each become an error row, and the file is never read (#529).
- `run merge` refuses a keeper whose catalogued path is empty or unsafe, at the plan and again before the apply. The duplicate's format files used to land in the library root beside `metadata.db` (#530).
- A merge that aborts now reports its earlier moves as `rolled_back`, and an occupied trash destination is a failed merge with exit 1 instead of a traceback (#530).
- `--merge-missing` renders a series without an index as the name alone instead of crashing (#530).
- Docs: the `--restrict` refusals in help and the CLI reference name every refused flag; `--batch-set-template` names its eight writable fields; the spec, the guides and the programmer contracts match the shipped behavior, and the prose double-hyphen dashes are gone from the spec and the 5.20.0-5.24.0 notes (#524).

# 5.26.0 (2026-12-29): Merge missing metadata, rename tags in a set and summarize searches

- `run merge --merge-missing` copies the publisher, date, series, languages, comments and cover that the keeper lacks, and adds the duplicate's tags and identifiers. The preview lists every copy and every difference. The keeper's own values stay, and ratings and custom columns are never copied. Without the flag, `run merge` works as before (#511).
- `--batch-rename-tag OLD NEW` renames a tag on the chosen books that have it. `--rename-entity` still renames it everywhere (#512).
- `--batch-set-template FIELD TEMPLATE` and `--batch-set-column-template LABEL TEMPLATE` set a field from each book's own values, such as `'{series}: {title}'`. A book that lacks one of the values is left as it is and listed. `--preview` and `--select` show each new value (#512).
- `--search QUERY --summarize` shows what the matching books have in common, field by field, and how many lack a value. It works with `--restrict`, `--show-custom`, `--format json` and `--output` (#513).
- Plugins can plan one empty book without a series, with its date, tags, identifiers and custom columns, through `PlanGate.plan_create_book()` (#510).
- The specification, card guide, README and guides now cover everything shipped since 5.16.0. The card guide no longer says covers aren't shown, and the help names the `.calrelations` folder correctly. A test keeps the vir-tui version in the specification in step with the package (#504).
- The specification said a new Bindery rubric makes `--epub-quality` grade books again. It doesn't: use `--epub-quality-refresh` after you update Bindery (#504).
- The title of these patch notes is back on the first line, a repeated bullet in 5.18.2 is gone, and the dashes in 5.17.2 and 5.19.0 are replaced. The tags for those releases keep their original text (#505).

# 5.25.0 (2026-12-29): Quiet run verbs, early URL checks and shared EPUB reading

- `--quiet` works on `run versions` and `run recover`. They print only what you asked for, such as a history or the defects a check found. `run recover --quiet` prints nothing and exits 1 when interrupted writes exist. `run config --quiet` keeps its report and drops the remark about `NO_COLOR` (#506).
- `run versions --acquire 1 --object-format epub` works in any letter case. A blank format exits 2 (#506).
- `run cover-source --url` refuses an address that isn't http or https before it makes a backup, in the dry run too (#506).
- Cover search, stamping, the reconcile scan and `--epub-quality-plan` find the package file of an EPUB the same way. All of them now follow a path written with `%20`-style codes, and none reads more than 8 MiB of it (#508).
- `--epub-quality-plan` gives Bindery the real file name when the EPUB writes a chapter's name with `%20`-style codes (#508).
- JSON from `run trash`, `run data-files`, `run maintain`, `run annotations` and `run notes` always has the same layout. A few answers were on one line, or wrote `Ö` as `\u00d6`. The fields are the same (#508).
- Tests use the schema of a real Calibre library, read from cquarry. A new test fails when read-only code imports a module that writes (#507).
- Removed code nothing used: a cover helper and the `cquarry_cli.db_ops` module, which only passed names on. Import from `db_files`, `db_fts`, `db_lifecycle`, `db_maintain` or `db_annotations_notes` instead (#509).
- `cquarry_cli.plugins.scratch.build_scratch()` stays for plugin tests. It now makes a real Calibre library, and `SCRATCH_SCHEMA` is gone (#507, #509).

# 5.24.2 (2026-12-29): Refuse bad ids and unreadable files cleanly

- `--id` works with `--epub-quality` and grades only that book. Every other mode that ignored it now exits 2 and names the modes that take it (#498).
- `--epub-quality-limit` and `--epub-quality-offset` apply to the text report, not only to JSON. Authors stored as `Le Guin| Ursula K.` keep both names. A grade without a score or confidence prints `unknown`, and an EPUB with damaged compressed data no longer ends the report (#494).
- `--epub-quality-plan` and `--relations-book` refuse anything but a book ID of 1 or more. `--relations-book ""` used to show the whole library (#494, #495).
- `--relations` refuses `--restrict`, because the relationship catalogue covers the whole library. The view of one book has no line of question marks above it (#495).
- `--relations` exits 1 with an error when its catalogue is damaged or was made by a newer cquarry, instead of a Python traceback (#503).
- `--export-annotations --user local:alice:bob` works for a user name with a colon in it (#497).
- `--set-title 1 -Title run status` ran `run status` and dropped the title change. A value that starts with a dash no longer hides the command after it, and the mix is refused (#500).
- `run add --help book.epub` shows the help for `run add`, and `run phase1 --help phase2` the help for `run phase1` (#500).
- `--format json reconcile` is refused. It looked for books in a format called "json" (#500).
- `run phase3 --recover-reconcile` works when no stage was recorded after the import, as with a batch of PDFs (#501).
- `stamp epub --isbn` reports a stamped file it can't read back as failed, keeps the original and lists the files it didn't reach (#501).
- The dry run of `run add` plans on a copy of the database, so it is safe while Calibre is open. A failed file copy during `--apply` is a clear error after the rollback (#501).
- After an embed, `reconcile` reports EPUB metadata files it can't decompress. It used to count them as fine. It also follows package paths written with `%2F`-style codes (#502).
- An identifier that contains text such as `&amp;` in the library is written to the EPUB as it is (#502).
- The size limit for XML files inside an EPUB applies to what is really read, not to the size the archive claims (#502).

# 5.24.1 (2026-12-29): Keep reports and receipts from overwriting the library

- `--epub-quality-csv` could replace `metadata.db` or a book with CSV text and exit 0. It now refuses any path inside the library, links that lead there, and the file named by `--output`. It exits 2 before the books are read (#491).
- `run versions --format json --output` could replace the database in the same way, for the actions that don't open the library. It refuses that before the action runs (#491).
- `--preservation-store` could append receipts to `metadata.db`, to a book, or to any other file. It now takes only a new file, an empty file, or an existing ledger. `run phase2`, `run flush` and `run recover` check it before they start and exit 2 (#496).
- `run recover --apply --preservation-store` recorded the wrong file after it put an earlier one back: the receipt named the discarded bytes. It also marked every settled record as `unknown`. A receipt now names the file that is really there, says which way the record was settled, and names no file when nothing was settled. Receipts written by 5.16.0 to 5.24.0 keep the old values (#492).
- `run versions --verify` printed nothing when it found a damaged or missing file. The findings now reach the screen, `--format json` and `--output`, and the exit code is still 1 (#493).
- A book ID that isn't a whole number of 1 or more is a clear error in `run versions` instead of a Python traceback (#493).
- **Plugins:** an approved plugin has to be approved again when anything but Python's own cache files is added to its `__pycache__` folder, or when a `.pyc` file is added outside one. Links there are refused. Approvals of unchanged plugins stay valid (#499).

# 5.24.0 (2026-12-29): The relations mode (#388 consumer)

`--relations` projects cquarry's opt-in bibliographic relationship
catalogue (the v3.10.0 engine's `.calrelations` sidecar) through
CalibreQuarry's machine surface: the store identity, the bounded
graph (entities, bindings, typed relationships, candidates, byte
aliases, counts, truncation), and `--relations-book BOOK_ID`'s
per-book dossier (bindings, each bound entity, typed edges within one
hop, candidates touching them, coverage counts). Read-only like every
other mode: reviewed relationships are written by cquarry's own
verbs, never here. A missing sidecar is an explicit empty answer (the
flag, the coverage, and the text view all say absent), never a
crash and never a fabricated graph. Unknown book ids refuse with
exit 2.

Suite: 2590 local (4 new relations tests); CI installs the package
and is the merge gate.

# 5.23.0 (2026-12-28): The quality report's CSV export and pagination (#374)

Two #374 remainders land on `--epub-quality`:

- `--epub-quality-csv FILE` exports the filtered rows as CSV (id,
  title, authors, status, grade, score, confidence, profile,
  epub_sha256, suspected_monolith, reason). The export always covers
  the FULL filtered set: pagination is the view, the export is the
  artifact. Unwritable paths refuse with exit 2.
- `--epub-quality-limit N` / `--epub-quality-offset M` page the
  worst-first order for text and JSON rows; the machine payload gains
  a `pagination` block (offset, limit, total_after_filter, returned),
  and every count, the grade distribution, and the status filter line
  stay whole-sweep. Negative values refuse with exit 2.

The CSV `suspected_monolith` column carries the #292-evidence marker
so a spreadsheet pass can shortlist monolith candidates for the
`--epub-quality-plan` review queue.

Suite: 2561 local (+ 5 new CSV/pagination tests); CI installs the
package and is the merge gate.

# 5.22.1 (2026-12-28): The qualification lane's first catch

`--epub-quality --epub-quality-refresh` crashed on every second run:
the cache lookup expression yields `False` (not None) under a forced
refresh, the `is not None` miss-guard read that bool as a cache hit,
and the mode graded `False`: AttributeError on the row build. A
forced refresh now re-grades, always. Found by the new #391
qualification lane (tests/test_qualification.py), which drives the
installed release artifacts end to end over a synthetic library:
the `run versions` retention chain, the EPUB quality sweep with the
absent-bindery fault injection, and the reviewed split handoff
(draft -> per-boundary human approval -> check -> split), holding the
library's database digest constant across every read-only stage and
exercising Unicode-and-space paths. The suite is optional by design
(#391): it skips naming the missing surface, and CI's new
`qualification` job pins the released PyPI artifacts rather than this
PR's wheel, reporting without blocking until the coverage is stable
enough to promote to a release gate.

# 5.22.0 (2026-12-28): The version repository surface (#389 consumer)

`cquarry run versions` drives cquarry 3.12.0's opt-in version
repository (the floor moves to `cquarry >= 3.12.0`): exactly one of
`--init`, `--acquire BOOK_ID` (a digest-verified private copy under
`--role`; identical bytes deduplicate within the root and the live
file is never hardlinked), `--history BOOK_ID`, `--verify [BOOK_ID]`
(re-reads actual bytes; defect-class findings exit 1, unreferenced
objects are prune-candidate coverage), `--retention [BOOK_ID]` (a DRY
RUN: sharing, unique recoverable copies and bytes; this verb never
deletes; prune execution stays separately authorized consumer work),
`--diff A B` (byte identity only), `--set-role VERSION ROLE` (recorded
in the manifest's role history; master and rejected are terminal), or
`--restore VERSION --into DIR` (NEW digest-verified files into an
empty target). The repository root is always an explicit
`--versions-root` (never inside the library; nothing is guessed); the
library is only ever read, so Calibre may stay open. Every refusal is
exit 2 with a stated reason; a live representation switch after a
restore is a separate, gated decision outside this verb.

# 5.21.0 (2026-12-28): The review queue (#374 slice 2)

`--epub-quality` grows the stewardship half of the EPUB quality
report. `--epub-quality-status {all,graded,unknown,unavailable,
non-epub}` filters the report's rows (header counts always cover the
whole sweep); the machine payload gains a `grade_distribution`; and
graded rows whose structure dimension carries Bindery's monolith
evidence (`monolithic*`, `multi-chapter-docs`) are marked
`suspected_monolith`, a candidate for a human or agent to author a
split plan against, never an automatic split. `--epub-quality-details`
now renders per-dimension reasons and recommendations in text output.

`--epub-quality-plan BOOK_ID` is the review queue: it drafts Bindery's
UNAPPROVED split plan for one book through `bindery plan draft`
(bindery >= 1.44.0, optional as ever), stores it under
`.cq-quality-work/plans/` (content-bound name, never overwritten;
human boundary edits are protected), and prints the reviewed handoff:
the exact `bindery plan check` and `bindery split --output` commands
against a staged candidate under `.cq-quality-work/candidates/`. The
verb never checks, approves, splits, or installs anything; a
multi-document EPUB refuses and lists its spine documents (path
listing only, never a guess about which to split); every refusal is
exit 2 with a stated reason. Installing a candidate stays a separate,
gated decision in the library's own write path, and
`--epub-quality-refresh` re-grades afterwards.

# 5.20.0 (2026-12-28): The EPUB technical-quality report (#374 core)

`cquarry --epub-quality` reports each scoped book's EPUB technical
quality, worst first: Bindery's grade, score, profile, confidence,
per-dimension evidence, and repair/manual-review/re-source
recommendations. Scoped through the existing search, id, and virtual
library machinery; non-EPUB books, missing catalogued files, and
stale/absent reports are explicit states, never blank grades.

Honesty rules: a missing or old bindery binary degrades rows to
`unavailable` with the reason, never a clean grade; reports cache
OUTSIDE the book tree (`.cq-quality-cache/`), keyed by the EPUB's
content SHA-256 plus the report's rubric version, so changed bytes or
a rubric bump invalidate stale results by key (mtime alone is never
proof). `--epub-quality-refresh` ignores the cache;
`--epub-quality-details` adds per-dimension evidence keys and
recommendations; `--format json` emits the stable machine payload.
The mode never writes ratings, tags, comments, taxonomy, virtual
libraries, EPUBs, metadata.db, or custom columns; the review queue's
split handoff is a later slice (bindery's own reviewed
plan/check/split verbs shipped in bindery 1.44.0/1.46.0 are the path).

Requires bindery >= 1.43.0 (the quality verb) on PATH; optional:
everything else in CalibreQuarry works unchanged without it. Verified
live against bindery 1.46.0: a scratch-library EPUB grades B (85.0,
reflowable, confidence 0.84), and the second run answers from the
cache.

# 5.19.1 (2026-12-28): The cover fixes ride the vir-tui floor

Dependency floor bump, no CalibreQuarry code changes: `vir-tui>=2.14.1`
picks up the two live-smoke fixes for the placeholder cover grid --
kitty's real 297-entry row-diacritic table (a 7-character cycling stub
rendered covers as corrupted strips, rows 8+ re-decoded as rows 1-7)
and urandom-seeded Kitty image ids (the counter restarted at 1 per
process, so a second `--show-card` run replaced the first run's cover).
With this floor, `uv tool upgrade --all` pulls both fixes into the
installed tool.

# 5.19.0 (2026-12-28): The cover renders inside the card layout

The final architecture for #362's image slice, after the cursor-anchored placements failed their live smokes (the image anchored at stale grid rows, drew over the card text, and fought scrolling: three distinct failures over three attempts, each confirmed at the byte level by the four-agent wave). The Kitty protocol's `U=1` Unicode-placeholder mode is the correct primitive: the image transmits, then the card layout itself carries placeholder cells that render the cover as part of the text flow.

- **Beside-in-flow layout.** Each output row is the card line padded to card width, followed by that cover row's placeholder cells (U+10EEEE with row diacritics, the image id in 24-bit SGR foreground). The cover occupies cells IN the text flow: it scrolls with content, cannot cover text, needs no cursor codes, and the card lines keep their columns. Narrow terminals fall back to text-only (the reserved-block layout is gone; it was the approach that kept failing).
- **The placeholder cells** are emitted by vir-tui 2.14.0's `placeholder_lines`/`transmit_image_placeholders`; the cover is prepared once (one Pillow decode) and the transmission is skipped cleanly when images are unavailable (env unset, non-interactive, curses session): text-only card, gate notice on stderr.
- **Floor:** `vir-tui>=2.14.0`.
- **Tests:** targeted card/cover/adoption suites green; the placeholder grid's diacritics, id-color, and gating are pinned in vir-tui's own suite.

# 5.18.2 (2026-12-28): The cover sits beside the card

The mock-up layout for #362's image slice: on a terminal wide enough for the card plus the cover, the cover floats in the right margin at the same rows as the text (Brandon's sketch), instead of only above it.

- **Beside first, block as the narrow fallback, text-only last.** When `width + 2 + cover_columns` fits the terminal, the cover floats in the right margin at the same rows as the text. The reservation happens BEFORE the card prints (vir-tui 2.13.1's `reserve_rows`): the first beside smoke showed that reserving after the text anchored the image to a pre-scroll grid row, ~20 rows above the card. Narrow terminals keep the 5.17.2 reserved-block-above layout. The floor moves to `vir-tui>=2.13.1`.
- **Fields you asked about** (ISBN, LOC, pages, and the rest) were already in the card: `--card-fields publisher,pages,identifiers` for one run, or the `book_card.fields` section of the config to keep them. LOC/LCC renders under `identifiers` when it is in the book's identifier map.
- **Tests:** targeted card and cover suites green; CI runs the full battery.

# 5.17.2 (2026-12-28): Size the cover to the card and floor vir-tui at the dimension fix

From Brandon's live cover smoke (the render came out a full-screen giant occupying space without showing the cover properly): two fixes.

- **Upstream:** vir-tui 2.12.3 fixes the placement head: the payload's byte length went into the Kitty protocol's pixel-width field (`s`), so Ghostty scaled a 24-column cover to the whole screen. PNG placements now send no pixel fields at all (the terminal decodes them); raw RGBA requires `pixel_size=(width, height)`. The floor moves to `vir-tui>=2.13.1`, which carries the live-smoke corrections this slice needed: the restored `f=` comma (2.12.4: an edit had dropped it, the head read `f=100c=26`, and Ghostty rejected the whole transmission silently under `q=2`), the `a=T` display action (2.12.5: without the protocol's action key the image is stored but never displayed, exactly the "took up space but didn't show" symptom), and `place_image_block`, which owns the reserve-scroll-place dance so this package carries no raw cursor codes (the adoption tripwire stays green).
- **Here:** the row math folded the cell shape in: terminal cells are roughly twice as tall as they are wide, so the image's raw 2:3 pixel ratio against bare column counts reserved (and rendered) twice the intended height. The cover now renders at 26 columns x 20 rows (near 250px wide, inside the reviewed 250-500px band), and the card starts below it.
- **The placement dance and the scroll guard.** The cover anchors to the grid at the cursor, and newlines printed after a placement scroll the image away before the card draws, so the flow reserves the rows first, parks a DECSC mark, moves up, places into the block, and DECRC restores the card's start. A second live finding: a grid-anchored image scrolls with content, so when the reserved block plus the card would exceed the window the cover stays text-only instead of being pushed offscreen. The cover is prepared once (one Pillow decode shared by the reservation and the placement; the gate notice unchanged).
- **Root cause of the invisible render** (found by byte-dumping the wire): an earlier edit had dropped the comma after the protocol's `f=` key: the head read `f=100c=26`, one malformed token, and Ghostty rejected the whole transmission silently under `q=2`. The comma is restored and pinned by a byte-exact head assertion; the RGBA height key is also corrected to `v` (`h` is the crop height per the protocol).

# 5.17.1 (2026-12-28): Place the cover in its own rows and name closed gates

From the first live smoke test (2026-12-28): the cover's image data reached the terminal (Kitty ACKed the placement), but two placement bugs kept it invisible and noisy, both fixed here.

- **The card prints below the image.** The Kitty cursor does not advance after a placement, so the card text landed on the image's cells. `_place_cover` now returns the placed row count and `show_card` reserves that many lines, so the card starts under the cover.
- **The gate notice.** When `cover=auto` on an interactive run and something closed a gate, one stderr line names it: `VIR_TUI_IMAGES=1 is not set`, a non-interactive stdout, the missing Pillow adapter (with the install command), no cover file, or an adapter that produced nothing. A silently text-only card is never a mystery again; the notice is stderr-only and never reaches `--output` files.
- **Floor:** `vir-tui>=2.12.2` (the quiet placement head; without it the terminal's ACK echoed into the shell after the process exited).
- **Tests:** suite grew by 1: the env-gate notice names the exact gate on stderr and reserves no rows.

# 5.17.0 (2026-12-28): Render the book card's local cover on Kitty-graphics terminals

The image slice of #362, unblocked by vir-tui 2.12.0/2.12.1's optional Kitty graphics backend (#59): on a terminal that said yes, `--show-card` renders the book's actual local cover above the card.

- **The `cover` setting.** `auto` (default) renders when vir_tui.graphics' own gates pass -- the explicit `VIR_TUI_IMAGES=1` enable, an interactive stdout, and no live curses session -- and stays text-only everywhere else (pipes, redirects, CI, unset environments); `off` never renders. Unknown values are refused with the card's other settings.
- **The optional adapter.** Covers travel as PNG through vir-tui's `place_image(format=100)`; converting the library's JPEG cover is the documented optional Pillow adapter, lazy-imported -- without Pillow, an unreadable cover, or an over-bound conversion, the card quietly stays text-only. Covers are never fetched and the book is never modified.
- **Placement shape.** Above the card (the narrow-screen layout #362 describes; the beside-the-info wide layout is the follow-up), sized to 24 columns keeping the cover's aspect. The placed image persists deliberately -- a one-shot viewer leaves the cover to the terminal (scrolling or clearing removes it); hosts that own loops pair with `delete_image`.
- **Floor:** `vir-tui>=2.12.1` (the wire-format parameter the adapter needs).
- **Tests:** suite grew by 6 (test_card_covers.py): the setting's default and refusal, choose_fields preserving it, the adapter's Pillow-missing fallback, a real JPEG conversion with the aspect math (24 columns from 600x900 to 36 rows), and the garbage/oversize quiet fallbacks.

# 5.16.1 (2026-12-27): Drop the review-queue screen-reopen workaround

Housekeeping (#471, filed from the 2026-12-27 ecosystem unlock cascade): vir-tui 2.10.1 fixed `review_queue`'s session bug (it used to end in `curses.wrapper`, whose finally block runs `endwin()` on the live session; it now routes through `_with_screen()` and leaves the session active), so this repo's reopen-after-each-queue workaround is dead weight.

- **Fix:** `tui_common.run_review` is gone. It existed only to reopen the menu's screen after each queue call; the two batch review call sites now call `review_queue` directly, which draws into the open session and leaves it active as it found it.
- **Floor:** `vir-tui>=2.10.1` (the dropped workaround is what made pre-2.10.1 queues usable inside the menu; the floor now carries the dependency the code actually has).
- **Tests:** the existing batch review flows cover the direct call; no behavior change beyond the session lifecycle the fixed library now owns.

# 5.16.0 (2026-12-27): Record preservation receipts from write workflows

Needs cquarry 3.6.0 or newer.

- `run phase2`, `run flush` and `run recover --apply` take `--preservation-store PATH`: the verb appends preservation-event receipts for its completed work to a JSONL ledger you point it at (cquarry's `cquarry.preservation` contract, #460). Phase 2 records one `import` receipt per imported book from the byte identity it already verified before committing. Flush records one `metadata_only` receipt per changed, held or failed file. Recover records one `restoration` receipt per settled book at `--apply`, carrying the journal transaction id as the recovery reference and the journal's own recorded digests as byte identity. Nothing is recorded without the flag, unchanged flush files record nothing, and a receipt failure is a loud `ERROR` line that never changes the verb's exit code.
- The recovery error type comes from cquarry's public export instead of a private module, and the stale comment saying no public export exists is gone (#469). No behavior change.

# 5.15.0 (2026-12-27): Pick, review and format books in one command

- `--ids -` reads book IDs from standard input, so `cquarry --pick | cquarry --ids - --batch-add-tag X` needs no shell glue. It works for batch edits, every `run` verb with `--ids`, and `run edit --export` and `--plan`. `--book -` does the same. Empty or invalid input exits 2 and writes nothing (#454).
- `--from-pick` opens the book picker to choose the books for a batch edit or for `run edit`. Esc writes nothing and exits 0 (#454).
- `--template TEXT` prints one line per book in your own layout for `--search`, `--recent` and `--pick`, such as `--template '{id}\t{authors}\t{title} ({pubyear})'`. `{#label}` is a custom column. A template holds only field names and widths, and a value can't add a line or a column (#449).
- `--select`, with `--apply` on a batch edit, shows what would change in each book and asks before anything is written. If a book you leave out would change anyway, because it shares a name the edit re-spells, nothing is written (#448).
- A mistake in the `run edit` file no longer throws your edits away. The error is shown and the editor can open again with your text (#448).
- **Changed output:** the text of `--preview` and `run edit` shows what changed inside a value. Lists show added and removed names, long text is cut around the change, and a terminal colors the changed part. JSON is the same as before (#448).
- `cquarry run config` shows which library, settings file, plugin folder, theme and editor are in use, and why. It opens nothing and writes nothing (#451).
- `--columns --all-fields` also lists the built-in fields, with what you can search, sort by and pass to `--fields` (#451).

# 5.14.1 (2026-12-27): One way to choose books, and corrected docs

- Every `run` verb reads `--ids` and `--search` the same way. An error now names every unknown book instead of only the first, and says what a bad ID list should look like (#453).
- **Changed output:** `--format ai` writes series number 4 as `#4`, like the other listings, instead of `#4.0` (#453).
- The docs match the commands again. The specification covers `run edit`, `run refresh-sizes`, `--check` and JSON output on schema changes. The search guide explains `--fts-evidence`, and the companion guide covers the `check pdf-pair` options `--timeout` and `--quiet` (#428).
- The roadmap is a short table, and notes for 4.x programmers moved to the archive (#452).
- Internal cleanup: `integrate.py` is split by verb, annotation export sits with the other annotation code, and unused helpers and a check for cquarry versions older than 2.17 are gone (#450, #453).

# 5.14.0 (2026-12-27): Finish what a crash interrupted

Needs cquarry 3.5.0 or newer.

- A crash or power cut during any file change now leaves a record that `cquarry run recover` can settle. That used to cover replaced files and path repairs. Now it also covers covers, renamed book folders, trash, added books and `metadata.opf` files. If the database had already saved the change, `--apply` finishes the file work that was left (#459).
- Every write command that meets such a record names `cquarry run recover` and says when a record needs your decision. Some of them ended in a Python traceback (#459).
- `--quiet` works the same on every `run` verb: no plans or summaries, only errors, JSON and data you asked for. `convert`, `polish`, `cover`, `cover-source`, `merge`, `flush`, `backfill`, `backup-metadata`, `restore-database`, the catalog verbs, `customize`, `device`, `debug-tools` and `news` ignored it in places. Failed books are listed on stderr (#444).
- `cquarry run merge` says why a merge failed.
- `cquarry run add --automerge` reads the library once for the whole run instead of once per file (#446).

# 5.13.3 (2026-12-27): Reports that match what was checked

- `--vl-compare` and `--vl-report --vl-group` no longer empty an existing `--output` file when they stop with an error (#430).
- `--audit --check` says that a check it skipped wasn't run. It used to print "0 series" and "no discrepancies found" for work it never did (#431).
- `--fts --fts-evidence` lists the matching books without `--snippets`. Matches in outdated text are called unverified, no longer a "no-matches answer", and a list that is cut short says how many are missing (#438).
- `--stats` groups tags by the library's own hierarchy separator, not always by a dot (#437).
- `--search --format md --show-id` shows the ids. An unknown `--show-custom` column fails even when nothing matches. Contributed by @Pybsama (#443, #457).
- **Behavior change:** a CSV search without matches prints its header row to standard output, as it always did with `--output`. A script that tested for empty output should count the rows after the header. Also by @Pybsama (#443, #457).
- **Stricter arguments:** `--outdir` is refused where it did nothing, so only `--all-wings`, `--all-saved-searches` and `--exportlt` take it. Blank tags for `--add-tag` and `--remove-tag`, and a blank `run edit --export`, exit 2. `cquarry run -h VERB --help` shows the verb's page (#440).

# 5.13.2 (2026-12-27): Keep files and paths where you left them

- **Behavior change:** when `cquarry stamp pdf` writes a file but the check afterwards fails, the original goes back in place. Before, the changed file stayed although the command reported `STAMP_FAILED`. The backup is kept either way (#442).
- `cquarry stamp drive` checks the whole list before it stamps the first book. A blank value or an ISBN with a wrong check digit stops the run with exit 2, instead of failing halfway. `stamp pdf` and `stamp epub` refuse options that are only spaces (#442).
- `cquarry run refresh-sizes` no longer looks at files outside the library. A damaged path such as `..`, an absolute path or a link is skipped, as `--apply` already did, so the preview lists what would change (#432).
- `cquarry check pdf-pair` follows symbolic links like `check pdf` does. A blank `--json` is refused instead of ignored, and a run that is refused creates no folders (#441).
- A book whose publication date is Calibre's older "not set" value, `0100-01-01`, no longer shows as published in the year 100, and `reconcile` and `run flush` don't write that date into EPUB files. `cquarry validate` reports it like the newer value (#439).
- Plugins: actions passed as a generator are now written, where before the run reported success and changed nothing. `cquarry plugin verify` doesn't approve a plugin that edits its own files during the check. A blank backup folder is always a usage error (#434).
- The check that downloads only follow web addresses now also resolves relative redirects itself. Downloads weren't affected, because Python had resolved them already (#447).

# 5.13.1 (2026-12-27): Edit only the books and values you chose

- **Behavior change:** a blank `--search` or `--ids` on a `run` command is now refused with exit 2. Before, `cquarry run cover --remove-cover --search "   "` worked on every book in the library, so an empty variable in a script was enough. To name every book, write `--search true`. `cquarry --search ''` still lists the whole library, because it only reads (#433).
- `--ids " , "` is refused too, `--search` and `--ids` can no longer be combined when one of them is empty, and `cquarry run annotations --reindex --ids ""` no longer means the whole library (#433).
- `cquarry run edit --plan` keeps a book's series number when the plan changes its series but doesn't list `series_index`. It used to reset the number to 1 without saying so (#427).
- A blank `--vl-expect` is refused. It used to skip the check that the change is still the one you reviewed, and then write (#435).
- `cquarry run edit --plan` refuses a title, publisher or series with spaces around it, as it already did for authors and tags. A publisher or series of only spaces used to clear the field (#445).
- `--vl-import` reports a file that is nested too deeply instead of stopping with a traceback (#435).
- A test no longer writes to your real plugin list (#429).

# 5.13.0 (2026-12-27): Scoped reads and typed operation descriptions

- `cquarry --help operations` describes every read mode, write flag, `run` command and intake command in one form: a stable name, what it can touch, a JSON Schema of its options, and what its exit codes mean. It opens no library and runs nothing (#402).
- `cquarry_cli.scoped.ScopedLibrary` lets your Python code hand a program some of your books and nothing else. You choose the books; the program can describe the scope, list and page through the books, and read one. Answers carry no paths or book IDs, long text is cut, and the scope can only shrink when the library changes (#399). [The automation guide](docs/automation.md#give-a-program-only-some-books) has an example and the limits.
- A plugin's manifest can describe the output of a verb and give it a version. `cquarry plugin list --format json` then lists the verb as a typed operation, or says why it can't, without loading the plugin (#404).
- Verbs that a manifest describes are held to it. A verb can only use the capabilities its effects need, a verb that isn't described can only read, and `cquarry plugin verify` fails if the manifest and the code have different verbs. Plugins that describe no verbs work as before.

# 5.12.0 (2026-12-27): Review batches and run plugins in the TUI

- The interactive menu has a new Workflows section. **Intake Batches** lists the library's batches and takes one from staged files to the archived originals. It offers only the steps that the batch's status allows, shows every command it runs, and asks for a plain yes before a step that writes (#381).
- **Review the files** goes through a batch's open questions, such as possible duplicates, manual repairs and repairs that remove content. You accept or leave out each file. Your choices are shown before they are saved, the manifest keeps them, and it has to be signed again afterwards. Quarantined and changed files can't be accepted.
- **Decide the metadata** edits a curation plan without a text editor: set, clear, keep or put off each field, or settle whole books at once. It shows how other books by the same author are filed. The plan file is saved after every choice, so you can stop and continue later.
- **Plugins** lists installed plugins with their capabilities and approval. A plugin runs as a preview first, and applying the change needs a second yes and a backup folder. A plugin that changed since you approved it isn't loaded until you check and approve it again (#382).
- A plugin's manifest can now describe its verbs in `[verbs.NAME]`: summary, effects, options and how it selects books. The menu turns that into a form with checked values, and lets you choose the books by hand, by search or by virtual library. Plugins without it still work, with their options typed as on the command line. See [the plugin guide](docs/plugins.md).
- A refused duplicate keeps Bindery's error report in the manifest, so it is there when you decide.

# 5.11.0 (2026-12-27): Show a book as a card

- `cquarry --show-card ID` shows one book in a framed card made for deciding what to read: title, series, authors and the description. In a terminal the description keeps its bold, italic, underlined and struck text; lists, headings, quotes and paragraphs keep their shape everywhere (#362).
- Publisher, dates, tags, rating, languages, pages, formats, size, identifiers, reading progress, the book ID and custom columns are off by default. Turn them on for one run with `--card-fields tags,pages,#audience`, or for good in the `book_card` section of `~/.config/cquarry/config.json`. [The book card guide](docs/book-card.md) has an example with every setting.
- A long description is cut after 20 lines, and the card says how much is left. `--card-full` shows all of it.
- The card fits narrow terminals and wide characters, follows `--theme` and `NO_COLOR`, and has no colors in pipes or `--output` files. Control characters in a book's metadata are shown, never run.
- Covers aren't shown yet. `--book` works as before.
- The interface floor rises to `vir-tui >= 2.10.0`.

# 5.10.0 (2026-12-27): Show batch status and resume

- `cquarry run status --manifest FILE` shows where an intake batch stands: staging, vetting, approval, import, curation, Bindery, reconcile, validation and archiving. It names the next command and any decision you have to make, and it never writes anything (#379).
- Each stage and each book is `complete`, `accepted` (finished with a known leftover, such as a book without an ISBN that you decided to keep that way), `deferred`, `skipped`, `pending`, `failed` or `unknown`. Results are checked against the files and the library, so a stale one shows as `pending`.
- `cquarry run status` alone lists every batch in the library. `--staged RECEIPT` covers a folder before phase 1, `--book ID` shows one book, `--plan FILE` also checks a curation plan, and `--format json` with `--output FILE` exports the whole review.
- `cquarry run phase3 --resume` curates nothing and runs only the stages that failed, never ran, used other tool versions, or whose books changed since. The validator always runs.
- Phase 3 now records its validation result, the tool versions and the time of each stage in the import receipt. Errors in your other books are counted separately from errors in the batch.
- Phase 3 gives Bindery only the books that have an EPUB. A batch of PDFs no longer ends with "Bindery could not run".
- If reconcile is interrupted, `run status` finds the backup it took and prints the recovery command.

# 5.9.0 (2026-12-27): Preview and apply a whole batch's curation

- `cquarry run phase3 --manifest FILE --export-plan PLAN.json` writes the current values of every imported book to a file you fill in. Each field gets a decision: `set`, `clear`, `keep` or `defer`, with an optional note such as where you found an ISBN. Plans cover titles, authors, publisher, dates, series, tags, languages, comments, identifiers, the cover and custom columns (#378).
- `cquarry run phase3 --manifest FILE --plan PLAN.json` checks the plan and shows every change without writing anything. A plan is refused when a field has no decision, a value has the wrong type, an ISBN or a cover's SHA-256 is wrong, the library changed since the export, or the change would reach other books.
- Adding `--apply --expect PLAN_ID --backup-dir DIR` applies exactly that preview in one transaction and then runs the rest of phase 3. The import receipt keeps every decision, with the values the library held afterwards. The next export starts from it, so a field you deferred stays visible even if the book already has tags.
- If phase 3 stops while it is writing the curation, the next run finds out from the library whether the change was committed and corrects the receipt. This also covers `--answer-file` runs.
- `--answer-file` and the terminal prompts work as before.

# 5.8.0 (2026-12-27): Plan and stage intake folders

- `cquarry stage plan DIR... --workspace DIR` lists the book files in your download folders, with their sizes and digests, and plans a checked copy of each. It reads only, and `--output PLAN.json` saves the plan. Unfinished downloads, files that are still being written, empty or cut-off files and symbolic links are held and named with the reason (#377).
- `cquarry stage apply PLAN.json` copies exactly the planned files into a new dated folder and writes a `receipt.json` that maps each copy to its original. Files with the same name get their own names, and files with the same content are pointed out. A file that changed since the plan isn't copied. Run the command again to continue after an interruption.
- `cquarry run phase1 --staged RECEIPT`, `cquarry stamp intake --staged RECEIPT` and `cquarry stamp drive STAMPS --staged RECEIPT` work on that batch. They refuse to start if a file was changed, added or removed since. The manifest records which download each book came from.
- `cquarry stage check RECEIPT` compares a batch with its receipt, and `--accept` records edits you made on purpose.
- `cquarry stage archive RECEIPT --apply` moves the originals out of the download folders into the batch, checking each one first. `--manifest FILE` limits it to books that were imported. `stage apply --relocate` does both steps at once. Nothing is deleted or overwritten.

# 5.7.0 (2026-12-27): Stage and verify reconcile and flush writes

- `cquarry reconcile --apply` and `cquarry run flush --apply` no longer let Calibre, exiftool or djvused edit files in the library. The tools edit copies in `--backup-dir`. Each copy is compared with its original, and the library file is replaced only when nothing but metadata or the cover changed. If a tool fails, times out or damages a copy, the library file stays as it was (#386).
- Every file ends as `changed`, `unchanged`, `held` or `failed`, and the run exits 1 if any file is held or failed. The originals of replaced files and a `receipt.json` with digests stay in `--backup-dir`. Delete them once you're happy with the result; they take as much space as the files that changed (#386).
- **Behavior change:** files that can't be compared are now held. That covers FB2, FBZ, LRF, PDB, RTF, TPZ and AZW1 in `run flush`, and PDFs when `qpdf` or poppler is missing.
- A smaller library cover no longer replaces a better one inside an EPUB, MOBI or AZW3 file.
- Both dry runs list every file they would touch, the covers they read and the queues they add to. `run flush` now reads EPUB, MOBI and AZW3 files back and reports fields that still differ from the database. `--format json` adds `files`, `still_differs` and `receipt`.
- New command `cquarry run recover` lists writes that a crash or power loss interrupted, and `--apply` settles them. While such a record exists, cquarry refuses to replace, move or remove that book's files; those refusals now name this command.
- `cquarry check pdf-pair` no longer reports a PDF as changed when a tool only rewrote `1` as `1.0` or updated the date on a drawn form.
- The engine floor rises to `cquarry >= 3.4.0`, which records file replacements so that they can be recovered.

# 5.6.0 (2026-12-27): Compare two copies of a PDF

- `cquarry check pdf-pair SOURCE CANDIDATE` shows whether a stamped, repaired or replaced PDF still holds the source's pages. It compares each page's objects (contents, resources, boxes and annotations), the bookmarks and forms, every page's text, and rendered pages. It names pages that changed, moved, repeat or are missing, and it changes neither file (#380).
- Metadata changes are listed separately and don't fail the comparison. `--expect-changed 1` does the same for pages you replaced on purpose, such as a cover.
- The result is `identical`, `preserved`, `changed` or `unproven`. Only the first two exit 0. `unproven` means that no difference was found but the pages couldn't be fully compared, for example because `qpdf` is missing or the file needs a password. Matching low-resolution renders never count as proof.
- `--raster` chooses which pages to render (`none`, `sample` or `all`) and `--dpi` their resolution. `--json FILE` writes a receipt with both files' SHA-256 digests, the tool versions, and whatever wasn't covered.

# 5.5.0 (2026-12-26): Adopt cquarry 3.0.0 and add an FTS coverage check

- The engine floor rises to `cquarry >= 3.0.0`. Its genre distribution now maps only real tag paths, so the genre report drops its migration-window filter; a literal `untagged` tag still renders as its own node and the no-tags share keeps its own line (#421).
- `--fts --fts-evidence` reports whether the search answer can be trusted. Every indexed file in scope is hashed against its extraction; the outcome is `found`, `no_matches` (complete coverage) or `inconclusive`, with a status and reason for each format and the books named. Existing `--fts` output is unchanged (#422).
- `--fts --fts-evidence` accepts at most `--fts-max-books` books (default 500) and composes with `--restrict` and `--fmt`.
- Intake requires Bindery 1.36.1 or later, the release line whose expanded opt-in repairs the intake and post-import sweeps exercise (#423). A report's `inline_dead_font_faces_stripped` counter stays structural: only provably dead font-face blocks strip, so it does not ask for lossy consent.

# 5.4.0 (2026-12-26): Edit many books from a plan file

- `run edit --export FILE` and `run edit --plan FILE` edit many books from a JSON file, each with its own values, without an editor or a terminal. Both take `-` for a pipe, and `--fields` limits the export (#373).
- The preview runs the edits on an in-memory copy. It shows each change, the folders that would move, and any other book that shares a re-spelled tag, author, series or publisher. It ends with a plan id that `--expect` can hold the write to (#373).
- `--apply` writes the whole plan in one transaction or nothing. A plan is refused when books are missing, added or repeated, when a field or value is invalid, or when the library has changed since the export. `--format json` reports refusals with fixed error codes (#373).
- The editor form of `run edit` works as before.

# 5.3.0 (2026-12-26): Inspect, compare and manage virtual libraries

- `--list-all-vls` is a second name for `--wings`. The list now marks hidden, startup, empty and broken libraries, and `--vl-sort`, `--vl-visible` and `--vl-expressions` shape it. A broken definition is reported in the list; `--wings` used to crash on one (#369).
- `--vl-info NAME` shows a virtual library's definition, what it refers to and what refers to it, its books and recent additions. `--vl-summary` adds formats, size, top tags and metadata gaps. `--book` lists the virtual libraries that hold the book (#369).
- `--vl-report` shows how the virtual libraries you name, or all of them, cover the library: books in none, one or several, books only one holds, exact combinations, and overlap between pairs. `--vl-compare A B` splits two libraries into shared and separate books. Both write text, JSON or CSV and work with `--restrict`. If a definition is broken, the report says its counts are partial and exits 1 (#370).
- New commands manage virtual libraries: `--vl-edit`, `--vl-hide`, `--vl-unhide`, `--vl-order`, `--vl-startup`, `--vl-startup-clear`, `--vl-layout-reset`, and `--vl-export` with `--vl-import` for moving or editing many at once. Previews and receipts list the changed definitions, books gained and lost, and a plan id that `--vl-expect` can hold the write to (#371).
- `--vl-delete` takes several names. It now refuses while another definition or saved search uses the library, where it used to leave a broken reference. `--vl-rename` now updates those references (#371).
- The TUI's Virtual Libraries screen opens one library to browse, search and report on, and keeps its name and book count in every title (#372).

# 5.2.0 (2026-12-26): Describe read modes in JSON help and refresh the quickstart

- `cquarry --help json` has a `read_modes` map. For each read mode it lists the accepted formats, where output goes, the flags that modify it, the modes it combines with, whether `--restrict` applies, and what each exit code means. Flag entries also say whether they take a value, their number type, and whether they repeat. Existing fields are unchanged (#365).
- A new [automation quickstart](https://github.com/VirInvictus/CalibreQuarry/blob/main/docs/automation.md) covers JSON output, paging, sorting, empty results, exit codes and which commands write. The README and `--help read` show the common sorts, and the test suite runs the documented commands (#363).
- The PyPI page describes what the tool does and links to the project page and the CLI reference. Its README links work there too (#364).

# 5.1.0 (2026-12-26): Verify manifest seals and widen stamp evidence

- `run verify-seal --manifest FILE` checks a signed manifest without changing it. It exits 0 when the seal is valid and 1 when it isn't, and reports the approved and decision counts, the signature's age, the covered fields and any lossy repair without consent. `--format json` prints the same report (#344).
- Phase 2 accepts a Bindery repair only when it matches, byte for byte, the repair that phase 1 reviewed. If Bindery was upgraded in between and repairs a book differently, the error names both versions. Acquisition now needs Bindery 1.26.1 or later (#413).
- `stamp evidence` finds copyright pages whose file names don't say so, and pages that aren't in the reading order. When every other window is empty it checks each remaining document's text, and lists the pages it used in `copyright_scan_docs` (#361).
- `stamp evidence` reports the alt text of front-page images in `front_alts`, and reads the last six pages of a PDF whose front has no copyright evidence (#343).
- The main menu reopens on the entry you last chose. This needs vir-tui 2.8.0 or later (#341).

# 5.0.3 (2026-12-26): Preserve covers and originals when stamping

- Stamping an EPUB no longer shrinks its cover. Calibre's metadata writer recompresses the embedded cover and caps it at 2200 pixels, so every stamp now puts the original bytes of all files except the package metadata back before it replaces the book (#366).
- `stamp pdf` puts the original file back when a retry or the author-sort rewrite fails. All-digit titles such as `1984` verify, `isbn:` identifiers are read from EPUB 3 books, and values that start with `-` are passed safely (#357).
- `run phase1` and `run phase3` write their records under the library's `.agents/` folder. A library without `.agents/` that already has `.claude/manifests/` keeps using it (#342).
- `run flush` still normalizes the books it finished when a later group times out. In `run polish` and `run cover`, one failing book is reported as failed and the rest continue. The `run add` dry run plans `--automerge overwrite` and `new_record`, and a failed file no longer shifts later book IDs (#358).
- Reconcile no longer reports a comment as different because a paragraph contains a colon (#368).
- `plugin run` accepts a library folder in `--db` and `--library`. Plugin writes check the backup folder before looking for a running Calibre, and `context.network.fetch` refuses responses over 10 MiB unless the plugin passes a different `max_bytes` (#356).
- Manifests with wrongly typed approved paths are reported instead of crashing. A missing `fetch-ebook-metadata` leaves a download decision for phase 3, and `run phase1 --stamp` accepts titles, authors and files that start with `-` (#360).

# 5.0.2 (2026-12-26): Reject blank arguments and keep machine output valid

- `--restrict ""` is refused wherever `--restrict` is, including write commands, `--book` and `--notes`. An empty value used to skip that check and let the write run (#349).
- `--batch-set-tags`, `--batch-set-timestamp` and `--batch-set-series-index` refuse blank values instead of doing nothing and exiting 0. Unreadable dates and a bare `#` column label are refused before the dry run (#351).
- `run edit --apply` checks the backup folder and Calibre before it opens the editor, so a refusal no longer throws away your edits. Changing a series and its index together keeps the edited index. Unusable `$VISUAL` or `$EDITOR` values, blank `--fields`, files that aren't UTF-8 and wrongly typed values exit 2 (#347).
- `run restore-database --apply --format json` prints one JSON document. `run fts-index` prints JSON when no book matches, and reports a missing index on stderr. `run notes --apply` honors `--quiet` (#350).
- `--health --check` keeps the total book count and shows checks that didn't run as `null` in JSON or `not checked` in text. A partial check no longer reads stored format sizes it doesn't need (#345).
- In the menus, custom column prompts accept several columns, and a blank or separator-only answer cancels instead of clearing the field. Refused values show an error, not a traceback (#353).
- `--hierarchy-add` keeps categories that changed after the command started. An invalid `--vl-add` expression under `--preview --format json` reports a failed row (#359).
- Help lists `--apply` for `run edit` and names every help topic (#348).

# 5.0.1 (2026-12-26): Finish phase 3 when Calibre updates its trash timestamp

- Phase 3 records Calibre's `last_expired_trash_at` update when `calibredb` runs during reconciliation, instead of stopping after the files are already written. Only a timestamp that moved forward and isn't ahead of the current time is accepted, and only in that stage. Any other preference, book, format or cover change still stops the run (#412).
- `run phase3 --recover-reconcile DB_BACKUP` records a reconcile that finished before its evidence was refused. It needs the database backup that reconcile reported. The backup must match the catalogue recorded after the Bindery stage, and every file must read back in sync. The receipt is the only file it writes, and curation isn't repeated. The phase 3 error now prints this command (#412).
- CI also runs the suite with exactly the declared cquarry minimum. The minimum has been 2.23.0 since 5.0.0. New CLI tests cover an occupied rename destination, format preview and install, and publisher links restored from sidecars (#408).

# 5.0.0 (2026-12-26): Bind acquisition approvals and receipts to reviewed books

- Phase 1 records reviewed source paths, file identities, sizes, SHA-256 digests and Bindery evidence. Phase 2 verifies the full approved set before importing and runs approved repairs on temporary copies. The import receipt identifies the target library, new book UUIDs, reviewed and installed formats, and metadata outcomes (#375).
- Phase 3 verifies the committed receipt across the full target set, including already tagged books. It takes an out-of-tree database backup and format and cover backups, checks that Calibre is closed before each write stage, and records before and after format digests. Catalogue comparisons use cquarry 2.23.0 and report unknown coverage or changes outside the approved set (#376).
- Legacy manifests remain readable. Re-vet pending imports in phase 1. For already imported books, supply a reviewed association with library identity, per-book UUIDs and installed file digests. Phase 3 now requires `--backup-dir`.

# 4.31.4 (2026-12-26): Preserve EPUB structure and publication identity

- Preserve element-local Dublin Core namespace bindings when normalizing dates. Check changed XML before publishing the rewrite (#367).
- Verify that a recognized font-obfuscation declaration resolves to a stored resource declared as a font in its package. Report unknown, stale, malformed, and contradictory declarations for review (#383).
- Hold EPUB metadata writes when files declare protection, carry signatures or rights metadata, exceed inspection limits, or contain ambiguous members or packages. Reconcile and flush check EPUB siblings before a book-level embed. The EPUB stamper verifies a staged copy before replacing the original (#384, #385).

# 4.31.3 (2026-12-26): Reject blank write arguments and preserve intake review decisions

- Reject empty or whitespace-only entity scopes before a rename or removal. Reconcile and the four stamp commands refuse explicitly blank backup paths with exit 2 (#352, #355).
- Keep Bindery report paths tied to the original input files when the temporary directory has a symlinked parent. Phase 1 retains review decisions, and phase 2 can match and import the repaired file (#354).

# 4.31.2 (2026-12-25): Reject misplaced CLI modifiers consistently

- Close the modifier-ownership gaps in #346: `--check` belongs to `--health` and `--audit`; explicit zero and empty values count as supplied; `--sort-by` belongs to `--search`, while `--recent` stays ordered by addition date. Analytics refusals name the actual `--analytics pace` and `--analytics genres` modes. Subcommands retain their own argument scope.
- Regression tests cover misplaced modifiers, explicit default values and valid owning modes. The full local suite passes (2,053 tests), and CI passes with published dependencies and cquarry's upstream main.

Thanks to @Vuap12 for the contribution (#406).

# 4.31.1 (2026-12-22): Reconcile the docs against the shipped surface

- The six cross-doc contradictions close (#323): the README's stale "use the CLI for --facets/--categories" sentence now describes the TUI's Display menu; the spec's annotations row lists the v4.22 flags (`--user-type`, `--collection`, `--list-users/--list-types/--list-styles` with their unscoped-library note); the `--restrict` help topic names `--notes/--notes-show/--notes-search` and the unscoped discovery dumps; the `--help json` intake section no longer lists `-h/--help` as flags; `run overview`'s shared-flag line names `--backup-dir`; `reconcile --seed` is documented beside `--sample`; and the AGENTS/spec module maps carry the active top-level modules plus the 4.31 db_ops facade.
- The contracts file reads newest-first again (#325): the four bottom-appended release bullets (4.25 through 4.28) moved to their newest-first positions, a 4.23.0 bullet fills the gap, the em-dashes are gone from both contract files, the stale notes are pruned (the B023 claim and the dict/words/ghostscript skips reference code that no longer exists; the intake count now says ten), and the README's doc links are absolute GitHub URLs so PyPI renders them.

The help-surface tests pass unchanged (`--help json`'s intake flags are data, and the pinned assertions already tolerated the topic edits). Full suite green (2,061); the CI-pinned ruff and the formatter are clean.

# 4.31.0 (2026-12-22): Machine output everywhere and modifier ownership

- The run verbs speak JSON (#326's run half, completing the #307 contract): `create-library`, `restore-database`, `clone`, `fts-index` (status, plan, and the state verbs), `export` (plan and outcome), `catalog-epub`/`catalog-bibtex` (plan and outcome), `customize` (list-plugins wraps calibre's own listing; the plan and outcome), `debug-tools` (plan and output), and `device` (write plans and output) all emit through one shared emitter in `db_ops_common`, so stdout never mixes plain text with JSON. `--quiet` suppresses the plan decoration and summary lines on every verb this release wired (the plan payload itself stays, in both modes).
- Mode-specific modifiers are owned (#329): passing `--sort-by`, `--desc`, `--limit`, `--offset`, `--ids-only`, `--count`, `--fields`, `--facet-fields`, `--category-sort`, `--pace-granularity`, `--genre-depth`, `--user`, `--kind`, `--style`, `--sort-by-cfi`, `--meta-name/--meta-editable/--meta-display`, or `--user-category-member` to a mode that does not consume them exits 2 naming the owner instead of silently doing nothing. The modifiers whose parser defaults are truthy (`--pace-granularity`, `--genre-depth`, `--offset`, `--category-sort`) gate on argv presence, so an unflagged invocation never reads as supplied. `--id` stays un-gated: it is `--export-annotations`' documented scope flag, and the entity flags keep their dedicated door with its richer message.
- The seven schema preference verbs read their state at dispatch and close over plain values (#329): the `action(wdb)` closures no longer open a second live `CalibreDB` (a duplicate handle on a separate connection, and a live-disk read during `--preview`'s isolated snapshot). The preview summary counts are one shared `preview.schemawrite`-agnostic helper (`preview_summary_counts`), and the schema preview's JSON envelope carries the counts beside the plan.
- 13 new tests in `tests/test_sweep_4310.py` (the run-verb JSON shapes, the misplaced-modifier refusals with the owning-mode positives and the presence-gate semantics, the shared counts, and the schema JSON's #318 parity). Full suite green; the CI-pinned ruff and the formatter are clean.

# 4.30.0 (2026-12-22): The TUI catch-up and the editor verb

- The TUI catches up with the v4.9-v4.22 CLI surface (#324). The read prompts gain the modifiers the listings already took: Recent exposes `--show-id`/`--show-tags`/`--show-custom`, Catalog and Search accept comma-separated custom columns, Health offers fix suggestions, Audit takes duplicate rules, Wings counts books, and Pace Stats takes the granularity. The Edit Book menu gains Set Series Index, Set Custom Series Index, Set Tags, Set Timestamp, and Add Format From File; the Write menu gains Remove Entity, Set Author Sort (entity), and Set Link Map, all routed through new `writeops.op_*` executors (set-tags, set-timestamp, set-series-index, set-custom-series-index, add-format-file, set-author-sort-name, set-link-map) behind the existing write rails, with `--set-link-map`'s VALUE=LINK pair grammar extracted into a shared parser both doors use.
- `cquarry run edit` arrives (#330, Option A): the verb resolves `--ids` or `--search` read-only, writes a stdlib JSON buffer of the selected books, launches `$VISUAL`/`$EDITOR` (shlex-split; no editor guess, and a non-TTY stdin refuses with exit 2), validates the result (ids only select books, duplicate or unknown ids refuse, list fields must be arrays, `series_index` must be a finite float, the NON-NEGOTIABLES vocabulary is never editable), shows the per-field diff, and on `--apply --backup-dir` commits every change as one `run_write_batch` behind the closed-Calibre guard. Validation and JSON failures are clean exit 2s naming the problem; an unchanged buffer writes nothing.
- Schema writes speak JSON (#326's schema half): `--format json` works on saved-search, virtual-library, hierarchy, user-category, grouped-term, and custom-column doors across the dry run, `--preview` (the plan payload beside the typed rows, the setwrite envelope's shape), and `--apply`; any other `--format` value refuses with exit 2. `--quiet` silences decoration in every schema mode without suppressing the JSON payload.
- The dead code from #153's migration goes (#328): the 426-line unreachable pre-#153 dispatch block in `cli.py` (it sat verbatim after the `_READ_MODE_SPECS` loop's terminal return, carrying stale pre-4.22 call shapes) and the verified zero-caller helpers `gitops.is_repo` and `phase1._run` are cut; `writeops.op_remove_entity` stays because the TUI catch-up wires it immediately. `cli.py` shrinks by about a quarter.
- `--health` and `--audit` take selective checks (#331, Option A): repeatable `--check NAME` keyed to the health JSON's own check families, `--list-checks` answering before the library opens, unknown names exiting 2 with the valid list, unrequested collectors never running (the cover reads, the tree walk, the OPF streaming, and the FTS staleness scan stay cold), and a `checks_run` key in the JSON so a skipped check never reads as zero-findings.
- 23 new tests: the run-edit battery in `tests/test_run_edit.py` (the buffer round trip, the diff review, the rails, the null/injected/pubdate refusal shapes, and search/ids exclusivity) and the check-gating pins beside their audit siblings (unknown names exit 2, a selective run carries `checks_run` with the unrequested families null, the full run lists every family). Full suite green (2,061); the CI-pinned ruff and the formatter are clean.

# 4.29.0 (2026-12-22): Adopt cquarry 2.20.0

- The floor moves to `cquarry >= 2.20.0` (#333, absorbing #332's 2.19.1 notes-safety requirement) and `uv.lock` relocks in the same pass. The adopted write-edge semantics the host rides: `set_custom_column`'s COLLATE BINARY exact probe makes case-only writes re-case the shared row and preserves custom-series indices across re-cases (2.19.4); `saved_search_add` re-cases a case-variant entry instead of shadowing it and `saved_search_rename` refuses a rename onto a case-variant of a different entry; `add_book(dry_run=True)` and `dry_run()` raise at plan time on occupied repair destinations, symlinked `.caltrash`, and empty merge sources; `rename_entity` on series renumbers merged books to max+1 without the series preference; `move_book_from_trash` refuses symlink-carrying trash entries into the per-entry failed row; `backup_metadata` strips XML-illegal characters from sidecars and omits `dc:language` for language-less books; `get_categories` answers empty expressions for grammar-breaking identifier keys; and `plan_export` splits `/` brace-aware with post-truncation reserved-name guarding. The full suite runs green against 2.20.0 twice consecutively.
- The engine's lossless OPF diagnostics surface (#334, cquarry 2.20.0): `detail --opf`'s sidecar drift carries an `unrecognized` row when `parse_opf` did not consume a metadata tag (translator or contributor creators, unknown elements), with an empty db side (a restore will not carry it); and `run restore-database`'s plan and apply output names `unrecognized_meta` per tag with the affected book ids before the commit, beside the existing conflict findings.
- Restriction and user search compose at the AST level (#335): `--restrict` compiles once and the view carries the compiled query, so `evaluate_search` builds `restriction & query` (the engine's 2.20.0 `CompiledQuery` combinators) and the combined query's metadata (locations, virtual-library and saved-search refs, lazy-field use) is accurate, where candidate piping evaluated the user query alone and narrowed only its answer set. The CLI, the TUI's scope prompt, and the picker all pass the compiled query; a view built from a bare id set keeps the candidate-piping fallback.
- `stamp intake` validates before the scan (#322): the drive rails (`--apply` without an out-of-tree `--backup-dir`, an in-tree `--results`) and the tool checks (`ebook-meta` always, `exiftool` when the batch carries PDFs) run upfront as exit-2 setup refusals instead of failing after minutes of per-file spawns, and the scan prints `[i/N]` progress on stderr. `stamp evidence`'s `labeled_isbns` keeps format-prefixed labels (`EPUB ISBN`, `Print ISBN`, `Electronic ISBN`, `Hardcover ISBN`, `Paperback ISBN`, `Trade Paperback ISBN`, `Kindle ISBN`) whole and holds parenthetical qualifiers (`ISBN (EPUB)`, `ISBN (13)`, `ISBN (pbk.)`) inside the label, so editions stay distinguishable the way the page prints them.
- The write-flow fixture stops leaking into `$TMPDIR` (#312): `_TempDBCase` builds its database inside a per-test `TemporaryDirectory`, so `WritableCalibreDB.add_book`'s author and book directories clean up with the test instead of tripping cquarry 2.19.0+'s occupied-directory guard on every later run sharing `TMPDIR`.
- Test-gap pins (#321): `stamp intake` joins the outside-checkout help sweep (all ten intake commands), and gains negative coverage for missing/non-directory targets, non-978/979 ISBN-13 shapes, corrupt archives and malformed OPFs (failed rows, not crashes), and empty or unsupported-only directories; the phase-2 download segment pins that a stale non-`deferred_to_phase3` decision never suppresses an eligible download and that an ISBN-less book defers with a decision even when downloads are allowed.
- 17 new tests in `tests/test_sweep_4290.py` plus the in-suite pins above. Full suite green (2,015) on the 2.20.0 floor; the CI-pinned ruff and the formatter are clean.

# 4.28.1 (2026-12-22): The audit fix wave

- The write rails hold at every door (#304, #305, #308). `--set-from-opf` refuses `--preview` with exit 2 instead of silently ignoring it while `--preview --apply` mutated the database, and a locked database reaches the lock door instead of a traceback; `--set-link-map` now passes the NON-NEGOTIABLES refusal at both the collector door and the action, so `#reading_status`, `status`, and `date_read` (any spelling) refuse with exit 2 before anything opens; and a blank, whitespace, or absent `--backup-dir` is a usage refusal at `validate_backup_dir`, in `run_notes_write` before the "None" stringification, and in `preflight_write_rails` before the Calibre probe, so an in-tree destination is exit 2 even while Calibre runs.
- The manifest seal covers the per-file verdict and format (#310): a post-sign flip of either fails `verify_seal` (and `manifest.load`) until a deliberate re-sign, closing the path where flipping a quarantined file's verdict to `duplicate_refused` settled phase 2's duplicate gate without invalidating the HMAC. `validate()` refuses a non-object `lossy` or `import` block and a non-list `approved_for_import` with structural errors instead of dying at the seal door or in phase 2.
- The acquisition phases fail honestly (#320, #299). Phase 1's repaired-EPUB copy-back keys both sides of its inventory on `os.path.realpath`, so a symlinked TMPDIR ancestor no longer silently skips the copy-back; phase 2 reads a consent decision's file key with `.get` (a hand-edited consent without one reaches the clean refusal, not a KeyError), records vanished approved files as `manual_repair` decisions AND exits 1 naming them instead of a green exit 0; phase 3 prints bindery's stderr for any nonzero exit (a crash or signal is loud, exit 1 either way), and `dispatch_run` maps a phase bindery timeout to exit 1; `run flush` normalizes and size-syncs every chunk that embedded before a later `calibredb embed_metadata` chunk failed instead of stranding them unnormalized; and the phase-2 summary reads the backup back from disk, printing the on-disk name and byte size.
- `run add` plans what apply writes (#303): the `--empty` row is a pure dict planned once in the shared dry-run loop (the old eager plan opened `WritableCalibreDB` before the `--apply` rails, ran `add_book(dry_run=True)` twice, and missed the lock door), and explicit `--tags`/`--languages` overrides stamp onto every plan row so text and JSON show the effective values instead of the stale embedded ones.
- Machine output stays parseable (#307, #306, #301). `run refresh-sizes --format json` emits JSON alone (the human line moved to text mode) and `run notes --apply --format json --quiet` keeps its envelope, matching the dry run; prefix `--format/--apply/--backup-dir/--quiet` before `plugin` and `intake` verbs survive the parse: a permitted prefix flag the verb's tail did not set restores after it, so `--apply --backup-dir DIR reconcile` is no longer a silent dry run and `--format json plugin list` emits JSON (a tail value equal to the child default reads as unset, the one shape argparse cannot distinguish); and `--search --show-id` prefixes the text listing with `[id] ` exactly like `--recent` (the #234/#278 class, extended to the search door).
- A 0-match catalog retires its stale output (#316, Option A): `--catalog --output` on zero matches validates the destination (a refused target, the database or a directory, still exits 2 with nothing written) and then replaces any existing file with the empty header-only catalog, the #204/#265 stale-output rule this door had missed; spec 3.3's old "without writing a catalog" sentence carries the new contract. The help intercept reads `-h/--help` as an option request only (a value slot as in `--set-title 1 -h` and anything after `--` reach the parse), `run bogus --help` exits 2 with the unknown-verb error instead of the run overview, and bare `--book` counts as supplied for mode mutual exclusion, so `--stats --book` and `--book --stats` refuse identically instead of by table order.
- Intake and export hardening (#302, #314, #311, #313, #315, #309, #317, #318, #319). Corrupt EPUB DEFLATE members (`zlib.error`/`EOFError`) record a failed `stamp intake` row instead of crashing the batch and skip as damaged secondary documents without blanking valid `stamp evidence` fronts; placeholder ISBN-10s (`0000000000`, `0123456789`) can no longer bind as `isbn_bound` duplicates in `screen`; an exiftool failure in `stamp intake` is a failed row (the readback's new `raise_on_error` mode) instead of a silent skip, seeded authors corroborate against author/unroled-creator tokens only (a `<dc:creator opf:role="ill">` never vouches for a filename guess), and `isbn_snips`/`copyright_snips` decode HTML entities like `labeled_isbns` always did; `opf_apply` skips the `uuid`/`calibre` identity schemes (they polluted the identifiers table on every phase-2 download), `opf_isbn` continues past a malformed schemed ISBN, and an `isbn` field request always resolves (the inert `normalize_isbn` parameter is gone); the EPUB NCX `dtb:uid` sync compares entity-decoded attribute text so a uid with `&`/`<`/quotes converges instead of rewriting the archive on every pass, and the OPF prefix lookup scopes to the `<package>`/`<metadata>` openings so a removed child's binding cannot suppress the synthesis; `run add` spells leading-hyphen operands absolutely for `ebook-meta`, `run device` does the same for `ebook-device` targets, `run cover-source --timeout <= 0` is usage before the plan, and `run catalog-bibtex` catches a refused or unwritable destination as exit 2/1 instead of a traceback; BibTeX and the LibraryThing exporter treat the 0101/0100 unset-pubdate sentinels as no year (the exporter also honors `--quiet` on its empty note); the plugin host raises the named `ValueError` for a bare `NotesWriteOp` in `WriteGate.apply`, loads dotted manifest names and symlinked plugin homes, exits 2 for `plugin run` with no resolvable library, and a local `plugin add --force` runs the same removed-plugin detection as git sources; and the schema/set-write doors match preview and apply at the dry run (`--ids ""` and `--batch-set-title ""` refuse with exit 2, a duplicate VL or column add and a blank `--meta-name` refuse the plain dry run the way the engine refuses apply, `--quiet` silences decoration in every mode, `--from-manifest` targets validate against the library, `rolled_back` joins the per-verb totals, and the batch/preview catch lists take the engine's validation and integrity errors), while the TUI refuses `nan`/`inf` series indices, resets the terminal only after its last prompt, cancels a blank entity-note field, and labels the annotations export by its real output shapes.
- 72 new regression tests in `tests/test_sweep_4281.py` (one class per finding, each pinning the refusal or read-back the issue demanded, including every #320 sub-fix and the help-intercept gates), plus the updated 0-match catalog and stamp-intake fixtures. Full suite green (1,992); the CI-pinned ruff and the formatter are clean.

# 4.28.0 (2026-12-21): Preserve labeled ISBN evidence

- Each `stamp evidence` row now pairs the printed label and ISBN spelling in `labeled_isbns` (#298). It covers forms such as eISBN, E-book ISBN, and EPUB edition lines that include a copyright date. The field uses the existing scan windows, including EPUB copyright documents read by `--copyright-doc`.
- The pairs retain scan order and keep distinct labels for the same ISBN. They support review of ebook and print editions. The existing `isbn_snips` field is unchanged.

# 4.27.0 (2026-12-21): Add embedded-metadata intake stamping

- `stamp intake DIR` turns embedded titles and authors from incoming EPUBs and PDFs into a stamp plan without a separate map (#287). Preview is the default. Apply requires an out-of-tree backup and uses the existing EPUB and PDF stampers to verify each write.
- EPUB ISBNs need valid check digits, and ISBN-13s must begin with 978 or 979. Equivalent ISBN-10 and ISBN-13 forms count as one edition. Distinct valid editions leave the ISBN untouched and appear in the results ledger.
- Recheck coverage before dispatch. Report files without usable seed fields, unsupported formats and symbolic links as skips, and refuse a file that changed while its plan was being prepared.
- The README links to the Calibre tool chooser (#296).

# 4.26.0 (2026-12-20): Clarify reports and handle occupied add paths

- Recognize WeLib.gl and WeLib.org as `Z-Lib` provenance markers (#288).
- Show a direct total in text `--stats`, including with `--quiet`. The read help explains addition order in `--recent` and gives the existing search command for finding the highest book ID (#289).
- Report a clean failed plan row when the engine refuses an empty add because the book directory is occupied (#291).
- Show conflicting entity links and their selected values in restore preview and apply when cquarry supplies the findings (#292).
- Document why scripts should skip empty category search expressions. The category output formats keep their existing fields (#293).

# 4.25.0 (2026-12-20): Protect reviewed metadata during phase 2 imports

- Pass `run phase2 --no-download` to import with the reviewed metadata and defer all pending downloads to phase 3 (#290).
- A signed per-file download deferral now skips that file. Phase 2 records the outcome and links the existing decision to the imported book, so retrying does not queue it again. Eligible ISBN downloads still run after commit for callers who use neither form of deferral.

# 4.24.0 (2026-12-20): Annotation read coherence and the add_missing policy

- The annotation read doors resolve their request through one side-effect-free resolver (#277): `modes/annotations.py`'s `resolve_annotation_request` parses the `--user` `TYPE:` prefix, refuses a `--user-type` disagreement, evaluates the `--search` book scope, and represents an absent selection versus an empty one explicitly, with the zero-scope notice returned for the caller to print. Both read doors and the parser table now share that one path, and the export door consequently refuses a qualifier disagreement before its render-path refusals (discovery/format/collection), the same order search mode always had: `--export-annotations --list-users --user local:viewer --user-type web` now exits 2 where it exited 0 (the refusal texts are byte-identical; only the order moved).
- A focused annotation read never hydrates the catalogue (#273): a single-book search or export resolves its title through the engine's indexed `get_book`, and an empty result resolves nothing at all, instrumented in the tests; a broad result retains the batched catalogue read the issue allows (the engine's `list_books` filters over that same catalogue read, so it saves nothing here, the recorded reason the projection pretense was rejected in review).
- `run add` gains the `add_missing` duplicate policy (#276, the approved Option A): a matching book gains the incoming formats it lacks through the engine's reuse-only merge, and a colliding format skips with its bytes preserved. The dry run projects add versus skip per row (`would add its EPUB` / `would be skipped: EPUB already registered`), and the apply re-checks the LIVE formats through `catalogued_format_path` on the write handle, whose connection sees uncommitted batch rows, so a format an earlier row of the same pass merged in reads as registered. The apply summary carries `skipped` (JSON key and text). The shipped meaning of `ignore` is untouched.
- `stamp evidence` widens on empty one more way (#280): when the ISBN and copyright scans both come back empty after the front window, the last-two tail, and the copyright-name arm, one arm reads EPUB spine documents whose file name carries a split-numbered fragment (the live shape: a `dummy_split_NNN` conversion artifact carrying the copyright page's ISBN block, the Rare Coin Score miss) and lists them in the row's new `split_docs`.
- The sidecar OPF drift compare reads through the engine's `parse_opf` (the bindery sweep's fold into #283 item 4): one grammar, one maintenance point. The fold's narrowings, recorded: a metadata-less sidecar is now an `invalid OPF` drift row (it silently compared nothing before); a sidecar with multiple isbn-scheme identifiers compares the engine's dict answer (last wins) where the hand-rolled scan compared the first; and a stamped `calibre_book_id` from another book is a `calibre_id` drift finding on the read side, the read-side mirror of the write path's foreign-stamp note.
- The run-add verb page, the spec's run-add row (vocabulary and the apply JSON keys), and the stamp-evidence documentation (spec row and the companion guide) carry the new surfaces; `docs/programmer-contracts.md` records the resolver, the hydration shape, the add_missing seam, and the fold's narrowings.
- 12 new tests (the resolver doors, the qualified-user search, the instrumented hydration shapes, the add_missing plan/apply/pass battery over a real writer, the split-arm pair, the copied-sidecar drift finding), and the audit-wave pins re-verified. Full suite green (1,899).

# 4.23.0 (2026-12-20): cquarry 2.18 adoption

- Floor bump: `cquarry >= 2.18.0` (issues #282/#283; uv.lock relocked in the same pass). The ride-along engine changes are recorded in spec.md's floor history: `list_books()` text sort keys fold case/accent and sort blank builtin values last (ordering output changes for mixed-case libraries through `picker`/`export`/`restrict`), `tag_rollup_ids()`/`tags_to_tree()` keep empty-level values as one opaque node, `strip_html()` keeps literal `<` text, `restore_database()` scans at every depth and skips sidecars whose OPF Calibre id disagrees with the folder suffix, `backup_to()` gained `leash=` and raises under a held lock, the export planner resolves any `#` reference, and trash verbs refuse symlinked roots.
- The genre breakdown renders the engine's `GenreDistribution` honestly (#283, cquarry 2.17.2): the depth split follows the tags category's own separator (`genre_distribution` reads it since 2.17; the old hardcoded dot count misleveled separator-configured libraries), the synthetic no-tags bucket renders from the engine's `.untagged`/`.total` attributes on its own line and in the JSON payload, and a literal `untagged` tag keeps its real node. The "untagged"-rooted tree case counts node membership (any tag at or below the name), not leaf membership, per the review finding, and level and label split through the engine's own components reader.
- The series report and audit carry the engine's compact missing-index runs (#283, cquarry 2.17.2): `2-2999` instead of a list the engine silently caps at 1000 entries. The JSON rows keep `missing_indices` (historical shape) and add `missing_runs`; the audit CSV's series-gap line carries the runs.
- The restricted view gains a scoped annotation count (#283): `search_annotations_count` mirrors the row search's scope intersection and rides the engine's 2.18.0 count keywords (`annotation_search_count` with `book_ids`/`user_type`/`user`/`annotation_type`/`ignore_removed`, upstream #212). A tested seam: the CLI's count renders already hold the rows, so no render changed.
- `--set-from-opf` surfaces the sidecar's Calibre book id (#283): `parse_opf` exposes the stamped id the engine's recovery scan matches folders by, and a stamp from another book prints a NOTE in the dry run and at apply (stderr, both phases) naming the disagreement. Never a refusal: transplanting a reviewed OPF cross-book is supported flow (the uuid round-trip contract).
- BibTeX abstracts escape the angle brackets (floor-ride fallout): `strip_html` keeps literal `<` since 2.17.2, and an unescaped `<` or `>` renders as an inverted exclamation under OT1 fonts, so both ride math mode.
- 9 new tests (the genre adoption battery: separator depth, the untagged attributes, the literal-tag node, the untagged-rooted tree, the unclean-path honesty; the gap runs JSON/text pins; the scoped count override; the transplant note), the three seam classes version-gated per the floor-pin convention, and the floor-history record verified clause-by-clause against the engine source in review. Full suite green (1,887).
- An upstream observation recorded during review, not fixed here: cquarry 2.18's genre emission walk cannot reach an unclean path's opaque node (its `rpartition` parent is never pushed from the root), so such tags silently contribute no share; the frontend renders whatever the engine emits and never fabricates a path.

# 4.22.1 (2026-12-20): The audit fix wave

- The annotation read surface can no longer widen a resolved filter or strand a stale file (#265, #272): a zero-book `--search` scope now validates the request and serializes its empty form (`[]` on stdout, a replaced `--output`) instead of a bare success; the markdown/text export re-read passes the effective user type, so a `--user local:name` filter no longer re-includes the same name's other-type rows (the distinguishing shape is a local and a web annotation sharing one user name); and a `--collection` export intersects its explicit `--id` with the `--search` book scope, so an expression that excludes the named book emits an empty envelope instead of that book's rows.
- The native dry runs read the intended database on any path (#266): the maintain report, `run refresh-sizes`, and the `run annotations` doors open SQLite through the encoded file URI the sidecar backup already used. A raw f-string read `#` and `%` as URI syntax, so a library under `Shelf #2` reported integrity OK for a zero-page database and `refresh-sizes` failed with `no such table: data`.
- `run annotations --reindex`'s plan count honors `--ids`, and the plan names the rebuild's real blast radius (#267, plus the review finding): the dry run counts the scope in SQL instead of printing the library-wide total as scoped, the JSON plan carries a `rebuild_scope` key (`books` on engines that scope the rebuild themselves, cquarry 2.17+; `library-wide` on older floors, where `--ids` limits only the reported count), and an `--ids` flag on import refuses at the door before the payload is read (remove already refused it).
- `run notes --set-note` refuses the engine's delete sentinel (#269): an exactly-empty document (zero-byte file or empty stdin) is a usage refusal naming `--remove-note` instead of a silent delete-and-retire plan, and a non-UTF-8 document produces one stderr error with exit 2, never a traceback.
- `run maintain` honors `--no-fts` end to end (#270): an excluded sidecar is never opened by the report, so an unreadable sidecar no longer blocks a catalogue-only pass (the report says "excluded"), and a mutating pass snapshots the sidecar into the same backup directory before the engine runs: the VACUUM reaches it and the default-on ANALYZE writes `sqlite_stat1` through the engine's writable ATTACH (the review finding), so both pre-write snapshots land and both open.
- The raw-array import pre-check applies the engine's own timestamp rule (#271): `datetime.fromisoformat` is the engine's `_annotation_datetime` parse, applied at plan time, so a dry run can no longer plan an import the apply would refuse after the backup.
- Non-finite series indices are usage refusals at every CLI door (#275): the two `type=float` flags parse through a finite-float argparse type, the four collector doors add `math.isfinite` checks, and no plan JSON carries bare `NaN`/`Infinity`. The engine's independent post-preflight guard stays.
- `--recent` renders the content modifiers it already accepted (#278): `--show-tags` rides the catalog semantics (the whole tag block instead of the rating stars; the default keeps the historical first-tag-plus-stars shape), `--show-custom COL` appends the search listing's `<column: value>` suffixes and carries the columns onto the JSON rows, and an unloadable column exits 1 like the search/export siblings. Ground-truthed while fixing: search mode itself renders `--show-custom` but never honored `--show-tags`; that gap is catalog's shape, unchanged here.
- `stamp evidence` accepts `--db` (#279): the sibling intake convention (SUPPRESS default) reaches the output guard `execute` already read, so dispatch briefings stop carrying the sibling assumption.
- `run sign` gates the seal on lossy-consent coverage (#281): pending lossy-flagged files whose consent decisions were deleted instead of resolved refuse with phase 2's all-or-nothing text BEFORE the signature act (the batch-40 shape the shadow audit caught after the fact). The already-applied `--apply-lossy` mint shape still signs, and the gate reads decision payloads with `.get`, so a hand-edited entry without a file key reaches the clean refusal instead of a KeyError.
- Docs: the release procedure's pre-push check is now a literal diff of the extracted entry against the tag message, which the v4.22.0 tag's duplicated title block fails (verified against both observed shapes) (#268). The `--as-html` help, spec row, and regenerated CLI reference describe the engine's HTML export with `calres://` attachments inlined as data URLs instead of "stored HTML verbatim" (#274), and the README plus the search-and-reporting and library-maintenance guides carry an annotations-and-entity-notes walkthrough: finding entity ids through `--categories --format json`, the collection round-trip, and the notes rails.
- No cquarry floor change: everything consumed ships in the standing >= 2.15.0 floor. 33 new tests (the audit-wave pins: zero-scope serialization, the filter-widening regressions, the scoped reindex counts per engine semantics, the empty-doc and decode doors, the finite-index doors, the FTS report/backup behavior, the punctuated-path reads, the sign gate's three shapes, the recent modifiers, the `--db` parse), the reindex-wording pins updated to branch on the engine's scoped-rebuild semantics, and one maintain test corrected in review (the ANALYZE arm snapshots the sidecar too). Full suite green (1,878).

# 4.22.0 (2026-12-19): Native annotations and notes surfaces on the shipped engine tiers (issue #188)

- `--search-annotations QUERY` (new read mode): ranked FTS5 search over the library's annotation index through the engine's `search_annotations` (the built-in unicode61/porter tokenizers keep `annotations_fts` and its stemmed sibling fully queryable outside Calibre, unlike the full-text-search.db side). Filters: `--id` (one book), `--user`, `--kind`, `--user-type local|web`; `--snippets` attaches the match context; `--no-stemming` searches exact word forms; `--format json` + `--output` per the read contract (the JSON rows carry the annotation row id, the identity, book/title/format/user/kind, the raw rank, and the extracted text). `--restrict` scopes the hits through the view's new `search_annotations` override (book-id intersection), and the `--search` pairing scopes by expression exactly like `--exportlt --search` (the pairing table gains the annotations surfaces; three modes still refuse).
- `--export-annotations` deepening: the discovery dumps `--list-users`/`--list-types`/`--list-styles` (library-shape reads like `--trash`, `--restrict` does not scope them; JSON per the read contract), `--collection` (the `calibre_annotation_collection` v1 envelope for one explicit `--id`, built by the engine's own `export_annotations_collection`: entries assemble from the stored `annot_data` -- the ISO timestamp the schema requires, never the epoch float the table column carries -- and tombstones never enter, so this branch's own `--remove-ids` cannot resurrect on re-import; the host adds the one policy the exporter does not enforce, the schema's local/web user vocabulary, so other device user types skip exactly the way the import validator would refuse them; `--style` refuses beside it, the exporter has no style dimension; the export re-validates through `validate_annotation_collection`), and the explicit `--user-type` filter (composes with `--user`'s optional type prefix; a disagreement refuses, exit 2). The `--search` pairing scopes the export to the matching books through the engine's `book_ids` parameters.
- The entity-notes read surface: `--notes [FIELD]` lists every note as field/item/display-name/timestamps (`list_entity_notes`; an orphaned note whose entity row was deleted shows with no name, the cleanup queue stays visible), `--notes-show FIELD ITEM_ID` prints one note's document (the engine's HTML-to-text export; `--as-html` emits the stored HTML verbatim; a missing note exits 1), and `--notes-search QUERY` runs the engine's case- and accent-folded scan over `notes.searchable_text` (`--field` scopes to one field, `--snippets` attaches context). All three are library-shape (entity notes hang off fields, not books), so `--restrict` refuses them; `--as-html` and `--field` are modifier-ruled to their owners.
- The write verbs: `run annotations` takes exactly one action: `--import-book`/`--import-format`/`--import-file` (the payload is a collection v1 object, validated with the engine's own import validator, or a raw annotation array with a structural pre-check; `-` reads stdin; an unknown book, a malformed payload, or a half-specified import is exit 2 before anything opens), `--remove-ids ID[,ID...]` (the annotation row ids the search JSON and exports carry; unknown ids refuse, exit 2), or `--reindex` (the engine's rebuild is library-wide over both FTS tables; `--ids` limits the reported count, and the help, plan, and report all say so). The dry run plans read-only over a `mode=ro` connection and never writes; `--apply` takes the full rails (closed Calibre, out-of-tree `--backup-dir`) and runs ONE engine call (`merge_annotations`/`delete_annotations`/`reindex_annotations`), the engine's typed refusals exit 1 with the cause.
- `run notes` sets or removes one entity note through the notes seam shipped in 4.21.0 (`writeops.NotesWriteOp` over cquarry's `NotesWriter`; the engine dispatches through Calibre's own interpreter behind a whole-tree `.calnotes/` snapshot): `--set-note FIELD ITEM_ID FILE` (`-` reads the document from stdin; HTML or plain text, stored verbatim) or `--remove-note FIELD ITEM_ID` (the engine's empty-doc delete-and-retire). The dry run renders the engine's own preview rows; `--apply` demands `--backup-dir` at the verb door (the snapshot lands there; the seam's closed-Calibre guard and verify hold), and a directive naming a FORBIDDEN_COLUMNS label refuses at the door (exit 2) like every column write. This is the issue's own proposed verb shape minus the calibredb subprocess: the native seam shipped after the issue was filed and made the wrapper obsolete.
- TUI: Annotation Search joins the Export section and the Entity Notes browser (list/show/find) joins Display, both read-only over the existing capture/pager plumbing.
- Help: the run overview stages both verbs in library operations, `run --help annotations|notes` render the per-verb pages, `--help json` carries them with their contracts (31 run verbs), and the read topic names the new modes; `docs/cli-reference.md`'s overview paste is regenerated and spec.md's modes table carries the surfaces.
- No cquarry floor change: every consumed API ships in the standing >= 2.15.0 floor (the annotation FTS pair, discovery, and notes reads predate it; the notes write seam IS 2.15.0). 47 new tests (`tests/test_parity_188.py`: the search/scoping/discovery/collection battery, the notes read modes, the verb doors, the apply rails over a faked writer, the seam routing, and the help pins), the structural pins (`test_refactor_153`'s table and modifier-rule orders, `test_help`'s backup-verb set) updated in the same pass. Full suite green and the live-seam drill ran the verbs against a scratch calibredb library.

# 4.21.0 (2026-12-19): The notes.db write seam behind the write rails (issue #113 seam 3)

- The plugin host exposes cquarry 2.15.0's opt-in `cquarry.writenotes` tier as a gated host seam, the last of issue #113's three seams: `PlanGate.plan_notes(normalize_colnames=..., nfc_normalize_docs=..., set_notes=[...], repoints=[...], gc_resources=...)` builds a `writeops.NotesWriteOp`, `WriteGate.dry_run_notes(db_path, op)` previews it, and `WriteGate.apply_notes(db_path, op, backup_dir=...)` applies it. The notes sidecar cannot ride the metadata.db batch: the engine dispatches every op through Calibre's own interpreter (a shipped `calibre-debug -e` runner, because the `notes_fts` triggers tokenize through Calibre's compiled C `calibre` tokenizer, which makes a pure-stdlib writer structurally impossible), behind a whole-tree `.calnotes/` snapshot. So `WriteGate.apply()` refuses a `NotesWriteOp` outright and the notes sibling carries the rails instead: the out-of-tree backup directory (mandatory, validated like every write door) receives the engine's timestamped snapshot, the closed-Calibre guard holds, exit 0/1/2, and a read-back verification mismatch exits 1 with the retained snapshot's `NotesWriter.restore()` path instead of a pretend-clean failure (the writes landed; auto-restoring could destroy newer Calibre-side data, the engine's own rule surfaced verbatim).
- The door: explicit `set_notes`/`repoints` directives naming a FORBIDDEN_COLUMNS label (`#reading_status`, `status`, `date_read`) refuse at the plan door like every column write; an op with nothing in it refuses too. The whole-sidecar maintenance passes (NFC doc rewrites, colname normalization, resource GC) are exempt: they target the sidecar, never a column value, so a note documenting what a protected value means stays normalizable. An honest no-op (maintenance over an already-clean sidecar) reports `nothing to write` and takes no snapshot. `quiet=True` suppresses the per-op report for JSON callers.
- No CLI verb this release: the seam is the plugin surface (quality_check's deferred `fix_normalize_notes` sequences behind it in cquarry-plugins per the crosswalk), and #214's `--preview` covers metadata verbs only. The gate-side `dry_run_notes` is the apply-time preview (it rides the write gate, so it needs an `--apply` pass); a plugin's own dry-run report previews rail-free through its read seam instead (the engine's `NotesWriter` over `context.db`, the same no-rails read). The user-facing notes and annotations surfaces stay #188's lane. Additive methods, no api_version bump: a plugin floors `requires.calibrequarry >= 4.21.0`.
- Floor bump: cquarry >= 2.15.0 (the `cquarry.writenotes` tier; 2.16.0's `book_dir_path` is not consumed here). 20 new tests (the door on every floor -- the backup-dir refusal, the in-tree refusal, Calibre running, a probe failure, the fail-closed missing-binary path -- the plan-time engine refusals as exit 1 with the cause, the non-dict door refusal, and the fake-dispatch apply battery: write + verify + out-of-tree snapshot, quiet, the honest no-op, the dispatch-failure auto-restore), full suite green (1,798 tests), and the live-seam drill over a scratch calibredb library with real calibre-debug dispatch (real FTS triggers, the real closed-Calibre guard) passed.

# 4.20.1 (2026-12-18): Same-day preemption notes survive the staging move

- The `#19` preemption-note mirror (`_note_preempted_lossy`) matches across the staging move (issue #260): the deep-stamp wave's step 5b promotes a file from the vetting tree into `completed/`, its abspath changes between the same-day mints, and the abspath-keyed lookup silently missed, so the note never fired on the common vetting-then-re-mint shape (batch 38's live case). The abspath match stays primary; a moved file falls back to its basename, and only when the basename is unambiguous on both sides (exactly one same-day pending candidate, exactly one clean fresh read) and no consented record claims the name: an ambiguous basename never guesses, a possibly-false note is worse than a missing one. A note earned through the fallback names both paths and says it matched by basename, so the durable record stays honest about the identity claim.
- The `_LOSSY_REPAIR_MARKERS` comment names bindery's real home (issue #250): the derived `LOSSY_FIX_MARKERS` frozenset has lived in bindery's `_repair_options.py` since bindery #69, not `cli.py`. The issue's optional identity test against bindery's set was declined: bindery is not importable in any environment this suite runs on (the gate interpreter's user site carries the engine only), so the test would skip everywhere and assert nothing; the members were verified member-for-member against bindery's checkout instead.
- No cquarry floor change, no write-path change: the mirror is record-only. 3 new tests (the staging move, the ambiguous-basename refusal, the consented-twin suppression; the staging-move test fails on the unfixed source), full suite green (1,778 tests).

# 4.20.0 (2026-12-18): Entity scoping, custom-column entity kinds, and the slice-E leftovers (issue #186 slice E)

- `--rename-entity`/`--remove-entity` accept `#label` custom-column kinds (the engine's normalized custom-item editor; text, series, and enumeration columns; the `#reading_status`/`status`/`date_read` NON-NEGOTIABLES labels refuse at the door like every column write).
- Both entity verbs scope: `--entity-ids ID[,ID...]` validates against the catalogue (unknown ids abort before anything opens, the set-mode precedent) and `--entity-search EXPR` resolves read-only through the engine (the `--from-search` precedent); exactly one scope, the flags refuse to travel without their verb or together. A scoped rename moves only the selected books' links and leaves the rest of the library untouched; a scoped removal keeps other books linked.
- `--rename-entity` gains `--entity-split` (the custom-item/tag `split_multi` switch) and `--entity-series-preference` (`use_series_preference`, index assignment on series splits and merges), mapped verbatim to the engine parameters. `--remove-entity` is repeatable: several entities remove in ONE `batch()` pass.
- The slice-E leftovers: `--set-author-sort-name NAME SORT` (the AUTHOR ROW's sort key, recomputing every linked book's `author_sort`) and `--set-link-map KIND VALUE=LINK[,VALUE=LINK...]` (entity links; an empty LINK clears; unknown values raise, never vanish); plus `run refresh-sizes`, the stored-size resync through the engine's `refresh_format_sizes()` (the dry run counts and lists the rows disagreeing with the disk, read-only; `--apply` behind the full rails).
- PlanGate: `plan_remove_entity` gains `restrict_to_book_ids` (mirroring `plan_rename_entity`), and a `#label` kind forwards at the gate. Additive, no api_version bump. No cquarry floor change (the scoped custom-item APIs ship in 2.13.0). 12 new tests (scoping, doors, multi-removal, label kinds, the two setters, refresh-sizes via the suite's run-verb battery, and the gate forwards), full suite green, live smoke covered scoped renames, the search scope, multi-removal with final-link pruning, and the two setters on a scratch calibredb library.

# 4.19.0 (2026-12-18): Virtual-library CRUD on the engine wrappers and the schema-verb completion (issue #186 slice D)

- Migrate `--vl-add`/`--vl-delete`/`--vl-rename` onto cquarry's typed `virtual_library_*` wrappers (issue #186, the direction-4 migration off schemawrite's raw read-modify-write `set_preference("virtual_libraries", ...)` dance). Gains: the expression validates UPFRONT (the dry run compiles it against the real library, exit 1 with the parser's cause; the engine revalidates against the candidate table at apply and preview), the `*`-prefix reserved for temporary GUI virtual libraries is refused, and `virtual_lib_on_startup`, `virt_libs_order`, and `virt_libs_hidden` sync inside the engine's transaction on every add-over-rename, rename, and delete. `--vl-replace` opts into overwriting an existing name (the wrapper's `replace=True`; without it a duplicate refuses, exit 1), and the modifier alone refuses at the `--confirm-remove` door. The dry run's exit-2 existence checks are unchanged, and the migration's observable outcomes are pinned by the extended parity test.
- `--set-column-meta LABEL` updates a custom column's schema metadata (`--meta-name`, `--meta-editable YES/NO`, `--meta-display JSON`, at least one required; a NON-NEGOTIABLES label refuses at the door; a missing column refuses at the dry run) through the engine's `set_custom_column_metadata`.
- `--user-category-add NAME` with repeatable `--user-category-member 'SEARCH@LOCATION'` and `--user-category-remove NAME` manage Calibre's user categories, and `--grouped-term-add NAME LOC[,LOC...]` / `--grouped-term-remove NAME` manage grouped search terms, all through the engine's typed `set_preference` validation: the whole map is shape-checked before anything lands, a malformed stored row is refused (never coerced), and a duplicate add is an honest already-so. All five verbs ride the schema rails (dry-run default, `--apply` with the closed-Calibre guard and out-of-tree backup, exit 0/1/2) and render the preference diffs through #214's `--preview` free.
- Help surfaces render from the live parser; the bare overview is unchanged. No cquarry floor change (every wrapper ships in 2.13.0). 10 new tests (the extended parity battery + the new-verb pins), full suite green, live smoke covered the ParseException door, the replace path, and the two preference writers on a scratch library.

# 4.18.0 (2026-12-18): Metadata setters on the write and set doors (issue #186 slice C)

- Single-book setters (issue #186, calibredb set-metadata parity): `--set-tags BOOK_ID "T1,T2"` (full replace, the complement of the append/remove pair), `--set-timestamp BOOK_ID DATE` (the addition date), `--set-series-index BOOK_ID NUM` (the bare index setter; the book must already belong to a series), and `--set-custom-series-index BOOK_ID LABEL NUM` (a custom series column's index; the book must belong to that column's series, and the `#reading_status`/`status`/`date_read` NON-NEGOTIABLES labels are refused at the argument door like every column write).
- Set-mode counterparts: `--batch-set-tags "T1,T2"` (full replace over the target set), `--batch-set-timestamp DATE`, `--batch-set-series-index NUM`, and `--batch-set-custom-series-index LABEL NUM`. All four ride the same action factories, the same FORBIDDEN_COLUMNS chokepoint, and the same one-`batch()` rails as the existing batch verbs; `--preview` renders their per-book diffs for free because the engine's preview whitelist already covers all four setters.
- PlanGate completion (issue #186 direction 5): `plan_set_tags` (full replace), `plan_set_timestamp`, `plan_set_series_index`, `plan_set_cover_image` (the real-image writer -- the file's bytes become `cover.jpg` per the engine's naming law, `has_cover` following -- which the boolean `plan_set_cover` flag-toggle always deserved beside it), and `plan_remove_cover`. Additive methods, no api_version bump: a plugin requiring them floors `requires.calibrequarry >= 4.18.0`.
- Behavior note: the new `--set-series-index` dest narrows argparse prefix abbreviations (`--set-ser` is now ambiguous between `--set-series` and `--set-series-index`); exact spellings are unaffected, and the house treats silent abbreviation of destructive flags as a hazard (the run parsers pin `allow_abbrev=False` for exactly this reason).
- Help surfaces render the eight new flags from the live parser (`--help write`, `--help set`); the bare overview and `docs/cli-reference.md` paste are unchanged. No cquarry floor change: `set_tags`/`set_timestamp`/`set_series_index`/`set_custom_series_index`/`set_cover`/`remove_cover` ship in the 2.13.0 floor. 20 new tests (6 single-book, 8 set-mode, 2 gate functional over all six factories), full suite green, and the live-seam smoke exercised the four setters, the batch preview/apply pair, and the `--restrict` refusal against a scratch calibredb library.

# 4.17.0 (2026-12-18): Format-file verbs on the single-book write door (issue #186 slice B)

- Add `--add-format-file BOOK_ID FORMAT FILE` (issue #186, calibredb add-format parity): installs a REAL format file into the book's folder atomically through the engine's `add_format_file` (truthful `data` row, pages/FTS follow-ups queued), a step up from `--add-format`'s metadata-only row registration. An existing format refuses the install unless `--replace-format` is passed, which replaces the file in place through `replace_format_file`. The source is copied, never moved.
- Extend `--remove-format` with a disposition: `--format-trash` moves the file into `.caltrash` (restorable through `run trash --restore`), `--format-permanent` deletes it outright, and the default stays the historical row-drop with the file untouched (byte-identical behavior without the flags). The issue's verbatim `--trash` spelling was not available: `--trash` is already this parser's top-level read mode for listing `.caltrash`, so the modifiers are `--format-trash`/`--format-permanent`. The disposition flags refuse to travel alone or together at the `--confirm-remove` door (exit 2); both set verbs can still share one `batch()` with other single-book verbs.
- PlanGate: add `plan_add_format_file(book_id, fmt, source, replace=True)` and `delete_files="trash"` on `plan_remove_format`. Permanent deletion is REFUSED at the plugin gate (`ValueError`, exactly like `plan_remove_book`): removed files stay recoverable, while the CLI flag remains the operator's own consent. Additive methods, no api_version bump: a plugin requiring them floors `requires.calibrequarry >= 4.16.0`.
- Help surfaces updated from the live parser (`--help write` renders the four new flags; the bare overview and `docs/cli-reference.md` paste are unchanged). No cquarry floor change: `add_format_file`/`replace_format_file` and `remove_format(delete_files=...)` ship in the 2.13.0 floor. The single-book door stays preview-less and dry-run-as-flagged (passing the verb IS the opt-in, the house shape). 14 new tests (7 CLI + 2 gate functional + 2 gate refusals counted in the class battery), full suite green, and the live-seam drill exercised install/refuse/replace, all three dispositions, and the modifier doors against a scratch calibredb library.

# 4.16.0 (2026-12-18): Native run add and run maintain (issue #186 slice A)

- Add `run add` (issue #186, calibredb-add parity): the direct book-import door beside the acquisition pathway. Files import through cquarry's `add_book`; embedded metadata seeds title/authors/publisher/pubdate/language/tags via `ebook-meta`, and a file with no usable seed fails its row naming `--title`/`--authors` instead of writing a filename-derived guess (the phase-1 standing ruling). The seed reader mirrors phase 1's `_stamps_from_embedded` rules as a deliberate contract-frozen sibling (the acquisition fence keeps phase 1's return set untouched), carrying tags, which phase 1 must never seed. Sources are copy-only.
- Flags: `--empty --title --authors` for one empty record; `--tags` (replaces embedded tags), `--series`/`--series-index` (without the index the row lands at 1.0), `--languages`, `--cover` (JPEG/PNG) apply per pass; `--automerge {disabled,ignore,overwrite,new_record}` (default disabled) picks the duplicate policy against identical books. The library's new-book defaults stay on (calibredb parity).
- The dry run renders the engine's own `add_book(dry_run=True)` plan per row: predicted ids sequence across the batch (the engine predicts each id from the unmoved `sqlite_sequence`, so row k of N shows base+k and the catalogued path shifts the same way), duplicate-ignore rows stay unnumbered, and engine refusals (the byte-identical re-import guard) degrade to failed rows with the cause on stderr, exit 1. `--format json` emits `{"plan": rows}`.
- `--apply` takes the full rails (closed-Calibre guard, out-of-tree `--backup-dir`, exit 0/1/2) and commits as ONE `batch()`: a failed file rolls the whole import back (zero rows, zero directories). The duplicate policy re-resolves at apply: pre-existing matches ride `find_identical_books` (plan time) and later files also match books the same pass created (exact case-folded identity, the in-pass rule; the dry plan shows each file against the library as it stands). `ignore` skips the row, `overwrite` replaces the matched book's formats in place, `new_record` adds a new row; the engine's enabled policies are reuse-only, so a file with no match imports as a plain add. `--format json` emits `{"results", "applied", "ignored"}`.
- Add `run maintain`: vacuum/analyze/integrity-check the library database and its FTS sidecar through cquarry's `maintain()` (`--no-vacuum`, `--no-analyze`, `--integrity-check`, `--no-fts`). The dry run is a read-only report over plain `mode=ro` connections (integrity rows, page and free-list counts with the reclaimable bytes, the actions `--apply` would run) and exits 0 with findings as report content. `--apply` takes the full rails (VACUUM rewrites the database file, so the backup is mandatory) and runs OUTSIDE `batch()`: VACUUM cannot run in a transaction and the engine refuses `batch()` for `maintain()` itself -- the engine call IS this verb's transaction boundary, the one recorded deviation from the one-batch rail. `--format json` emits the read-only report plus the engine's outcome dict.
- Help surfaces updated: the run overview stages, per-verb pages (`run --help add`, `run --help maintain`), and `--help json` (28 run verbs) carry the contracts; `docs/cli-reference.md`'s overview paste is unchanged (the bare overview does not enumerate run verbs). No cquarry floor change: every engine API these verbs ride already ships in the 2.13.0 floor (the issue's 2.9.1 baseline is below it). The full suite (1,739 tests) is green, and the live-seam drill ran both verbs against a scratch calibredb library with a real EPUB (embedded seed through import and format landing) and a vacuum/integrity pass.

# 4.15.0 (2026-12-18): Decompose run.py into acquisition-phase modules

- Split `cquarry_cli/run.py` (issue #153): the phase bodies move to a `run_phases/` package (`phase1` vetting and manifest minting, `phase2` the signed-manifest import, `phase3` curation and re-validation, `sealing` the `run approve`/`run sign` verbs). `run.py` stays the facade: it keeps `dispatch_run`, the `_run` spawn helper, and `INTEGRATE_PHASES`, and resolves every historical name (imports and `mock.patch` targets alike) through a lazy module `__getattr__`, so no caller or test import changes.
- The seam rule the facade enforces, documented in its docstring: every name the tests patch on `cquarry_cli.run` is referenced from the moved bodies as `run.<name>`, so the patches keep intercepting; a new AST tripwire in `tests/test_refactor_153.py` refuses any bare call to those names inside the phase modules, and pins that a patch on the facade actually intercepts a driven phase call.
- No behavior changes: CLI output, exit codes, and help surfaces are byte-identical to 4.14.0; the suite (1,705 tests, the acquisition seam mocks included) is green and a live `run phase1`/`run approve`/`run sign` drill over a scratch `calibredb` library exercises the real spawn paths through the decomposed dispatch.
# 4.14.0 (2026-12-18): Split cli.py onto a declarative read-mode table

- Split `cquarry_cli/cli.py` in half (issue #153): parser construction (`build_parser`, the per-verb `run` subparsers, the plugin subparser) now lives in `cquarry_cli/cli_parser.py`, and `cli.py` re-exports `build_parser`, so every existing import path keeps working.
- The read surface's four parallel registries (the parser's modes group, the `--format`/`--output` support table, the active-mode ladder, and the `if args.<mode>:` dispatch chain) collapse onto one declarative `_READ_MODE_SPECS` table: each row carries the mode's dest, its presence predicate (truthiness for the store_true modes, `is not None` for the value modes), its format/output contract, and its dispatch handler; active-mode detection and dispatch derive from the same ordered rows.
- The modifier-owner refusals (`--untagged` needs `--book`, `--duplicate-key` needs `--audit`, and friends) move to one `_MODIFIER_RULES` list in their original evaluation order.
- No behavior changes: help output, machine help, error messages, and exit codes are byte-identical to 4.13.0; the refactor ships with the full suite green and a help/error battery diffed byte-for-byte.


# 4.13.0 (2026-12-18): Structured write previews for set and schema dry runs

- Add `--preview` to set mode. The dry run now executes the same `--batch-*` action closures against cquarry's isolated in-memory snapshot and reports the structured ChangePlan: per-book old/new field diffs (including engine-computed `title_sort` and the catalogued-path relayout), set added/removed with both orders, cascaded book ids, and the deferred file operations the engine queued (`move_book`, `rename_format`, and friends). Nothing touches the live database, its WAL state, or the library files; a previewed row that would fail reports itself, and the exit code says so (0 clean, 1 failed or unsupported row or a refusal, 2 usage).
- The engine's preview whitelist is the support boundary: an operation outside it reports the typed `unsupported` status instead of a traceback. Calibre must be closed for `--preview` (the same anchored probe as `--apply`, no backup because nothing is written), and the engine refuses an uncheckpointed WAL with its own actionable message, mapped to exit 1.
- Extend `--preview` to the schema writes: saved searches, virtual libraries, hierarchy categories, and custom-column CRUD preview against the same snapshot, rendering the plan's preference and custom-column diffs (the engine-time refusal for a duplicate column label surfaces as the typed failed row instead of dying at apply).
- In set mode's `--format json`, the preview populates `results` with the snapshot's per-row statuses and adds a `preview` key carrying the plan (`books` keyed by string id, `preferences`/`custom_columns` present and empty when nothing changed, `file_ops`, `cascade_book_ids`). Without the flag the dry-run text and JSON are unchanged.

# 4.12.0 (2026-12-18): Bulk the catalogue-integrity OPF path reads

- Raise the cquarry floor to 2.13.0. The audit and health lanes read every book's sidecar OPF path through one bulk backup_path_index() query instead of one catalogue query per book, then stream the sidecar bytes themselves, so a whole-library catalogue-integrity pass pays two catalogue queries instead of one per book.
- Split the drift compare so sidecar bytes feed it directly. The per-book --book dossier keeps reading through the engine's single-book reader, and drift rows in the audit CSV, the health digest, and the dossier are unchanged.

# 4.11.0 (2026-12-18): Exclude non-book files from intake and name the no-change refusal

- Add repeatable `--exclude-dir NAME` and `--exclude GLOB` to `run phase1`. Every ebook under a directory of that name, at any depth, and every file whose name matches the glob, case-insensitively, stay out of the manifest, and the run lists what it left out. The reserved staging directories are still skipped without a line. An empty or path-shaped value is refused as a usage error.
- Add `stamp evidence --copyright-doc`. It reads each EPUB spine document whose file name says copyright into the ISBN and copyright scans, wherever it sits in the reading order, and names the documents it read in a `copyright_docs` row key.
- Name the phase-2 refusal for a book whose consented re-drive made no change and still measures errors. Its `manual_repair` decision says so instead of listing the unapplied-repair causes, and the run lists those files under its ERROR line.
- Document the `stamp drive --results` envelope in the intake guide: its `done`, `failed`, and `skipped` lists and what each entry holds.

# 4.10.0 (2026-12-18): Adopt cquarry 2.12 with hierarchy settings, catalogue guards, and search comments

- Raise the cquarry floor to 2.12.0. The tag tree splits on the library's configured tag separator instead of always a dot, so a separator-configured library's tree and subtree counts agree with its search behavior.
- Add `--hierarchy-add`, `--hierarchy-remove`, and `--hierarchy-separator` for Calibre's hierarchical categories, behind the schema-write rails: a dry run by default, the closed-Calibre guard, and a backup on apply. A hierarchy preference row of an unexpected shape is refused rather than guessed at.
- Read the audit's stored format sizes in one bulk query instead of two per book and two more per format. Add a catalogue-integrity lane to `--audit` and `--health` that names a book whose catalogued path was blanked or whose format rows the reader cannot resolve.
- Refuse a custom column label ending in `_index` at the argument door instead of at apply, and tell a clone or restore refused by such a legacy column to rename or remove it in Calibre first.
- Accept `comments` in `--search --fields`: the stored HTML in JSON and CSV, one line of plain text in the default listing, so drafting and verification consumers read the reference comments through the sanctioned surface.

# 4.9.1 (2026-12-18): Read embedded comments correctly and require Bindery 1.9.8

- Stop the reconcile comment read-back at the next ebook-meta field line. Calibre 9.21 prints a book's embedded custom columns after its Comments section, so every book with a custom value reported false comment drift after a correct embed.
- Honor repeated `--show-custom` flags. Each flag adds its column to search, export, and catalog output, in flag order; one unknown column fails the whole read. A multi-valued column now joins its values with a comma in the search text listing, the form the catalog listings already used.
- Prefix `--recent` listings with book IDs under `--show-id`, matching the catalog modes.
- Require Bindery 1.9.8 for EPUB vetting. An accepted repair that still leaves validation errors is held for manual repair instead of approved for import. Pin the Calibre 9.21 search shapes the CLI already matches.

# 4.9.0 (2026-12-17): Expand library browsing and file recovery

- List trash with book metadata, formats, removal time, and restore eligibility. Export copies of trashed books or formats, or stream a supplemental file outside the library.
- Add all twelve Calibre filesystem checks to health, with repeatable glob ignores and restriction-safe book findings.
- Use cquarry for full-text excerpts and show indexing progress. Document supported search sort fields and add virtual-library counts in sidebar order.
- Add Facets, Categories, and Data Files to the TUI, with guarded cover image replacement and removal.

# 4.8.0 (2026-12-17): Use native library maintenance and exports

- Use native cquarry for OPF backup, import and export, filesystem export, BibTeX, library creation, cloning, and OPF recovery.
- Preview native export collisions and recoverable OPFs before applying. Keep the explicit Calibre routes for metadata embedding and text extraction.
- Report FTS status and manage the preference and extraction queue through cquarry. Apply queue changes with catalogue and sidecar backups.
- Run plugin verification against an isolated Calibre schema. Verify that trash recovery preserves custom values and annotations represented in the fresh OPF.

# 4.7.0 (2026-12-16): Pick books in the terminal and page reports

- Add a filterable book picker that prints IDs or absolute format paths to stdout and keeps the interface on the terminal. Use the same picker in Book Detail and Edit Book.
- Page Catalog, Search, Content Search, and Annotations when the output path is blank. Keep the save-to-file option.
- Cancel blank custom-column edits and show the compact CLI help when no mode is selected.

# 4.6.0 (2026-12-16): Make validation and health findings actionable

- Surface phase-3 validation failures on stderr. Preflight audit and Bindery report paths before scanning.
- Include live payload, approval and dependency-floor status in plugin list JSON.
- Add guarded validate reports, machine-readable findings, and opt-in follow-up commands for validate and health.
- Extract ISBN evidence across typographic dashes and spaces while retaining the original excerpt.

# 4.5.1 (2026-12-16): Batch library reads and consolidate intake helpers

- Read reconciliation inputs through cquarry's bulk book, comment, and format-path APIs. Reindex FTS in batches of up to 100 pairs and report the failing span.
- Recover interrupted imports through the public format-path index, reuse audit and overlap results, and skip database snapshots for empty set changes after checking the write rails.
- Share reading statistics, catalogue filenames, series positions, intake parsing and stamp checks, and plugin lookup and help formatting. Keep accepting the hidden reconcile --force flag with a deprecation warning.

# 4.5.0 (2026-12-16): Compile searches early and add audit duplicate rules

- Require cquarry 2.9.1 and use its rating conversion helper.
- Compile search expressions before reading book rows. Evaluate searches within the active restriction when one is set.
- Add repeatable audit duplicate keys for exact or fuzzy title and author, ISBN, and format hash. Report each group's suggested canonical book in the existing CSV columns.

# 4.4.10 (2026-12-16): Refresh the intake and maintenance documentation

- Bring the specification, programmer guidance, and maintenance guide in line with the current CLI. Document manifest approval, report modifiers, plugin settings, and the cover, export, backfill, and supplemental-file commands.
- Reduce the open roadmap to remaining work. Keep shipped details in the release ledger, patchnotes, and Git history.
- Remove the obsolete YAML taxonomy example. Point readers to the JSON template and add runnable evidence and stamping examples.

# 4.4.9 (2026-12-16): Keep intake checks and metadata writes reliable

- Reconcile compares visible comments, handles DJVU escapes and leading-dash paths, and rejects nonpositive samples. Apply reports format-limited drift without embedding or taking an unnecessary backup.
- Mark encrypted PDFs unverified when qpdf cannot classify them, including when qpdf is absent. Validate report destinations before scanning and name malformed fields in taxonomy errors.
- Match punctuated and non-ASCII titles and dashed ISBNs during screening. Keep ebook-meta comments separate from stamped fields, restore EPUB originals when a write fails, and retain the stamp failure reason.

# 4.4.8 (2026-12-16): Scope acquisition scans and resume committed imports

- Give Bindery only the EPUBs in the intake inventory and report their original paths. A batch with PDFs and no in-scope EPUBs skips Bindery.
- Write the DRM report outside the download tree and reserve a distinct manifest for each same-day batch.
- Recover committed imports with normalized title and author stamps. Resume pending metadata downloads and retain each outcome as it completes.
- Bound EPUB cover and metadata reads and fall through when an earlier cover member cannot be read.

# 4.4.7 (2026-12-16): Keep plugin manifests and write checks reliable

- Validate manifest probes, capabilities, registry entries, and approval records before using them. Dotted Python entry points resolve sibling modules through their parent package.
- Resolve installed plugin names before bare paths, preserve a plugin's requested exit status, and flush its accumulated log after I/O errors.
- Isolate write tests from the desktop Calibre process. Exercise the backup, apply, read-back, and probe paths through the plugin CLI, and check that epubcheck can start before using it in tests.

# 4.4.6 (2026-12-16): Guard empty reports and terminal command errors

- Validate destinations for empty search and annotation reports, write
  CSV headers for zero matches, and stage each report separately. Send
  output to the null device without replacing it (#203, #204).
- Report unreadable databases cleanly and handle closed output pipes.
  Refuse empty set targets and invalid modifier combinations. Skip option
  operands when routing help, and isolate help tests from terminal color
  settings (#191, #203).
- Require a successful TUI removal preview before offering confirmation.
  Ignore translators and editors in OPF author comparisons when author
  credits are present. Handle invalid reading timestamps and use the
  Markdown extension for Markdown catalogs (#204).

# 4.4.5 (2026-12-16): Keep plugin verification and updates consistent

- Refuse symbolic links in plugin payloads before verification or
  execution. Use regular files and directories in plugin packages (#196).
- Isolate plugin verification configuration and caches in scratch
  directories, and report probe exit statuses without ending the
  verification command early (#196).
- Restore the previous Git checkout and registry state when a forced
  add or update fails its checks. Report installed plugins that
  disappeared upstream so they can be removed explicitly (#196).

# 4.4.4 (2026-12-16): Preserve EPUB metadata during normalization

- Keep sibling OPF metadata when normalizing self-closing dates.
  Preserve unrelated identifier attributes and skip commented OPF and
  NCX markup (#194).
- When rewriting an EPUB, keep one member per ZIP name using the final
  entry's contents. Already canonical EPUBs still need no rewrite (#194).

# 4.4.3 (2026-12-16): Guard Calibre command arguments and library destinations

- Pass absolute file operands to Calibre's debug, clone, and catalog
  commands. Refuse news recipe names that Calibre could read as options (#195).
- Refuse export and catalog destinations inside the library. An explicit
  catalog selection with no matches exits without writing a catalog (#198).
- Validate write arguments before checking whether Calibre is open.
  Report database locks, preserve the original file if a polish
  replacement cannot commit, and reject non-finite trash expiry ages (#198).

# 4.4.2 (2026-12-15): Report empty plugin updates and keep PDF page counts

- When `plugin update --all` has no registered sources, show how to add
  one and exit successfully (#182).
- Keep the page count when qpdf succeeds with warnings so `check pdf`
  still samples the first, middle, and last pages (#183).

# 4.4.1 (2026-12-13): Skip malformed JPEG dimensions in cover audits

- Require cquarry 2.1.1 so the cover audit skips malformed JPEG
  headers and reports valid small covers at their true dimensions (#180).

# 4.4.0 (2026-12-13): Normalize EPUBs in one pass and find back-matter ISBNs

- Normalize EPUB dates, identifiers, and NCX UIDs together after
  `reconcile --apply` and `run flush --apply`. Replace a changed archive
  once, preserve its permissions, and skip the write when canonical (#150).
- When stamp evidence yields no front-matter ISBN, check the final two
  EPUB spine documents or PDF pages that have not been read. Ignore
  placeholder ISBN-10s in evidence and flag stored placeholders in
  validation (#152).

# 4.3.0 (2026-12-12): Allow repeatable set edits and expose plugin arguments

- Repeat the batch column and identifier set or clear flags to edit
  several fields in a single guarded pass.
- List plugin arguments per verb in machine help. Reject invalid themes
  before rendering help, report process-probe failures, and handle EOF
  during phase 3 review (#146).
- Remove dead help and format checks, single-caller aliases, and the
  unused confirmation argument inside the removal action. The command
  and plugin entry points still control removal (#155).

# 4.2.5 (2026-12-12): Fix interactive reports and headless command recovery

- Require a positive count in Recent, keep Esc inside the Edit Book
  menu, and display the action's report without an unconditional
  success footer. Accept `--db` after `validate` and `reconcile` (#133).
- Check for required binaries before creating backups. Report external
  timeouts, expand paths in the headless Calibre tools, and return JSON
  for empty OPF queues. Count books skipped by polish separately from
  failures (#134).
- Stage news editions until the fetch completes, so an interrupted file
  never blocks a retry. Reject nonpositive timeouts and emit valid
  JSON for an empty apply run (#135).

# 4.2.4 (2026-12-12): Handle plugin failures and clean up verification files

- Report dead sources, invalid installed manifests or stores, malformed
  verify specs, and failed checkout restores. List live capabilities
  when checking whether a plugin needs approval again (#126).
- Clean up failed source clones and verification scratch libraries.
  Preserve quoted probe arguments and hash payloads by their paths
  within each plugin (#126).
- Share the scratch schema with the test fixtures and exercise package
  imports, plugin plans, and context helpers. Close test resources and
  keep the update tests from prompting on interactive terminals (#132).

# 4.2.3 (2026-12-12): Handle EPUB package variants and intake file arguments

- Skip directories during ebook scans, expand `~` for explicit PDF
  checks, and pass leading-hyphen filenames safely to external tools.
  A qpdf result that fails to confirm the encryption status stays
  inconclusive (#131).
- Normalize EPUB packages with prefixed elements or single-quoted
  Dublin Core bindings. Stamp evidence reads the declared rootfile
  and finds spine files with fragment references (#137).
- Preserve leading hyphens in stamp metadata, check the results path
  before stamping, and fail if the results cannot be saved. Reject
  non-object taxonomies and suppress the validation banner under
  `--quiet` (#138).

# 4.2.2 (2026-12-12): Fix scoped reads, empty exports, and audit reports

- Allow filtered LibraryThing exports and omit empty CSV batches. Keep
  book filters and caller-supplied ID order in restricted reads
  (#124, #125, #130).
- Write empty JSON arrays for search, untagged, and annotation exports.
  Keep ID sorting numeric in both directions and clear the requested
  text ID file on no matches. Markdown search streams to stdout unless
  an output path is supplied and honors sort and detail options
  (#128, #130, #142).
- Report OPF and format-size drift in audit and health prose. Skip
  undefined reading dates, keep the matched text in Unicode FTS
  excerpts, and display missing entity ratings safely (#130, #142).
- Forward plugin data to wing catalogs and remove old generated
  catalogs when their wing or saved search becomes empty. Reject empty
  set-write inputs and save manifests atomically from relative paths
  (#130, #142).

# 4.2.1 (2026-12-12): Preserve acquisition retries and report write failures

- Record a consented repair as satisfied when the phase-2 recheck finds a
  clean EPUB, so a later database failure can be retried (#122).
- Keep existing authors when a downloaded OPF lists only non-author
  contributors. When authors are present, omit editors, translators, and
  other explicitly credited contributors from the author list (#136).
- Reject malformed write arguments and validate saved-search targets in
  dry runs. Report file I/O failures and keep earlier book results in the
  report when a later per-book commit fails (#144).

# 4.2.0 (2026-12-12): Support mixed search sorting and fix language parity

- Require cquarry 2.1.0. Use a search such as
  `--search '' --sort-by=-rating,+id` to sort by rating descending, then
  by book ID ascending.
- Match short language codes in exact searches and match explicit
  identifier values such as `identifiers:isbn:=true` literally.
- Compare and update book languages in Calibre display order (#168).

# 4.1.8 (2026-12-12): Allow plugins to rename entities on selected books

- Pass selected book IDs through `PlanGate` to the engine's guarded rename
  action so plugins can leave other books' entity links alone
  (cquarry-plugins #45).
- Require cquarry 2.0.0 or newer for selected-book renames. The
  whole-library rename still works with the host's existing engine floor.

# 4.1.7 (2026-12-12): Make duplicate screening reliable on incomplete scans

- Screen overlapping paths only once, so a file cannot match itself.
- Escape backslashes and quotes before querying library metadata.
- Report failed or timed-out metadata reads and continue screening other
  files. An incomplete scan exits 2 so intake cannot treat it as clean (#129).

Thanks to @mikeyerke for the duplicate-screening fixes in #169.

# 4.1.6 (2026-12-10): Require safer cquarry database and file writes

- Require cquarry 1.34.3 for fixes to transaction rollback, trash restore,
  extra files, path repair, and original-format preservation (#158).
- Use the engine's atomic SQLite backup for pre-write snapshots while
  preserving unique, out-of-library backup names.
- Verify the supported minimum and cquarry 2.0.0. Entity renames still
  use the engine's whole-library operation.

# 4.1.5 (2026-12-10): Preserve book files during reconciliation and stamping

- Normalize and verify sibling EPUBs after Calibre embeds book metadata.
  Preserve PDF page counts during repair, clear stale XMP fields, and
  validate backup destinations before scanning (#123).
- Keep a distinct backup for each file. Restore the original after a
  stamp timeout, preserve batch reporting, reject duplicate PDF
  inputs, and read ISBNs from comma-delimited identifier lists (#127).

# 4.1.4 (2026-12-10): Fix CLI routing and database recovery

- Route plugin help to the correct command. Reject mixed read, write, and
  subcommand flags, empty wing names or FTS queries, and invalid output file
  destinations. Use `--restrict` to scope reports outside catalogs (#139).
- Restore a missing or corrupt database directly from metadata sidecars.
  Return JSON for data-file add and rename conflicts in JSON mode (#141).

# 4.1.3 (2026-12-10): Protect acquisition repairs and provenance stamping

- Protect acquisition report destinations and skip only reserved directories
  inside the batch root. Keep a repair pending when the repaired file cannot
  be copied back. Validate curation answers before writing (#140).
- Import successfully when the default `#source` already matches the manifest
  provenance. Keep the other library defaults and roll back on an unconfirmed
  provenance stamp (#156).

# 4.1.2 (2026-12-10): Harden plugin planning and source handling

- Accept `quiet=True` on the remaining plugin plan factories.
- Refuse colliding plugin source names and keep cache operations inside
  the cache directory.
- Limit redirects to HTTP and HTTPS for plugin fetches and cover sourcing.
- Compare plugin version floors correctly when the running version has
  a release suffix or omitted trailing zeros.

All four fixes address #143.

# 4.1.1 (2026-12-10): Enforce write and plugin guards

- Refuse protected custom-column labels consistently across schema edits,
  single-book edits, set edits, and acquisition answers (#119).
- Require an installed plugin for `plugin run`. Registered source plugins
  remain available to verify and install (#120).
- Refuse single-book CLI and TUI edits while Calibre is running. Unconfirmed
  book removal still previews the operation (#121).

# 4.1.0 (2026-12-04)

- Add gated book-path repair for plugins through `PlanGate.plan_update_path`
  and adopt `cquarry >= 1.34.0` (issue #113).
- Let plugins suppress per-action text when applying a plan with JSON
  output. Category-note normalization remains open under #113.

# 4.0.0 (2026-12-03)

### Installed intake commands (#101)

- Run the acquisition phases from a PyPI, pipx, or uv tool install. The
  duplicate, DRM, PDF, reconciliation, validation, and stamping tools
  ship with the CLI. The run phases and stamp driver call them in-process.
- Use `cquarry audit drm`, `check pdf`, `screen`, `reconcile`, `validate`,
  and `stamp evidence|epub|pdf|drive` in place of the checkout scripts.
- Use the nine released curation plugins for the optional tools. See
  the [migration guide](https://github.com/VirInvictus/CalibreQuarry/blob/v4.0.0/docs/companion-scripts.md)
  for each old command and its replacement.

# 3.103.1 (2026-12-03)

- Reconcile EPUBs whose container uses single quotes for the rootfile path
  or whose OPF uses a namespace prefix on its metadata element (#114).
- Refresh stale stored format sizes after reconciliation, including files
  changed before a writer reported an error. Apply takes an out-of-library
  database backup before writing and requires Calibre closed (#115).

# 3.103.0 (2026-12-03)

### Host APIs for cquarry-plugins issues #1 and #8

- Add bounded raw network fetches with caller-selected timeouts. Requests
  still need the network capability and appear in the host log.
- Add plans for verified format replacement, storing native page counts,
  changing custom series and indices, and creating empty series books.
  Apply uses the existing approval, Calibre-closed, and backup rails.
- Adopt `cquarry >= 1.33.0` for transactional file replacement and size
  synchronization. Existing API 4 plugins remain compatible.

# 3.102.0 (2026-12-02)

### `calibredb` parity deepening over `cquarry >= 1.32.0` (issue #104)

**`calibredb list` parity on `--search`.** Added `--sort-by FIELD[,FIELD...]`,
`--desc`, `--limit N`, `--offset N`, `--fields F[,F...]`, `--count`, and
`--ids-only` to `--search`, backed by `cquarry`'s `CalibreDB.list_books()`
(and scoped cleanly through `RestrictedView.list_books()` under `--restrict`).

**Browse facets and tag-browser categories.** Added `--facets [QUERY]` (with
`--facet-fields`) over `facet_counts_for_ids()` and `--categories` (with
`--category-sort {name,popularity,rating}`) over `cquarry >= 1.32.0`'s
`get_categories()`, supporting plain text, `--format json`, `--format csv`,
`--output`, and `--restrict`.

**Extra `data/` files and selective `.caltrash` recovery.** Added the
`cquarry run data-files` verb (`--book BOOK_ID`, listing by default, plus
`--add`, `--relpath`, `--rename`, `--remove`, and `--replace` behind dry-run /
`--apply` and the closed-Calibre guard) and surfaced each book's `data/`
entries in `--book` and `--book --format json`. Extended `cquarry run trash`
with selective `--restore ID[,ID...]` (whole books via `move_book_from_trash`
or individual formats via `--formats FMT[,FMT...]` and `move_format_from_trash`,
requiring `--backup-dir` at `--apply` because restoring mutates `metadata.db`)
and selective `--delete ID[,ID...]` (via `delete_trash_entry`).

**Virtual-library CRUD and `--remove-entity`.** Added `--vl-add NAME EXPR`,
`--vl-delete NAME`, and `--vl-rename OLD NEW` in `schemawrite.py` under the
standing schema-write rails (dry-run default, `--apply` with `--backup-dir`
and Calibre closed; rename refuses to overwrite an existing name). Added
`--remove-entity KIND NAME` in `writeops.py` (and `PlanGate.plan_remove_entity`
for plugins) over `WritableCalibreDB.remove_entity_everywhere()`.

**Filtered annotations, FTS deepening, and uniform read-mode JSON.** Extended
`--export-annotations` with `--user [TYPE:]USER`, `--kind TYPE`, `--style`,
`--sort-by-cfi`, and `--format json|md|text` over `get_annotations_filtered()`,
`get_annotations(sort_by_cfi=True)`, and `export_annotations_markdown()`.
Extended `--fts` with `--fmt FORMAT` and `--snippets`. Wired uniform
`--format json` and `--output` across all 13 remaining read modes (`--stats`,
`--format-stats`, `--tags`, `--series`, `--wings`, `--entities`,
`--reading-progress`, `--columns`, `--info`, `--trash`, `--identifierless`,
`--fts-status`, and all six `--analytics` submodes, forwarding
`--pace-granularity` to `--analytics pace`).

**OPF drift, format verification, page metadata, and original-format safety.**
Surfaced sidecar `metadata.opf` vs database drift (`read_backup`), stored-vs-disk
format size verification and SHA-256 hashes (`format_metadata`, `format_hash`),
and `books_pages_link` page metadata (`get_page_metadata`) in `--book` /
`--book --format json`, with on-disk `opf_drift` and `format_size_drift` checks
in `--audit` and `--health` (gated on book-directory existence so synthetic
metadata-only fixtures emit zero false positives). Added `--save-original` to
`run convert` and `--save-original` / `--restore-original` to `run polish` over
`save_original_format()` and `restore_original_format()`.

# 3.101.0 (2026-12-02)

### Architectural refactoring and plugin API v4 ergonomics (issue #103)

**Consolidated write-rail guards (`guards.py`).** Replaced the four duplicated
`pgrep ^calibre` probes across `schemawrite.py`, `setwrite.py`, `integrate.py`,
and `run.py` with one shared implementation in `src/cquarry_cli/guards.py`
(unified 15-second timeout, `preflight_write_rails()`, and `format_lock_error()`).
`run.py` now references `writeops.FORBIDDEN_COLUMNS` directly, and
`plugins/gates.py` calls `guards.calibre_running()` instead of reaching into
`setwrite.py`.

**Per-verb `run` subparsers and module decomposition.** Split `cli.py`'s flat
`run` parser into 24 per-verb subparsers over shared `SUPPRESS`-default parent
parsers (`allow_abbrev=False` on `run` and `phase1` so `--apply` cannot
silently abbreviate to `--apply-lossy`). Invalid cross-verb flag combinations
(such as `run trash --to EPUB`) now exit 2 at parse time, verb-specific flags
(`--timeout`, `--dest`, `--all`, `--force`) carry accurate per-verb help text,
and `helpcli.py` derives `VERB_FLAGS`, per-verb help pages, and `--help json`
directly from the live subparsers. Extracted `headless.py` (`customize`,
`debug-tools`, `device`), `db_ops.py` (`backup-metadata`, `restore-database`,
`clone`, `fts-index`, `trash`), `opf_apply.py` (shared OPF-to-`WritableCalibreDB`
applier for `run phase2` and `run backfill`), `modes/stats.py:show_format_stats`,
and `modes/display.py:show_identifierless`.

**`run phase3` through `writeops` and unified `modes/` I/O.** Routed
`run_phase3` curation writes through `writeops` action builders and
`writeops.run_write_batch()` for uniform single-transaction rollback and
`FORBIDDEN_COLUMNS` enforcement. Extracted `modes/common.py` (`emit_json`,
`load_custom_map`, `load_plugin_map`) across the read modes, and added central
per-mode `--format`/`--output` validation in `cli.py` so unsupported flags exit
2 cleanly instead of being silently ignored.

**Declarative TUI menu dispatch and plugin host `api_version = 4`.** Replaced
positional `(section, item)` tuple branches and index chains in `tui.py` with
declarative `_MAIN_MENU_SPECS` and `_EDIT_BOOK_SPECS` tables, exposing
Identifierless Books, Rename Entity, Set Author Sort, Set Title Sort, and
custom-column/plugin-data prompts in the TUI. Bumped the plugin host contract
to `api_version = 4` (backwards-compatible with 1-3), adding `PluginContext`
context-manager lifecycle management, `cache_dir()`, UUID-first `library_key()`,
database-guarded `open_output()`, host `vir-tui` `progress()` and `page()`
hooks, `delete_files="trash"` on `PlanGate.plan_remove_book()`, and the full
`writeops` `plan_*` factory surface.

# 3.100.0 (2026-12-02)

### Full `vir-tui >= 2.6.0` adoption and large-library optimizations (issue #100)

**Unified CLI, help, and script styling on `vir_tui.core`.** Added
`src/cquarry_cli/style.py` and bumped the runtime floor to `vir-tui>=2.6.0`.
Replaced hand-rolled `\x1b[`/`\033[` ANSI sequences in `helpcli.py` and the
seven companion scripts (`audit_conversion_overrides.py`, `audit_drm.py`,
`reconcile_file_metadata.py`, `screen_duplicate.py`, `stamp_epub.py`,
`stamp_pdf.py`, `validate_metadata.py`), and migrated all ten read-mode
modules off `cquarry.helpers.color()`. Every styled surface now honors
no-color.org `NO_COLOR` semantics (non-empty disables, empty keeps color),
dynamic TTY checks, `vir_tui.tui_active()`, and `VIR_TUI_THEME` presets
without polluting `--format json` or `--help json`. Pinned by a source-tree
tripwire in `tests/test_vir_tui_adoption.py`.

**`--theme` flag and `vir-tui` 2.5+/2.6 primitives.** Added
`--theme {default,hacker}` (derived from `vir_tui.available_themes()`) to
configure both CLI and TUI themes, including `cquarry --theme hacker` to
launch the interactive TUI and `cquarry --theme hacker --help TOPIC`.
`tui.py` now routes notices through `vir_tui.notify()` and `vir_tui.flash()`,
drops the dead `result == "fallback"` branch, and compares against
`vir_tui.INVALID`. Added session-aware `style.progress_bar` over
`vir_tui.progress()` for tree audits, cover sourcing, and file exports
(automatically silent when `--quiet` or stderr is piped).

**Large-library optimizations.** `modes/export.py` streams JSON records one
book dict at a time through `json.JSONEncoder` instead of materializing a
duplicate full-library list in RAM (byte-identical JSON output).
`modes/trash.py` scans `.caltrash` with `os.scandir()` instead of
`os.walk()` + `os.stat()`. `modes/treeaudit.py` resolves claimed book format
filenames in a single bulk `format_path_index()` query instead of per-book
`get_formats()` calls.

# 3.99.0 (2026-12-02)

### Dependency floors: cquarry >= 1.32.0 and bindery >= 1.3.2 (issues #111, #112)

**The `cquarry` floor moves to `>=1.32.0` (issue #111).** Adopts `cquarry`
1.32.0 (closing upstream #35 deepening and #36 mixin decomposition):
composite custom columns now answer `#label:query` and bare-term `all:`
searches; `WritableCalibreDB.add_book()` honors `preferences.new_book_tags`
and editable non-composite custom-column `display.default_value` (phase 2's
immediate `clear_tags` clears auto-applied tags while non-tag defaults land
before `#source`/`#audience`); `_ascii_filename` applies NFKD diacritic
decomposition (`Le Carré` becomes `Le Carre` instead of `Le Carr_`);
`helpers.title_sort()` uses Calibre's per-language article table and
library preferences; author-like custom columns (`display.is_names`) split
on `&` and compute author-sort keys; `get_annotations(..., sort_by_cfi=...)`
and `export_annotations_markdown()` add EPUB CFI reading-order sorting and
Markdown export; and `get_categories()` gains `sort='name'|'popularity'|'rating'`
and hierarchy sorting. `pyproject.toml`, `spec.md` §2.1, and `uv.lock` move
together, pinned by the new version-gated `TestCquarry132Seam` suite.

**The PATH `bindery` floor moves to `>=1.3.2` (issue #112).**
`_BINDERY_MIN_VERSION` in `src/cquarry_cli/run.py` moves from `(1, 3, 0)`
to `(1, 3, 2)` to close the pre-1.3.2 behavioral gap (bindery #62): a
`nochange` book with measured epubcheck residual errors or fatals now
carries top-level status `problem` instead of `clean`, so phase 2's flip
gate refuses it into a durable `manual_repair` decision instead of silently
approving and importing it. Pinned by a new flip-gate regression test in
`tests/test_run.py` and the updated `1.3.1` floor refusal check.

# 3.98.7 (2026-12-02)

### The silent surfaces speak: the TUI recovers from a corrupt saved database, --output works on the JSON modes, the fts JSON trailer moves to stderr, --export forwards --show-author-details, and plugin run's --apply can no longer clobber the top level (issues #92, #102, #95, #109)

**The TUI recovers from a saved database that exists but does not open
(issue #92).** A zero-byte, truncated, corrupt, or non-Calibre file at
the saved config path bounced forever: the menu noticed the file would
not open, asked the resolver for another, and the resolver returned the
exact same saved path because it only checked existence. Both saved-path
and default-path fast paths -- and the first-run prompt itself -- now
demand a real open (the Change-Database contract): a corrupt selection
at the prompt is named and refused without rebinding the config, and a
cancelled recovery prompt exits cleanly with status 1.

**--output works on the JSON modes (issue #102 part 2).** `--recent`,
`--health`, and `--book` with `--format json` printed straight to
stdout and silently ignored `--output`; all three now route through
the read surface's output guard (the database and its sidecars
refused, temp-file staging), and stdout stays byte-identical without
the flag.

**The fts JSON trailer moved to stderr (issue #102 part 1).**
`--fts QUERY --format json` without `--output` appended an
`Exported N content matches` status line to the same stdout as the
JSON array, breaking every pipe consumer; the status now rides stderr
(`export.py`'s precedent) and stdout is pure JSON.

**--export forwards --show-author-details (issue #95).** `run_export`
accepted and implemented `author_details` (author sort keys and link
URLs in the JSON/CSV payloads), but the `--export` dispatch never
forwarded the flag -- the README documented it working. The dispatch
now passes it; `--search` was already wired.

**plugin run's --apply can no longer clobber the top level (issue
#109).** The `plugin run` subparser declared its own `--apply` with a
plain False default, and argparse copies subparser defaults over the
parent namespace, so `cquarry --apply plugin run ...` lost the
top-level value -- the same clobber class the `--db` flag shipped
(3.94.2) and `--backup-dir` shipped (3.98.1) with SUPPRESS for. The
subparser default is now SUPPRESS and the verb reads
`getattr(args, "apply", False)`; the parser pin mirrors the
`--backup-dir` one.

# 3.98.6 (2026-12-02)

### The companion scripts stop lying at six seams: piped authors read as display names, the screen cuts brackets before splitting, stamp_pdf accepts qpdf's warning exit, the duplicate-content scan fits in RAM, the 1988 Act is not a copyright year, and extensionless spine docs are content (issues #88, #89, #90, #94, #105, #110)

**Piped author rows read as display names everywhere (issue #88).**
`reconcile_file_metadata.py`'s `db_record` and `validate_metadata.py`'s
author-sort sanity sweep read `authors.name` raw, so a piped-stored
`Martin Luther King| Jr.` diffed against an embedded
`Martin Luther King, Jr.` as false drift and the literal pipe was
stamped into PDFs and DJVUs. Both now unpipe (cquarry's
`unpipe_author`, the same comma swap standalone), and the sanity sweep
orders its join by the link rowid so a multi-author book's parts
assemble in Calibre's own link order.

**The duplicate screen cuts the bracket before splitting (issue
#89).** ebook-meta wraps the whole multi-author list's sort forms in
one trailing bracket, so splitting on `&` first stranded `[` and `]`
across elements and `normalize_author` could never strip them. The
author line is now cut at ` [` before the split (run.py's stamp parser
has worked this way all along). And an explicit `--db` that resolves
to nothing refuses with exit 2 instead of silently falling back to the
configured default library; the fallback is only for a missing flag.

**stamp_pdf accepts qpdf's warning exit (issue #90).** qpdf exits 3 on
every succeeded-with-warnings run -- exactly the damaged-xref
reconstructions the recovery path exists to handle -- so the rebuild
refused the files it was written for. Both `--show-npages` and
`--replace-input` now accept `(0, 3)` (reconcile_file_metadata.py has
handled this all along), and the `.~qpdf-orig` litter qpdf leaves
beside the file is unlinked in a finally on every path.

**The duplicate-content scan fits in RAM (issue #94).** The scan pass
kept every book's full 3-word shingle dict in memory at once --
O(total library words), tens of gigabytes on a large library, for
state only the candidate pairs ever read. It now holds only the
compact simhash + bottom-sketch per book and re-extracts just the
candidate books' texts for exact verification, with identical
clusters and scores (the existing cluster pins pass unchanged). The
per-book `get_formats` walk (one query per book) is one bulk data-table
read, and `--ids` with `--search` is now a usage refusal instead of a
silent overwrite of the ids filter.

**The 1988 Act is not a copyright year (issue #105).** The statutory
boilerplate (`... asserted his right under the Copyright, Designs and
Patents Act 1988 ...`) sat on the same line as a real `(c)` marker, so
modern UK trade EPUBs reported `year_mismatch` against 1988 at exit 1
with every stored ISBN CONFIRMED. A year immediately preceded by the
word "Act" names the legislation and stays out of the claimed years.

**Extensionless XHTML spine docs are content (issue #110).** Valid
EPUBs name spine documents without extensions (the Ice Hunt build
files all 39 chapters as `Text/html_split_NNN`, declared
`application/xhtml+xml` in the OPF), and the suffix filter alone
skipped every one of them -- copyright page included, so the audit
reported a false `NO_ISBN_PRINTED`. The EPUB text pass now reads the
OPF manifest and treats declared XHTML/HTML paths as content
documents; undeclared extensionless members stay out.

# 3.98.5 (2026-12-02)

### The run path recovers instead of stranding: an interrupted phase 2 resumes from a journal, phase 3's answer file validates before it writes, and the bindery re-drive is scoped to the manifest's own files (issues #91, #98, #108)

**A failed manifest save no longer strands a committed batch (issue
#91).** Phase 2 commits the import batch, then saves the manifest with
the imported ids; a crash or a failed save between those two moments
left committed books whose ids existed nowhere -- the retry refused on
the byte-identity floor and phase 3 refused for lack of ids, so the
whole intake needed hand recovery. Phase 2 now writes a
`.import-journal.json` beside the manifest just before the batch (the
manifest's path and its pending files) and removes it only once the
durable save lands. On a retry, a byte-identical library match whose
`#source` provenance, title, and authors all agree with the manifest's
own record is the interrupted pass's commit, and its id returns to the
manifest; anything less agreeing stays untouched and the byte-identity
floor refuses it exactly as before. A fault before the commit leaves a
journal that recovers nothing, and the fresh pass overwrites it.

**Phase 3's answer file validates before the writer opens (issue
#98).** A JSON string where the per-book tag list belongs used to
commit one tag per CHARACTER at exit 0, and a non-object answer or
`fixes` value died inside the batch (or escaped as a traceback). The
whole file is now validated first -- per-book object, `tags` a list of
strings, `comments_html` a string, `fixes` an object -- so one
malformed second answer refuses the file with exit 2 and a valid first
answer never half-applies around it. Empty tag lists keep their
clear-tags semantics, and omitted optional fields stay optional.

**The bindery re-drive is scoped to the manifest's own files (issue
#108).** The re-drive handed bindery the whole downloads tree, and
bindery's sweep walks everything it is handed, so one approved file
with a pending repair triggered gate-accepted repairs -- lossy strips
included -- against every EPUB under the tree, including other mints'
`completed/` staging trees and `_quarantine/` refusals whose consent
records never covered this pass. The trigger files now stage into a
temp slice (one file per subdir, so repeated basenames cannot
collide), bindery drives that slice only, the repaired bytes copy back
onto the real files, and a failed copy-back fails the pass with its own
`manual_repair` decision instead of a silent no-op. The 3.98.2
contract note's known residue is retired.

# 3.98.4 (2026-12-01)

### The file-side verbs stop lying about failure: a failed merge keeps the duplicate, polish can no longer corrupt a library EPUB, flush re-syncs the sizes it invalidates, and the url rung refuses non-web schemes (issues #85, #86, #87)

**`run merge` no longer trashes the duplicate behind a failed report
(issue #85).** The old shape set `ok = False` on a missing or uncopyable
source and then ran `remove_book(..., delete_files="trash")`
unconditionally and committed: a merge that reported `"failed"` with
exit 1 had already deleted the duplicate's row and moved its files to
trash, and any formats copied before the failure stayed orphaned in the
keeper directory. A failed move now aborts the whole merge plan: the
duplicate keeps its row and its files, the partial `add_format` rows
roll back with the batch, the already-copied bytes are removed from the
keeper directory, and a same-named keeper file is never overwritten
(the copy derives a non-colliding `-2` stem and the registration names
what actually landed).

**`run polish` writes through an atomic temp file (issue #86).**
`ebook-polish` used to receive the live library EPUB as both its input
and its output, so a mid-write crash or a `timeout=1800`
`TimeoutExpired` (which also escaped as an unhandled traceback) could
leave a truncated EPUB in the library. The polish now lands in a
sibling `.cquarry-polish.tmp` file that replaces the original only
after a clean, non-empty exit; timeouts are failed rows, and the temp
file is always cleaned. `run convert` catches the same timeout class
and removes its partial output instead of leaving junk in the book
directory.

**`run flush` re-syncs the sizes its normalizers invalidate (issue
#86).** `calibredb embed_metadata` catalogues the EPUB size, and the
dc:date/identifier/NCX normalizers then rewrite the whole archive, so
every flushed EPUB's `data.uncompressed_size` was stale the moment the
pass finished. The flush now records each EPUB's size before the
normalizers and re-syncs the changed ones in one batch, reported in
the summary line and the JSON payload (`epub_sizes_resynced`). Live
drill: a real embed + normalization pass left DB size and disk size
byte-exact (23293 = 23293).

**The cover-source url rung fetches web schemes only (issue #87).**
`_http_get` passed URLs straight to `urlopen`, so a `--url` argument or
an og:image inside an untrusted HTML product page could name
`file:///...` and read a local file into the cover slot. Both hops now
require http/https and refuse anything else as a failed row (the plugin
network gate's twin shipped in 3.98.1). The sibling rung's O(N^2)
library rescans are gone too: the plan builds one author index from a
single walk and every rung answers from it, results byte-identical.

# 3.98.3 (2026-12-01)

### The write rails tighten: a blank selector can no longer authorize a whole-library write, concurrent backups can no longer share a restore point, and the directory exporters can no longer write inside the library tree (issues #99, #96, #93)

**A whitespace-only `--from-search` is refused (issue #99).** The
source-count gate read a blank expression as present, and the search
engine strips whitespace, so `--from-search '  '` resolved to every
book in the library and `--apply` wrote the whole library under a
selector the user never typed. Set mode now refuses empty,
whitespace-only, and tab-only expressions at the usage door, exit 2,
before the backup or the write opens; the empty string's existing
missing-source refusal and read mode's empty-query contract are
untouched (the guard lives in `setwrite._validate` only).

**Concurrent pre-write backups can no longer share a destination
(issue #96).** `make_backup` chose its timestamped name with an
exists-check and then opened it through SQLite, so two writers that
computed the same stamp in the same backup directory serialized on
SQLite's file lock and the later snapshot silently replaced the earlier
one, with both calls reporting success. The name is now reserved
atomically (O_EXCL) before any SQLite work: the collision loser takes
the next `-2`/`-3` suffix, a failed backup unlinks its own reservation
so no final-name partial database is ever left, and the sequential
behavior (distinct names, the first restore point surviving a rerun) is
unchanged. Pinned by a barrier-driven concurrent test with two source
libraries and one shared destination.

**Directory exports can no longer write inside the library tree (issue
#93).** `ensure_output_dir` refused only the library root by exact
string equality, so `--exportlt`/`--all-wings`/`--all-saved-searches`
could target a subdirectory of the library (their stale-file sweeps
then wrote and deleted inside it), and a symlink onto the library root
passed. The guard now resolves both sides with realpath and refuses
whole-component containment, so a sibling whose name merely shares a
string prefix (`Calibre Library-export` beside `Calibre Library`) stays
legal, the refusal fires before any directory is created, and
`refused_target` (every file output's db/sidecar guard) resolves
symlinks too, so a link landing on `metadata.db` or a sidecar refuses
exactly like the real file. One previously-working invocation shape
breaks loudly here, as the issue demands: the directory exporters'
cwd-relative defaults (`./catalogs`, `./saved_search_catalogs`,
`./librarything_export`) refuse when the process runs from inside the
library, since that default IS a library subdirectory; the honest door
is an `--outdir` outside the library. Test fixtures that kept a
database loose in `/tmp` moved into dedicated library directories, the
production shape the guard now assumes.

# 3.98.2 (2026-12-01)

### The bindery integration: trouble books stop being auto-approved, the re-drive applies what phase 1 previewed, and the mechanical pass reads bindery's real exit contract (issues #83, #84, #97, #80)

The bindery floor moves to **1.3.0** (`_BINDERY_MIN_VERSION`): the
decision split -- the `apply_lossy`/`apply` pair -- and the per-book
`applied` field the phase-2 re-drive now refuses on; the dead-font
marker arrived in 1.2.0. The pre-1.3.0 refusal names the upgrade as
before, and the phase-1 seam pins re-shaped to the new floor.

**Phase 1 reads bindery's verdicts (#83).** The approval loop flipped
every `needs_decision` entry to approved on a bare "see report" check,
so bindery's problem/error rollup (corrupt archive, EMPTY/PARTIAL
stub, foreign content, OCR damage, a still-fatal or rejected repair,
unreadable) imported unvetted. A trouble book now keeps
needs_decision, carries a `manual_repair` decision naming what bindery
saw (the audit and repair statuses), and never lands in
approved_for_import; only clean files flip, and an entry with a final
verdict (a duplicate refusal) skips the mirror -- one gate per file,
never two. And `_bindery_phase1` no
longer conflates bindery's exit 1: with EPUBs present ANYWHERE under
the tree it is an invocation error (epubcheck missing, bad arguments)
and a hard RuntimeError naming the stderr -- the probe walks
recursively, bindery's own epub-less semantics, because a flat
top-level list would re-open the hole for every batch staged in
subdirectories; with an epub-less tree it stays the
vacuous unavailable slice it always was. Pinned by
`test_bindery_trouble_books_are_never_auto_approved`,
`test_bindery_phase1_raises_when_invocation_fails_with_epubs_present`,
and the epub-less degradation test.

**Phase 2 applies what phase 1 previewed (#97, #84).** The re-drive
trigger keyed only on resolved lossy consent, so a wave whose repairs
were all structural (bindery 1.3.0's consent-free "apply" class)
imported unrepaired EPUBs. The trigger now fires on any signed pending
repair record on an approved file -- consent or not, bindery's own
stance being that non-lossy repairs need no consent. The all-or-
nothing guard keys on PENDING flagged files: if any re-drive trigger
exists while an unconsented pending flagged file exists, phase 2
refuses (the hand-deleted-decision shape, which the old guard let
import flagged files unstripped), while an `--apply-lossy` mint --
flagged records already applied, deliberately no consent decisions --
imports untouched, the flag having carried the consent. The flip pass
reads bindery's per-book `applied` field (the #84 hole: `status in
(accept, partial)` alone stamped an unapplied still-fatal partial as
applied and imported it); a book the re-drive reads CLEAN -- audit
clean with no repair record at all, or an explicit nochange --
satisfies the pass (the #19 preemption class, this pass's own retry
after a sibling failed, and the hand-fixed file the decision's own
advice produced), while an `equal` verdict REFUSES: bindery's equal
branch skips the apply, so a consented strip answered equal never
landed and the file may not import on a silently unconsumed consent.
On a failure the manifest saves BEFORE exiting: the succeeded flips
record durably, the failed files carry manual_repair decisions the
blockers filter enforces on the retry, and the retry deadlock (a
failure that saved nothing, then blanket refusals forever) is gone.
Known residue, filed as its own issue: the re-drive is tree-wide
(bindery's own sweep semantics), so a triggered pass applies
gate-accepted repairs to EPUBs under `completed/` and `_quarantine/`
from other same-tree mints, outside their own manifests' consent
records. Pinned by
`test_pending_structural_repairs_trigger_the_re_drive`,
`test_unapplied_partial_repairs_refuse_record_and_stay_unimported`,
`test_nochange_re_drive_report_satisfies_a_preempted_record`,
`test_hand_fixed_file_reads_clean_and_satisfies_the_flip_pass`,
`test_equal_verdict_refuses_a_consented_strip_that_never_landed`, and
the per-file discrimination re-shape of the structural-failure pin;
the consent-path pins re-shaped to bindery 1.3.0's applied field.

**Phase 3 reads bindery's exit contract (#84).** `bindery run
phase3`'s exit 1 is an invocation error, and the old `not in (0, 1)`
read it as a clean pass while reconcile's own 1 (its COMPLETED WITH
ERRORS contract: failed operations, unresolved drift) also read clean.
Any nonzero exit from either tool is mechanical trouble now, with
bindery's 1 named as a failure to run and its 2 as trouble found, and
reconcile's 1 surfacing its captured detail on the console before
failing the verb. A bindery-less PATH refuses at a pre-check that sits
with the other pre-answer gates (a refused run never prompts the
reviewer through the dossiers), before anything writes -- the old
shape raised FileNotFoundError after the curation batch had committed.
Pinned by `test_reconcile_exit_one_is_mechanical_trouble`,
`test_missing_bindery_refuses_before_the_curation_batch`, and the
mechanical-trouble and validator tests, now binding the hermetic which
probe the suite runs under.

**The consent scope tracks bindery exactly (#80).**
`dead_font_faces_stripped` (bindery 1.2.0's fourth LOSSY strip) joins
`_LOSSY_REPAIR_MARKERS`, which now mirrors bindery's own
`_LOSSY_FIX_MARKERS` set one-for-one. The recorded mirror-exact ruling
(Brandon, 2026-12-01, on #80's open question):
`stripped_presentational_attrs` stays OUT -- bindery deliberately
excludes it and the strip's acceptance bar is no_worse, not the
consent question. Pinned by
`test_dead_font_faces_stripped_is_a_lossy_marker` and the live-shape
`test_dead_font_only_repair_flags_and_consents`.

The phase-1 and phase-3 library skills swept in the same release: the
decision vocabulary gains bindery's trouble mirror (a manual_repair
decision sourced from bindery), the phase-2 pending-repair application
is the documented path for structural repairs, the PATH bindery floor
is 1.3.0, and the mechanical-pass exit semantics are bindery's real
contract.

# 3.98.1 (2026-12-01)

### The plugin trust boundary: the plan face carries no apply, the apply rails are real, and update gates before it overwrites (issues #81, #82; #102 part 4)

**The plan/write split (#81).** `PluginContext.plan` returned the SAME
WriteGate singleton as `PluginContext.write`, exposing
`.apply(db_path, actions)` with no capability or dry-run check, so a
read-only plugin or a dry-run probe could mutate metadata.db through the
planning face. The plan face is now its own `PlanGate`: every `plan_*`
factory, no execution; `WriteGate` inherits the factories and keeps the
one `apply`. `ctx.plan.apply(...)` is an AttributeError now, which is
the contract the gates file always documented.

**The apply rails are enforced (#81).** `WriteGate.apply` delegated
straight to `run_write_batch` while its own docstring promised the
closed-Calibre guard and the mandatory out-of-tree backup. `apply` now
takes a required `backup_dir` (the context carries it), validates it
BEFORE the probe (the setwrite order), refuses while Calibre runs
(PermissionError, exit 1), takes the `make_backup` snapshot, and only
then runs the batch; a bad backup directory surfaces as the ValueError
exit 2. `plugin run` grows `--backup-dir`, required with `--apply` on a
write-capable plugin at the host's own door (exit 2 without it; the
approval re-gate still fires first at exit 1; SUPPRESS default, the
--db clobber precedent, so a top-level set-mode `--backup-dir` cannot
be eaten by the subparser's). Plugins written against the pre-3.98.1
apply signature port to the new shape (pass the backup directory
through the context); the cquarry-plugins POCs are unreleased and port
in their own wave. The leaked read handle closes too:
`PluginContext.close()` runs in a finally from `cmd_run`
and every verify probe.

**Update gates before it overwrites (#82).** `cmd_update` ran
`gitops.sync` (fetch + reset --hard) and advanced `source["last_commit"]`
BEFORE the floor/verify/approval gates, so declining a write-plugin
update left the NEW code on disk under the OLD approval
(`plugin run --apply` refuses on the payload hash), and the error's own
advice ("the old payload stays installed") was false; a later
`plugin update --yes` printed "up to date" forever. The gates now run
before anything lands, floors gate the read-only branch too, the whole
registry record refreshes (version, api_version, capabilities, dir)
instead of just the hash, and a source with any failed gate rolls its
tree back to the previous commit (`gitops.reset_to`) with last_commit
unrecorded, so the message is true and a re-run re-gates from the same
position. `gitops.clone` passes `--` before the URL so an option-like
source cannot parse as a git flag. And the payload hash now covers the
plugin's tracked content only: `.git/` internals were feeding the
digest (the docstring's own words are "tracked content"), so a fetch
that grew the object database without touching a file could re-gate an
unchanged plugin, and a rolled-back tree could never re-match its
install-time hash. Existing installs recorded their hashes under the
old digest, so this host upgrade re-gates every installed write plugin
exactly once (verify and approve again; read-only plugins pass
through). Pinned by `TestUpdateGateBeforeOverwrite` (the real
file:// git flow: a declined update rolls the tree back whole and --yes
re-gates from the same position; the floor-blocked read-only update
keeps registry, clone, and the running payload; the dash-path clone),
`TestApplyRails` (the missing backup dir, the Calibre-running refusal
before the backup, the ordered happy path over the scratch fixture),
`TestNetworkSeam`, `TestContextLifecycle`, and
`TestPluginRunBackupRail`; the pre-existing contract tests re-pinned to
the amended shape (plan no longer IS write).

**The plugin topic joins the help surfaces (#102 part 4).** `plugin`
was in TOPICS with a detail page but omitted from the overview's
deep-dive line, the parser epilog, `--help all` (its flags never
reached the complete reference), and `--help json`. All four carry it
now: the epilog and deep-dive line name the topic, `--help all` renders
every plugin verb's flags plus the plugin page, and `--help json` gains
an additive `plugin` section (verbs + flag groups). The sort setters
the CLI verbs already ride joined the gate (`plan_set_author_sort`,
`plan_set_title_sort`; quality_check's fix verb needs them), and
`plan_set_comments` takes the book id as the int it always was. The
network seam is wired as `PluginContext.network` (declared-and-logged,
http/https only, the capability check at fetch time; the #87 file://
class), and `PluginContext.library_dir` exists as spec §6 already
documented. docs/cli-reference.md regenerated from the live `--help`.

# 3.98.0 (2026-12-01)

### The floors wave: cquarry 1.31.0 + vir-tui 2.5.4, and the stored-size repair (issues #107, #106; #102 part 3)

The #79/#66/#52/#49/#42/#35/#14 adoption precedent, doubled: two floor
bumps in one release, the full suite verified green against both
targets before the carriers moved. The floors move to
`cquarry >= 1.31.0` and `vir-tui >= 2.5.4` (pyproject + the spec
Dependencies line + the 2.1 prose sentence and per-bump bullet),
`uv.lock` relocked in the same pass.

**cquarry 1.29.6 through 1.31.0** (six releases shipped 2026-12-01;
#107 named 1.29.7 and the wave continued through 1.31.0 the same day,
so the bump adopts the day's head): search fidelity (1.29.6, cquarry
#30/#32/#33) -- quoted operands bind to their match-kind/relational/
count operator prefixes keeping the operator (`title:~"Foo Bar"`,
`tags:=."Sci Fi"`, `pubdate:>"2020-01-01"` parse as single queries
where they used to split into an implicit AND against `all:` and match
nothing), integer locations compare as exact Python ints
(`id:=9007199254740993` no longer matches the adjacent id above 2^53),
absolute date overflow raises `ParseException` instead of leaking a
raw traceback through the CLI, and empty stored VL/saved-search
expressions follow upstream's own shapes; batch commit integrity
(1.29.7, cquarry #24/#28) -- a rejected outer `batch()` commit
compensates like a failed pass (rollback + queue drop + directory
compensation: no stranded format files with no catalog row, no dead
pass publishable through the writer-context exit) and a savepoint
rollback discards its setter's queued fs ops (no ghost directory
relayout against resurrected rows), the two High transaction bugs whose
named impact was this repo's phase-2 import; write-side file safety
(1.29.8) -- the relayout preserves a same-stem occupant beside the book
as `<stem>.collision-<n>.<ext>` instead of deleting it, a same-size
`set_format` now queues the FTS/pages/OPF follow-ups (the repaired-file
class whose named consumers were bindery's install and this repo's
polish; the identical-row `False` return keeps its documented meaning),
and bulk imports build their duplicate-candidate map once per writer
instead of one unindexed `data` scan per input; read parity plus the
snapshot raw-fallback removal (1.29.9) -- highlights read their real
`highlighted_text` key, custom highlight styles survive,
`book_storage` caps at upstream's code-unit arithmetic, the bare-term
sweep reaches every custom column, and a lock past the snapshot leash
raises an actionable `OperationalError` instead of serving a mixed
uncommitted copy; the scale wave (1.30.0) -- integrity's N+1 queries
resolved in bulk, search regex compile-once with the ASCII fold fast
path, `color()` honors `NO_COLOR`, series-gap and facet-count bounds;
the deepening wave (1.31.0) -- `refresh_format_sizes`/`has_format` (the
size sync lives on the write module per the read-only constraint),
portable annotations FTS search, read-only entity notes over the
`.calnotes/notes.db` sidecar, the restricted
`conversion_options_payload` unpickler, `__class__`-tagged preference
revival, VL-scoped renames, the housekeeping trio (`tags_older_than`,
`find_identical_books`, `get_plugin_data_for_book`), and the minimal
read-only composite evaluator. The adoption here is the floor plus the
pins: `TestQuotedOperatorSearch` (version-gated at 1.29.6: the quoted
regex operand binds, the exact 2^53 integer pair, the date overflow's
ParseException), while the 1.29.7 batch semantics ride the existing
phase-2 suite per the issue's own regression contract.

**vir-tui 2.5.1 through 2.5.4** (issue #106, filed from that repo's
own 2026-12-01 sweep): on the 2.5.0 floor every interactive CLI lost
ANSI color (`vir_tui.tui_active()` counted import-time curses
capability as an active TUI, so the formatters stripped styling in
plain terminals, and `vir_tui.progress()` handed out ProgressBox
instead of the tqdm re-export), and curses could write screen-control
bytes into redirected stdout before its text fallback -- the
`run_with_capture` path 24 tui.py call sites ride. 2.5.2 fixed the
pager search and geometry bugs the audit pagers hit directly, 2.5.3
hardened `confirm(danger=True)` (the tui.py call site keeps working,
its double gate just gets stricter), 2.5.4 the prompt/progress edges.
The cascade check found zero CQ call sites of any changed symbol and
the two local NO_COLOR gates are truthiness-based, so the floor move
is the whole adoption; `uv.lock` relocked beside it.

**The stored-size repair works (#102, part 3)**:
`action_refresh_format_size` and `WriteGate.plan_refresh_format_size`
called `WritableCalibreDB.format_metadata(update_db=True)`, a method
the write class does not carry, so the stored-size repair died on
AttributeError at apply time and cquarry-plugins' check_fix_book_size
was blocked. The action now takes `(book_id, fmt, name, size)` and
rides `set_format`, the row half of a repaired-file swap: the plugin
stats the real file through its read gate and passes name and size,
the row keeps `data` truthful, and the identical-row path still queues
the FTS/pages follow-ups (1.29.8's issue-#29 semantics, the point of a
refresh). The gate delegates to the same action the CLI's own verbs
ride, per the gate's one-seam contract. Pinned by
`TestRefreshFormatSizeAction` (verified red against the unfixed tree:
three AttributeErrors), covering the applied/already-so statuses and
the gate path end to end. No CLI verb dispatched the broken action;
the plugin path was the only consumer.

# 3.97.0 (2026-11-30)

### Adopt cquarry 1.29.5: the read/write/batch fix wave (issue #79)

The #66/#52/#49/#42/#35/#14 adoption precedent: cquarry v1.29.3,
v1.29.4, and v1.29.5 (PyPI live, verified) close the eight bugs from
its 2026-11-30 issue-sweep audit wave (#16-#23), none requires code
changes here, and the floor bump is how the fixes reach the workflow.
The floor moves to `cquarry >= 1.29.5` (pyproject + spec Dependencies
line + the 2.1 prose sentence and per-bump bullet), `uv.lock` relocked
in the same pass, and the full suite verified green against 1.29.5
before the bump landed.

- **Piped-stored comma authors answer on every read surface
  (cquarry 1.29.3, #20-#23).** `authors:="Last, First"` search,
  `get_categories` nodes, facet counts, link-map keys,
  `find_candidate_duplicates`, `get_entity_book_ids`, and
  `precedent_tags` all see the piped rows now; the hydrated rows stay
  raw piped, so every existing `unpipe_author` display site is
  unaffected. This frontend consumes two shapes directly: the search
  every surface routes through the engine, and the run tier's
  `precedent_tags` call (run.py `_precedent_tags`, the phase-3
  tag-by-precedent suggestion). Pinned at both seams by
  `TestPipedAuthorReadSurfaces` (version-gated, skipped below 1.29.5):
  the quoted search finding and its negative, the raw-piped hydration,
  and the wrapper answering on both the stored piped spelling it is
  handed and the display comma form the fix added.
- **Derived `#<series>_index` cache fixes and three N+1 loops removed
  (cquarry 1.29.3).** A real `<label>_index` column no longer gets
  clobbered by the derived cache, index searches stop re-running a
  full-table JOIN per book, and `get_custom_columns` is cached while
  comments bulk-load (`get_book(include_comments=True)` and
  `get_book_dossier` comment reads stay lazy per book). Engine-pinned;
  this repo's read surfaces pass through.
- **`get_all_link_maps_for_book` returns per-value links
  (cquarry 1.29.3, #22).** The one observable return-shape change in
  the wave. No call site exists in this repo (verified zero usage);
  recorded for completeness.
- **Trash restores, entity resolution, author re-cases
  (cquarry 1.29.4, #17/#19).** Trash restores stop promoting
  editors/translators to authors (namespaced `opf:role` now parsed);
  entity resolution is exact-spelling first, so the `IntegrityError`
  on tables holding legacy case-variant rows is gone; author re-cases
  store the piped create shape (observable for anything reading
  `authors.name` raw). This repo's write verbs and the run pipeline's
  trash routing ride both fixes pass-through.
- **Batch filesystem work is causal-ordered, setters are SAVEPOINTed
  (cquarry 1.29.5 proper, #16/#18).** One FIFO queue for deferred
  filesystem work means covers no longer land in ghost directories and
  trashed books no longer strand on disk; per-setter SAVEPOINTs inside
  `batch()` mean a caught setter failure commits nothing partial while
  the rest of the pass still commits. The run pipeline's
  one-batch-per-pass rail (writeops `run_write_batch`, the phase-2/3
  commits) is the consumer.

# 3.96.5 (2026-11-30)

### The EPUB 3 identifier pass: reconciled EPUBs stay EPUBCheck-clean because the surgery spells identifiers the EPUB 3 way

- **`opf:scheme` attributes no longer land on EPUB 3 packages** (issue
  #78). The embed-era identifier surgery wrote and maintained
  `opf:scheme="..."` attributes on `dc:identifier` elements in every
  package, and on a `version="3"` package EPUBCheck fails every one of
  them RSC-005 -- Batch 29's twenty EPUB 3 books went from zero errors
  to four errors each the morning after a clean reconcile. The pass now
  detects the package version and spells identifiers the EPUB 3 way:
  the scheme rides the VALUE as a prefix (`urn:isbn:` for ISBN, the
  spec's form; `scheme:value` for every other type), the package
  slot holds the book uuid bare, and the attr form stays for EPUB 2,
  where it is valid and is what calibre's own writer speaks.
- **The EPUB 3 spellings keep the convergence arbiter working.** The
  representation was chosen by probing calibre 9.18's real reader:
  refines-based `identifier-type` metas are EPUB-valid but completely
  invisible to it (they would have broken the read-back diff forever),
  while the prefix forms parse back for every type -- so the read-back
  re-diff converges exactly as before, and the second pass is
  byte-identical. The writer's own scheme'd extras (calibre/uuid-typed
  elements outside the slot) are removed on EPUB 3 rather than made
  visible.
- **Verified live on the filed reproducer**: the Bad Manners fixture
  (book #12328) goes from 4 RSC-005 errors to EPUBCheck-clean with 0
  errors, ebook-meta reads back exactly the database's identifier set,
  and a second pass is byte-identical. New live test classes pin both
  behaviors (epubcheck and ebook-meta skip on CI, which has neither);
  the sandbox tests pin the migration, insertions, slot forms, and the
  untouched EPUB 2 contract, and the issue-#16 default-namespace class
  now exercises the prefix spellings end to end.

# 3.96.4 (2026-11-30)

### The companion-scripts pass: the DRM corpse verdict clears after a real heal, EPUB .xml spine documents read, and the scripts' CLI rough edges smooth out

- **A healed PDF stops reading `DRM_RESIDUE` forever** (issue #71). The
  residue verdict fired on handler bytes alone, so the 2026-11-24 wave's
  healed files kept sending every future phase 1 to re-heal an
  already-healed book and gave the phase-3 watchlist a permanent false
  entry. audit_drm now checks reachability: a handler object nothing in
  the file references is the inert corpse of a past decryption or heal,
  and the verdict is `CLEAN` with the leftover named in the row's kind
  and detail, which both the text rows and the `--csv` columns carry. A
  handler something still points
  at, or a bare signature no object wrapper explains, keeps the residue
  verdict and its heal advice; reachability can only downgrade a corpse
  the raw bytes prove unreferenced. Verified live on the two filed
  reproducer copies: both audit CLEAN. The phase-1-import skill's
  residue paragraph notes the new semantics.
- **EPUB `.xml` spine documents are read** (issue #77). Valid EPUBs
  legitimately name XHTML spine documents `.xml` declared
  `application/xhtml+xml` (the filed Border Cookbook build: 339 of
  them); the old suffix-only filter read nothing and called the healthy
  book `UNREADABLE` with a null copyright year. audit_isbns and
  audit_duplicates_content both extend content matching to non-packaging
  `.xml` outside `META-INF/`, `.opf` and `.ncx`, so the packaging XMLs
  still never read as prose and the OPF's own values stay out of the
  check.
- **The companion scripts' `--db` and `--id` flags take the shapes the
  rest of the toolchain takes** (issue #75). `audit_isbns.py` and
  `fetch_library_codes.py` pass `--db` raw to sqlite, so the library
  DIRECTORY (the shape `cquarry --db` and reconcile accept) died with a
  disk-I/O error; the shared `db_util` gains the resolver
  (`resolve_db_path`), `connect_ro` resolves through it, and
  fetch_library_codes' read side moves to `connect_ro`, gaining the
  locked-database snapshot fallback its siblings already had. The three
  scripts' `--id` flags are repeatable now: the single-string argparse
  default silently dropped every earlier flag but the last, so
  `--id 12311 --id 12312` processed one book in silence; the
  comma-separated spelling still works (audit_isbns and
  fetch_library_codes shared the trap reconcile was filed with).
- 21 new or updated tests; the fixes verified live against the filed
  reproducer fixture (the Border Cookbook EPUB now yields 68 KB of text
  with its copyright line) and the real library directory through the
  new resolver.

# 3.96.3 (2026-11-30)

### The run-verb seams pass: the phase1 manifest stops discarding evidence, the cover ladder renders the CropBox, and the scripts dir survives the library cwd

- **The phase-1 battery evidence survives into the manifest** (issue #73).
  `checks.pdf_battery` carried `findings` as a bare count, so the review
  pass saw "3" and never the kinds and details behind it; the list rides
  verbatim now, with the DPI context alongside (`avg_dpi`, and
  `image_px`, the largest embedded image's long edge). `check_pdf.py`
  keeps `low_dpi` for genuinely soft scans and names the 1px=1pt
  digital-export class `digital_scale` instead: a 4K/Retina 2-up spread
  whose images are 3000+ px on the long edge is sharp no matter what the
  nominal 72.0 ppi claims. Both findings stay advisory; nothing about
  verdicts or exit codes moved.
- **`duplicate_refused` names its match** (issue #74). The manifest's
  `duplicate_of` field stayed null while the refusal evidence went into
  the decision's detail prose only; it carries the matched library
  book's id now, or the matched sibling's path for a within-batch hit.
  The phase-1 summary also prints the exact sign command
  (`cquarry run sign --manifest <path>`) instead of a generic
  instruction that `run sign` then rejected for the missing flag.
- **`run phase3` works from any directory when the verbs drive the
  checkout scripts** (issue #72). `_scripts_dir()`'s cwd fallback
  returned a relative `Path("scripts")`, so the verb's own
  `cwd=library_dir` subprocesses resolved it against the library and
  died with ENOENT for reconcile and validate. The fallback is absolute
  now; the found path survives any later cwd change.
- **The cover ladder renders the CropBox, not the sheet** (issue #76).
  `pdftoppm` ran without `-cropbox`, so an inset page inside an
  oversized printer MediaBox rendered as a thumbnail cover in white
  margins (verified live on the filed reproducer: 3509x4967 before,
  1204x1504 after). The flag rides the base command, so the
  `--spread-crop` second pass shares the first render's geometry and
  its IHDR pixel coordinates stay comparable.
- Regression tests for all four fixes; the live-seam drill ran the real
  instruments (poppler battery, coversource render, a full phase 1) over
  the filed fixture and a scratch library.

# 3.96.2 (2026-11-24)

### The documentation audit pass: the role-split reorg, the drift fixes, and the quarry-wall logo

- **The 2026-11-24 docs audit** (doc-drift + dead-reference census over
  README/spec/roadmap/patchnotes/AGENTS at 3.96.1; 13 drift findings, 2 HIGH)
  drove every change in this release. The two HIGH findings were spec §6's
  stale plugin contract and roadmap's unticked Phase 21 boxes; both closed
  below. No code changes; the suite is green unchanged.
- **The docs role split (Brandon's ruling, 2026-11-24):** README is
  user-facing; AGENTS.md is the programmer/AI contract plus decisions;
  spec.md is the never-stale foundation; roadmap.md collapses into its
  ledger every pass (the global prune-every-pass rule); patchnotes.md is
  the versioned, tag-tied record. Executed: the README's "Full help output"
  and "Companion scripts" blocks moved verbatim to docs/cli-reference.md and
  docs/companion-scripts.md (README keeps a compact 17-script table and
  links; the help-paste regen duty is unchanged and now documented in the
  reference file); AGENTS.md's 74 per-release contract-note sections
  (3.93.x back to 3.24.0, about 2,200 lines) moved verbatim to
  docs/contract-notes.md, and AGENTS.md (2,509 -> 273 lines) now carries a
  standing-contracts digest, the 3.94+ plugin-era notes, and the Decisions
  section; roadmap's "Records kept" moved into that Decisions section
  verbatim, with a pointer left behind; roadmap's Phase 20/21 blocks
  collapsed into three ledger rows (Triage waves, Phase 20, Phase 21; full
  text preserved at the tree of b8c89bb) and the genuinely open residue
  (quality_check v0.6.0, bindery-as-plugin, the upstream sync cadence)
  moved under Open work; project.done deleted (fully historical per the
  census: every reopen item shipped, closed by recorded decision, or
  tracked live elsewhere).
- **Drift fixes, every audit finding:** spec §6 names the real host
  contract (3, not 1) and the multi-file package entry (3.96.0); the
  integration-verb enumeration gained cover-source; the §2.2 engine pointer
  reads cquarry/search.py; the recipe enumeration is version-qualified
  (1,149 builtins on Calibre 9.19) in spec and README; the README test
  count is current (1,420 across 40 as of 3.96.1) and the tested-environment
  note reads Fedora 45 / Calibre 9.19; AGENTS.md's "host contract (1)"
  contradiction and the --list-recipes flag name are fixed (the latter in
  the archive); patchnotes.md's title line appears once (it had been
  re-prepended 9x between the newest entries), the 3.84.1 subtitle
  capitalizes like its siblings, and the 3.52.0 entry carries an erratum
  recording its never-tagged status.
- **The logo:** the April 2026 terminal-window banner is retired; the new
  mark is the quarry wall (book spines as a cut stone mass, one sand block
  extracted with chips below), square, Kanagawa Dragon palette, no font
  dependencies; the README header shows it at 120px. Three concepts were
  drafted and rendered; Brandon picked the wall.

# 3.96.1 (2026-11-24)

### Re-tag at green: the v3.96.0 tag carried a red-CI lint miss

v3.96.0's own commit shipped a red CI run: the packaged-plugin test's
unused variable (F841) missed the local gates because the carrier script
died mid-run on an anchor assert AFTER the code writes but BEFORE the
commit, so the commit went out on a stale grep chain. The code was
correct; the lint miss and a missing AGENTS paragraph landed on main
immediately after (6893277, CI green). This release re-tags that state
per the house erratum rule; the v3.96.0 tag stays as history with no
Release minted (the publish workflow refused it at red, correctly).

# 3.96.0 (2026-11-24)

### Multi-file plugins: the loader's package half

The quality_check port's battery is too big for one file, so the loader
grows the package half: the entry module loads with
`submodule_search_locations` pointed at the plugin directory, which makes
`from . import sibling` resolve against the plugin dir under the entry's
unique per-plugin package name (the single-file contract, the
sys.modules-staleness protections, and every gate are unchanged;
single-file plugins never notice). Pinned by a two-file fixture plugin
whose entry imports a sibling and registers through it. The same release
grows the WriteGate a `plan_refresh_format_size` seam (cquarry's
`format_metadata(update_db=True)` -- the stored-size repair the
quality_check fix battery rides) as a writeops action factory wrapped by
the gate like every other seam.

# 3.95.3 (2026-11-24)

### The WriteGate carries the merge-field seams the actions half needs

Seven more plan methods on the gate, each the same (label, action) pair
shape: plan_set_authors, plan_add_tags, plan_set_languages,
plan_set_rating, plan_set_pubdate, plan_set_publisher, and
plan_set_comments -- the fill/union half of a plugin merge. These were
written for the find_duplicates actions but left UNCOMMITTED while the
plugins v0.4.0 tagged and shipped, whose CI then failed against the
released host (`plan_set_authors` missing); the erratum is recorded in
that repo's v0.4.1, whose manifest floor names this release.

# 3.95.2 (2026-11-24)

### Contract 3: the plan seam -- dry runs may build label/action pairs

The find_duplicates actions verb's dry run needs the FULL plan (every
label it would execute), but building the pairs through `.write` raised
under dry runs -- planning is label construction, not a mutation, so the
honest fix is a second face on the gate: `PluginContext.plan` returns the
same gate without the write-capability check; execution still goes
through `.write.apply()`, which demands the capability and a non-dry
context. The plugin-API contract increments to 3 (api_version 1 and 2
plugins stay welcome; 4 refuses); the floor system carries the rest, so
an actions-class plugin declares `calibrequarry >= 3.95.2`. Pinned by the
seam test: dry planning works, dry EXECUTION still raises, and the
apply-context faces are the same object.

# 3.95.1 (2026-11-24)

### The WriteGate grows the action seams: formats, entity renames, book removal

The find_duplicates actions half needs more than identifier writes, so the
gate grows four plan methods, each returning the same (label, action) pair
`run_write_batch` consumes: `plan_add_format` (registering a format row;
the FILE stays the plugin's responsibility -- copy it into the keeper's
directory before the batch), `plan_remove_format`, `plan_rename_entity`
(authors/series/publishers/tags through cquarry's own rename_entity), and
`plan_remove_book` -- which forces the confirm flag by construction: the
layers above the gate (the plugin approval, the dry-run default, the
apply refusal on a re-gated payload) ARE the confirmation, so no plugin
code ever passes one by hand. `TestWriteGateApply.test_action_gate_pairs`
drives all four through one batch over the scratch library and reads every
mutation back; the scratch and the canonical fixture schema now carry
Calibre's `books_delete_trg` cascade trigger, without which the removed
book's data rows strand (found live by this very test -- on a real library
the trigger is upstream's own).

# 3.95.0 (2026-11-24)

### The plugin API contract grows to 2: the per-plugin config seam

The find_duplicates port needs durable per-library state (its duplicate
exemptions), so the host gives every plugin its own config directory under
the plugin home (`CQUARRY_PLUGIN_HOME/config/<name>/config.json`, atomic
replace, an unreadable file reading as empty with the path named on
stderr) through `PluginContext.load_config()` / `save_config()`. The
plugin-API contract increments to 2; plugins declaring api_version 1 stay
welcome (the check is an upper bound), plugins declaring above 2 refuse
naming the fix. Pinned by the seam round-trip (isolated dirs per plugin)
and the contract-refusal test.

# 3.94.2 (2026-11-23)

### `plugin run`'s verb tail passes verbatim (REMAINDER), host flags first

The dogfood drill caught it live: argparse never hands an unknown
option-like token to a `nargs="*"` positional, so the plugin verb tail's
own flags (`--ids`, `--search`, `--prefixes`) errored at the host parser
no matter where they sat. The tail is now `nargs=argparse.REMAINDER`: it
passes verbatim, and the HOST's flags (`--apply`, `--library`) precede
the plugin NAME (`cquarry plugin run --apply --library X name verb --ids
2`), the convention the help page and the verb help now state. The
library flag is the subparser's own `--library` (never the top-level
`--db` re-declared): CI caught the SUPPRESS-default subparser flag
clobbering the parent namespace's value on Python 3.14, which sent an
explicitly-named scratch to find_db; `args.library or args.db` is
version-proof. Pinned by the parser test driving the pass-through tail
and the bare tail.

# 3.94.1 (2026-11-23)

### The WriteGate's plan output carries the label pairs run_write_batch consumes

The extract_isbn plugin port's suite (the cquarry-plugins Phase 1 lane)
caught it live: `gates.WriteGate.plan_identifier` returned the bare
`writeops.action_set_identifier` closure, but `run_write_batch` iterates
`(label, action)` pairs -- the WriteGate's own apply path was never
consumable end to end until a write-capable plugin actually ran it (the
host suite's read-only fixture could not reach it). The plan now returns
the pair with the gate owning the label (the batch results print it), and
`TestWriteGateApply` pins the shape at the gate: the plan is a tuple whose
action writes through the scratch library and reads back. Plugin manifests
that need the fix declare `calibrequarry >= 3.94.1` and refuse against
this host's predecessor, fail-closed, the version-gate way.

# 3.94.0 (2026-11-23)

### The plugin system host (Phase 21): git-sourced plugins over a registry

The next x.0's headline feature lands: the `cquarry plugin` verb family
(add, list, install, remove, update, verify, run) over plugins that live in
git repositories. A plugin declares itself in a `cquarry-plugin.toml`
manifest (name equal to its directory, X.Y.Z version, api_version, license,
capabilities read/write/network, a module:function entry point, a
description, `[requires]` version floors for cquarry AND calibrequarry, and
an `[upstream]` provenance block). A source carrying one manifest at its
root is a single-plugin source and several (one per package dir) a
multi-plugin source, classified by discovery, never by configuration. The
registry (`~/.config/cquarry/plugins.json`) and the approvals ledger
(`plugin-approvals.json`) are the durable records; the clone cache lives
under `~/.local/share/cquarry/plugins/` (`CQUARRY_PLUGIN_HOME` moves all of
it for tests).

The gates, precisely. Three version gates check fail-closed at add, install,
update, verify, and run, each naming found, floor, and fix: api_version
against this host's plugin API contract, `requires.cquarry` against the
engine the process actually imported (the module's own `__version__`; dist
metadata is the last resort because it lags a checkout), and
`requires.calibrequarry` against this host. Write-capable plugins cannot be
added, updated, or run with `--apply` except on a recorded approval whose
payload sha256 matches the live payload (any change re-gates; no flag
bypasses it). The approval is the verify-and-approve ruling:
`plugin verify <name>` runs the manifest's `[verify]` probes plus any
`--spec` JSON probes as dry runs against a throwaway scratch library (the
canonical schema, two seeded books, no calibre binaries), renders the
report, and prompts for the approval (`--yes` for scripts; non-interactive
input refuses with the hint instead of hanging). Read-only plugins install
without the prompt.

Plugin writes ride the same writeops seams the CLI's own verbs write through
(the WriteGate over the action factories and `run_write_batch`: dry-run
planning, backups, the closed-Calibre guard, FORBIDDEN_COLUMNS by label);
reads get the opened read-only database, the library root, and a book-id to
format-paths resolver; network is declared-and-logged. The trust boundary is
procedural, not a sandbox (Python plugins load in-process): the gates make
accidents hard and the records complete. `plugin run <name> [verb...]`
invokes a registered verb (dry-run default; bare lists the verbs); `plugin
list --format json` is the machine surface; the new `plugin` help topic
carries the exit contract plus gates in `--help json`'s topic_details
(additive-only) and the README help block regenerated in the same pass.

The update flow is the safety story: per source, fetch plus a hard reset to
FETCH_HEAD (a bare fetch never touches the checked-out tree, so the hash
compare would read a stale clone), then per-plugin hash compare: unchanged
is a no-op line, changed read-only updates in place, changed write-capable
re-verifies and re-approves (the old payload stays installed otherwise),
plugins newly appearing in a known source are reported and never
auto-installed, and one dead source never blocks the rest (exit 1 names the
failures). The git seam is the binary through the standard spawn seam
(errors="replace"; the AST tripwire blanket; no git library). Plugin module
loads are per-plugin unique (`spec_from_file_location` under a
`cquarry_plugin_<plugin>_<module>` name, never `find_spec`, whose
`sys.modules` consultation would bind one plugin's load to another's file).
Shipped with the authoring template: `tests/example_echo/`, the smallest
read-plugin (manifest + one verb), exercised end to end by
tests/test_plugins.py (40 tests driving real git repositories through add,
update, and the re-gate).

# 3.93.0 (2026-11-17)

### The evidence extractor widens past a late copyright leaf (issue #70)

The 10-file cookbook batch (all z-lib scans/epubs) broke the
stamp-research evidence feeder a different way than issue #41 did: all
five print-scan PDFs came back `isbn_snips: []` because their copyright
leaves sort past the extractor's `pdftotext` pages-1-4 window (live:
pages 5, 8, 8, 8, 10), the thin-front census fired, and claw's research
pass hunted each leaf by hand. The EPUBs were fine (the OPF/spine docs
carry the metadata), so the gap was purely the PDF window. The fix is
the audit_isbns doctrine (the window is not the verdict) applied to the
feeder:

- The pages-1-4 window stays the default read. When it yields no
  `isbn_snips` AND no `copyright_snips`, one widen spawn re-reads
  pages 1-12 and both snip scans run over the wider text; the `front`
  sample still caps at 3000 characters from its head, so a rescued row
  shows the leaf text that used to be invisible. Poppler clamps a `-l`
  past the last page silently (verified live over a crafted 2-page
  PDF), so a short PDF's widen is simply a whole-file read.
- The both-empty gate is the recorded shape (the issue's own
  condition): either evidence class in the window keeps it. A window
  carrying only a First Edition line or only an ISBN never widens, so
  books whose pages-1-4 evidence is complete cannot grow later-page
  noise.
- A failed widen is never a lost row: the 1-4 window stands (exactly
  the pre-3.93.0 evidence) and the row's `error` names the arm
  (`widen: pdftotext exited N: ...`), the same composition the front
  failures use.
- The row shape is untouched: the bare-list contract, the thin-front
  census (which judges the post-widen front and quiets for the rows
  the widen rescues), and every field keep their semantics. EPUBs
  never widen; evidence past page 12 and the S&S rear-copyright spine
  shape (taught in the phase-1 skill since the 2026-11-06 Angel Down
  case) stay the named hand-scan classes.

Tests: `TestExtractStampEvidence` gains the widen win (both spawn
signatures pinned), the two no-widen guards (evidence in the window
keeps it, either class alone), and the widen-failure degrade;
`TestLivePdfWiden` drives real poppler over a crafted 8-page PDF whose
leaf sorts at page 6 (skipUnless: CI has no pdftotext).

# 3.92.0 (2026-11-17)

### The duplicate screen learns print-shop junk seeds (issue #68)

The same 143-file mega-batch also handed the screen nine false
duplicate refusals, all one mechanism: a print pipeline's volume-1
metadata sheet copied across every file it produced. Two shapes
shipped disarmed, both as the issue-#50 placeholder disarm's judged
advisory, never a refusal:

- **Shape A: junk seed vocabulary.** A title that parses as the
  pipeline's filesystem path (a drive-letter prefix, a backslash
  separator, a `For <name>` folder segment, a `.indd`/`.psd`/`.pdf`
  suffix) or an author value from the curated print-tool set ("PNP
  Tool") is junk seed, never work identity. The live shape: three
  distinct War Claw Games PnP decks all carrying title
  `D:\Desktop\PNP\Doom Pilgrim\For Javier\Doom Pilgrim - A4 -
  Duplex` and author `PNP Tool` refused as mutual duplicates; they now
  surface as `batch_related` with basis `junk seed: path title + tool
  author`. The vocabulary is curated and grows as shapes surface (the
  `_PLACEHOLDER_TITLES` precedent); forward slashes and colons stay
  title punctuation, pinned.
- **Shape B: the template-spill census.** One identical title+author
  seed on THREE or more files with no binding identifier is print-shop
  spill (the three MIRU volumes all carried volume 1's `M1_Adventure`
  / `Kelley Chance`), likewise advisory with basis `identical seeds
  across N files`. Strict membership (exact case-folded title and
  first author) and the three-file bound are the recorded trade: a
  PAIR of identical real-looking seeds is the genuine-duplicate shape
  and keeps the refusal, and a genuine no-identifier triplicate of one
  book now takes the advisory (judged, never silent; the library
  screen and phase 3's byte-identity floor are the backstops). Records
  carrying a shaped ISBN or bindable ASIN are exempt -- the ISBN/ASIN
  binds outrank both disarms exactly as they outrank the placeholder
  disarm (the issue-#50 precedent, pinned both ways).

Both gates ride the same refused state as the placeholder disarm
(duplicate verdict, agreeing credits), so they never shadow the
related/volume advisory branches; a one-sided junk seed binds nothing
special. The `run phase1` seam needs no change: `batch_related` and
`batch_related_basis` are the issue-#48 mirroring's existing surface.
Pinned by `test_print_shop_junk_seed_trio_advised_not_refused`,
`test_template_spill_trio_advised_not_refused`,
`test_identical_seed_pair_still_refuses`,
`test_genuine_triplicate_takes_the_advisory`,
`test_census_exempt_when_a_shaped_identifier_is_present`,
`test_junk_seed_pair_sharing_isbn_still_refuses`, and the vocabulary
boundary units; the five disarm-dependent tests fail on the pre-fix
module (stash-verified). The phase-1 skill's judgment rules gain the
junk-seed bullet in the same pass.

# 3.91.0 (2026-11-17)

### The cover ladder grows a DJVU rung and a page-2 arm (issues #67 and #69)

The 2026-11-17 143-book mega-batch left two coverless books the ladder
declined by design: the batch's one DJVU import (The Professional
Barista's Handbook) had no rung at all, and an indie RPG PDF (Soth)
declined on a blank page 1 that was blank by design, its real cover
sitting on page 2. Both hand routes are ladder rungs now.

- **`djvu-render` is rung 4** (issue #67), after the PDF render rung
  and before sibling: `ddjvu -page=1 -scale=150 -format=ppm` (the
  issue's hand recipe; ddjvu's `-scale` is 150% magnification),
  re-encoded to PNG in stdlib -- ddjvu writes PPM and every gate plus
  the sniff read PNG, so the rung re-encodes rather than growing an
  ImageMagick dependency -- then the same blank and landscape gates as
  the PDF rung, `--spread-crop` included (the crop slices the second
  render's PPM raster, "measure the render, not the points"). No
  wrapper gate (pdftotext cannot read the format) and no page-2 arm: a
  blank-page-1 DJVU is the named deferred shape. The spawn is the
  `_run_ddjvu` module seam; `TestDjvuRenderRung` pins the win (apply
  writes the re-encoded bytes byte-identically), the blank and
  landscape declines, the crop (stored cover equals the right-half
  raster re-encoded), the squashed-stderr failure, the unreadable-PPM
  decline, and PDF-rung priority over DJVU; `TestLiveDjvuRender` runs
  real c44+ddjvu end to end (skipUnless installed; CI has neither).
- **A page-1 BLANK decline arms ONE page-2 render** through the same
  gates (issue #69): blank, wrapper, landscape -- the full chain --
  before the ladder falls to sibling/url. Only the blank class
  retries: a wrapper banner, a landscape spread, or a render failure
  is terminal for the rung. A page-2 win reports the new
  `page2-render` rung; a page-2 miss composes both reasons into the
  one decline detail ("page-1 is blank (...); page-2 is blank (...)").
  Pinned by `TestPage2RenderArm` (the win and its apply, the
  both-blank composition, and the three no-retry declines, with the
  crop verified to fire on page 2).
- **Details**: the no-render default decline now names both formats
  ("no declared EPUB cover, no PDF/DJVU to render, no covered
  sibling"); the `--spread-crop` help and the `run cover-source` help
  page describe the new rungs; the render seam gained a page
  parameter (`_render_pdf_page`) and the marker gate one too
  (`_page_markers`), so the page-2 arm runs the wrapper gate on page
  2's own text layer.

# 3.90.0 (2026-11-16)

### Adopt cquarry 1.29.2: the audit-fix wave (issue #66)

The #52/#49/#42/#35/#14 adoption precedent: cquarry v1.29.2 (PyPI
live, CI green) fixes three bugs from its 2026-11-16 audit wave, and
this repo consumes two of them through its write wrappers, so the
floor bump is how the fixes reach the workflow. The floor moves to
`cquarry >= 1.29.2` (pyproject + spec Dependencies line + the 2.1
prose sentence and per-bump bullet), `uv.lock` relocked in the same
pass, and the full suite verified green against 1.29.2 before the
bump landed.

- **`set_series`/`set_publisher` clear on empty/whitespace names
  (cquarry#15).** `op_set_series`/`op_set_publisher` (writeops.py)
  pass the name straight through to `WritableCalibreDB`; under 1.29.2
  an empty or whitespace-only name CLEARS the link (the series row
  prunes, `series_index` resets to 1.0) instead of INSERTing a ghost
  entity row with an empty name. The `--set-series` flag help already
  documented `"" clears`: documented intent became truth. The
  whitespace mirror is the same NBSP-preserving `single_text` collapse
  the custom-column writers have had since 1.26.2/1.28.1; real names
  and `None` are unchanged. Pinned at the verb seam by
  `TestSetSeriesPublisherEmptyNameClears` (version-gated, skipped
  below 1.29.2): the empty-series clear with index reset and no ghost
  row, the whitespace form, the empty-publisher clear with the row
  pruned, and the real-name guard.
- **Format writes queue the pages rescan without an FTS sidecar
  (cquarry#14).** `op_add_format`/`action_add_format` ride
  `add_format`; under 1.29.2 the pages-rescan flip happens BEFORE the
  sidecar gate, so a library without `full-text-search.db` still gets
  the rescan queued on every format add/change (only the extraction
  queue degrades to a no-op, matching `remove_format`'s unconditional
  rescan). Engine-pinned; this repo's wrappers pass through.
- **`get_entity_book_ids("publishers", ...)` fixed (cquarry#13).** No
  call site exists in this repo (verified zero usage); recorded for
  completeness.

# 3.89.1 (2026-11-16)

### Tests only: the tty-conditional phase-3 pin runs everywhere (issue #64)

`test_no_answers_and_no_tty_exits_two` verified the no-answer exit by
leaving `sys.stdin.isatty()` to the environment: on headless CI stdin
is never a tty, so the pin passed, but under an interactive terminal
the probe returned True, the run walked into `_prompt_answers`, and the
suite froze on `input()` waiting for keyboard input. The branch the
test exists to pin is now mocked shut (`isatty` False), so the exit-2
contract is verified identically everywhere and an interactive test
run cannot hang. Zero source changes; the 3.84.1 precedent (a tests-only
patch release for an environment-dependent pin).

# 3.89.0 (2026-11-16)

### The CLI-surface batch (issues #57, #58, #59)

The 2026-11-13 live help audit's three follow-ups, all surface: what
the compact overview shows, what the machine surface carries, and what
a list mode does with a format flag. No verb, gate, or write path
changed.

- **The compact overview wraps instead of truncating, carries one
  `also:` block, and states the exit contract (issue #57,
  helpcli.py).** The old `_flag_rows` had two behaviors: a token short
  enough to share its line got a word-boundary ellipsis (`--audit`
  read "series gaps, conversion ..."), while a long token's description
  wrapped in full, so the top level hid text the deep dives always
  had. One behavior now: a description that fits rides the flag's
  line; a longer one starts on the same line and continues beneath it,
  aligned at the detail column; nothing truncates (the dead
  `_truncate` helper and the ignored `detail_limit` parameter are
  gone). The two `also:` blocks merged into one, and the surface gains
  the exit legend the deep dives carry: "exit codes: 0 clean,
  1 findings (mode-dependent) or a failed apply/live-Calibre refusal,
  2 usage." Pinned: the last word of every mode description survives
  onto the surface, one `also:`, the legend line present.
- **`--help json` carries the semantics the prose pages print (issue
  #58, additive-only).** New top-level `topic_details` key: every
  topic maps to its exit contract and, for write/set/run, the gate
  annotations (what commits immediately, what demands --backup-dir and
  a closed Calibre, which verbs have no --apply). The `read` and `run`
  exit strings are the same literals their prose pages print
  (`TOPIC_DETAILS` is the single source both sides read, pinned so the
  surfaces cannot drift); `topics` and `groups` keep their shapes and
  consumers parse them unchanged. An AI consumer parsing the json can
  now answer "what does exit 1 mean for --audit" and "which verbs can
  write" without running the seven topic pages and parsing prose.
- **`--recent` supports `--format json` and refuses the rest (issue
  #59).** The flag used to vanish silently into the human listing
  while `--health` and `--book` guarded the same misapplication
  explicitly; a flag that does nothing is worse than a refused flag.
  `--format json` emits the slim per-book row a list mode owes a
  script (id, title, authors, added, rating, tags, series,
  series_index: the rows the pretty listing shows, machine-shaped),
  and any non-json `--format` is refused at the door (`--recent
  supports --format json only`, exit 2, the `--health` guard's shape).

# 3.88.1 (2026-11-16)

### The correctness batch (issues #56, #63, #65)

Three bug fixes against documented intent, all verified live in the
issues and none changing a verdict where the old code judged it
correctly.

- **The DRM live-vs-residue check anchors on the file's last startxref
  (issue #56, audit_drm.py).** The check was a whole-tail substring
  over the last 64 KiB, and a PDF decrypted by an appended incremental
  update (pypdf-style; qpdf rewrites fully and is unaffected) keeps its
  OLD trailer, which carries /Encrypt, stranded mid-file inside the
  window: a decrypted file quarantined as a live lock instead of
  reading DRM_RESIDUE with its named one-shot heal. The anchored read
  parses the last startxref, reads the window at that offset, and
  judges /Encrypt membership in the dict that lives there: the classic
  shape's trailer dict, or the xref stream object's own dict when no
  trailer keyword exists (the modern shape, now pinned both ways). Any
  unparseable shape (no startxref, garbage digits, offset outside the
  file, no dict found) falls back to the whole-tail substring, the
  answer the old code always gave, so a damaged file never changes
  class. The conservative direction is pinned too: an appended update
  whose own trailer still carries /Encrypt (what a real encryption-aware
  writer must do, since a reader finds the dict only from the live
  trailer) still reads DRM.
- **Colonless Roman volume pairs are volume siblings (issue #63,
  screen_duplicate.py).** `_EDITION_TOKEN`, the strip that erases
  volume tokens before the title bases compare, carried the arabic half
  alone (`\d+`), so "Dune Book I" vs "Dune Book II" kept their volume
  words inside the base, the bases stayed unequal, and the
  volume_sibling gate (which requires base equality) never fired, even
  though the gate's own comment promises "Vol I" vs "Vol II" and the
  annotation rules (`_ANN_TOKEN`) had been roman-aware since the #55
  batch. The strip now carries the same arabic-or-roman alternation,
  token-anchored the same way, so the colonless roman pairs read as the
  distinct volumes they declare. Mixed-spelling pairs ("Book I" vs
  "Book 1") stay the recorded no-match: the annotations agree on the
  parsed value and the arabic signature's one-sided silence holds.
  Pinned on the issue's live shapes plus the Vol/Part spellings and the
  mixed guard.
- **reconcile's Calibre-closed guard reaches the calibre-parallel
  workers (issue #65, reconcile_file_metadata.py).** The probe was the
  one `pgrep -x calibre` the 2026-10 codebase-wide standardization
  missed: the exact-name match can never see the calibre-parallel job
  workers, whose comm truncates to "calibre-paralle", so `--apply`
  under-refused while a worker touched the database. The probe is the
  anchored prefix (`pgrep ^calibre`, names only, never command lines)
  every other calibre_running() in the tree already used, with the
  same two properties fetch_library_codes' guard class pins.

# 3.88.0 (2026-11-16)

### The pipeline-flow batch (issues #60, #61, #62)

Three fixes from the 2026-11-13 live import runs, one per phase: the
gate that blocks, the ladder that declines, and the verify that
overstates. Each changes what the operator sees or what a verb accepts;
none changes where anything gated correctly before.

- **A duplicate decision on a refused file no longer blocks phase 2
  (issue #60, run.py).** The live 24-file batch carried a held-edition
  duplicate (DJVU held, EPUB incoming of the same ISBN) whose screen
  verdict already IS the resolution: the file stands outside the
  approved list and the decision's detail names the match. The gate
  refused to see it that way and blocked the whole import behind a
  decision with no resolution vocabulary, so the only exit was a hand
  edit plus a re-sign. The blockers filter now exempts a duplicate
  decision whose file's manifest verdict is `duplicate_refused`; the
  verdict, the match detail, and the approved exclusion remain the
  durable record. A duplicate decision pointing at any other verdict
  still blocks, fail-closed. Pinned by
  `test_duplicate_refusal_is_its_own_resolution` beside the standing
  open-decision pin.
- **The cover ladder asks the book's own file before it renders
  anything (issue #61, coversource.py).** Three azw3 imports were
  declined by the ladder ("no declared EPUB cover, no PDF to render,
  no covered sibling") while their own files carried publisher-supplied
  covers that `ebook-meta --get-cover` extracts cleanly. New rung 2
  (declared-epub, then own-file, then page1-render, sibling, url): for
  AZW3/MOBI/AZW/PRC formats present on the book, in that priority
  order, the binary extracts the embedded cover read-only and the
  payload must sniff as JPEG/PNG; a miss contributes its reason to the
  notes and the ladder continues exactly as before (the spawn itself is
  the only binary check, the render rung's shape: a machine without
  ebook-meta declines with the OSError detail, it never crashes and CI
  never needs the binary). The spawn is a module seam
  (`_run_ebook_meta`); the mocked class pins the candidate, the apply,
  the four decline shapes (missing binary, failed spawn, no embedded
  cover, non-image payload), and the format priority order; the live
  drill ran the real binary against a converted azw3 and the written
  cover was byte-identical to the source JPEG.
- **reconcile classifies the azw3/mobi identifiers/series drift as
  format-limited instead of advising an --apply that cannot work
  (issue #62, reconcile_file_metadata.py).** calibredb embeds the
  record, but the format's metadata block cannot carry the database's
  identifier set (only isbn/asin types survive) or the series, so those
  files re-diffed on every pass while the summary advised an action
  with no effect and every azw3-bearing batch ended on a scary
  "COMPLETED WITH ERRORS ... run again". The class is keyed on format
  in {AZW3, MOBI} with every differing field within {identifiers,
  series}: the checked line counts it separately ("N format-limited
  (azw3/mobi identifiers/series; documented, not actionable)"), the
  dry run's "run again with --apply" advice fires only for actionable
  drift (a class-only pass exits 0 with a "Nothing actionable" note),
  and on --apply the class lands in its own FORMAT-LIMITED block
  instead of the RESIDUAL failure set; an apply over only this class is
  DONE at exit 0 with the count named. Real residuals are untouched: an
  EPUB that still drifts fails the run exactly as before, pinned
  alongside the mixed-pass split.

# 3.87.0 (2026-11-13)

### The phase-1 battery reads the file it is looking at (issues #53, #54, #55)

Three live-class fixes from the 2026-11-11 first full import-runner run,
all in the vetting battery's observability layer. Nothing gates
differently where it gated correctly before; what changed is what the
audit sees, what the documented invocation accepts, and what the mint
that gets signed records.

- **An orphaned DRM dictionary is `DRM_RESIDUE`, not `DRM` (issue #53,
  audit_drm.py).** The Tea book's PDF carried a complete Adobe ADEPT
  encryption dictionary (`EBX_HANDLER`, `ADEPT_LICENSE`) as an
  UNREFERENCED object: the trailer has zero `/Encrypt` references,
  meaning the file was already decrypted and only the corpse survives in
  the xref space. The byte-scan verdict read the signature and reported
  `DRM`, so the file quarantined as unimportable while qpdf --check said
  "not encrypted" and exiftool wrote and read back fields fine. The
  verdict is now trailer-resolved: an encrypted PDF always references its
  encryption dictionary from the trailer (that is how a reader finds
  it), so a signature WITH the reference is a live lock (`DRM`,
  unchanged) and a signature WITHOUT one is `DRM_RESIDUE` -- already
  decrypted, not a lock, never quarantined by the phase-1 gate (the
  first-token rule needed no change), but named with the one-shot heal
  (`qpdf --replace-input` drops the orphan; verify the page count) and
  counted in a summary clause of its own, exit 1, so the residue is
  still seen. The named residual: the 2026-09-17 z-library class choked
  exiftool on exactly this shape, so residue is usually inert but not
  provably so; the phase-1 skill's residual-ADEPT paragraph now says
  heal on sight. `Verdict.is_drm` is unchanged, and the CSV/manifest
  surface is the same columns with a new status value.
- **check_pdf.py accepts the documented `<files-or-dir>` (issue #54).**
  The phase-1 skill has documented `check_pdf.py <files-or-dir> --json
  FILE` for years and the wave pattern passed a directory; on 3.86.0 a
  directory argument died with `[Errno 21] Is a directory` because
  main() fed every argument straight to the header sniff's `open()`,
  while the runner's internal call (explicit file list) worked. A
  directory argument now expands to the PDF/DJVU files under it --
  recursive, sorted, audit_drm's directory-mode convention, so the DRM
  scan and the battery of one pass cover the same population; explicit
  file paths pass through unchanged (an explicit non-PDF file still
  reports its unknown header), and a directory with no PDF/DJVU files is
  a setup error (exit 2) before any spawn.
- **A stamped re-mint keeps the screen's advisory mirrors (issue #55,
  screen_duplicate.py).** The 2026-11-11 batch re-minted over completed/
  (skill step 5c, after stamping) carried NO `checks.related_works` /
  `checks.volume_siblings` entries for two pairs the vetting mint had
  surfaced, and the vetting mint's mirrors rode a coincidence: the
  unstamped files' filename-fallback seeds made both Mysteries PDFs read
  title "LA Adventures" with placeholder-garbage authors, so the
  issue-#48 lane (duplicate verdict, differing authors) fired -- and the
  stamped files' REAL metadata dropped both pairs from the mint that
  gets signed. Two gates were closing it. The within-batch advisory
  chain gated `related` and `volume_sibling` verdicts behind
  same_author (the FAQ containment pair died there: "An Empire Without
  End" vs its "Frequently Asked Questions" subtitle, four credited
  authors vs one), and the judge had no rule for a trailing BARE
  ordinal on the base title (the "Mysteries of the Empire I" vs "...II"
  pair read None: no vol/volume token, colon-free bases, so neither the
  annotation rules nor the arabic-only core strip could see it). The
  author gate is gone from the advisory branches: a containment
  advisory now surfaces regardless of the credits (differing credits
  carry the issue-#48 evidence-state basis, agreeing credits keep the
  byte-identical unbased shape), and `volume_sibling` advisories fire
  regardless of the credits -- a multi-volume set's credits legitimately
  differ per volume. The judge's `volume_sibling` rule gained the
  trailing bare ordinal on the full title: arabic or strict-grammar
  roman within the practical range (a roman above 100 is a title word,
  never a numeral: "Mix" (1009) stays title text), BOTH sides declaring,
  values disagreeing, one stripped stem; one-sided declarations keep the
  gap-fill silence the signature gate keeps, and the same volume in two
  spellings ("Foo I" vs "Foo 1") is still no-match. The core strip is
  roman-aware now while keeping its one-sided semantics. The library
  door is untouched: volume_sibling verdicts were dropped there before
  and are dropped now, and the title-only lane still filters to
  duplicates only.
- **Tests**: the audit pins both PDF branches (the trailer-`/Encrypt`
  DRM pin, the orphaned-EBX and orphaned-FileOpen residue pins, the
  straddle pin, the CSV/exit-1 pin) and run.py pins the non-quarantine
  (`test_drm_residue_verdict_is_not_quarantined`); the battery pins the
  directory expansion, the mixed-args verb run over a tree, and the
  empty-dir setup error (`TestCheckPdfTargets`); the screen pins both
  live pairs end to end (containment-with-differing-credits surfaces
  with its basis, the bare-roman volume pair with differing credits is
  advised), the byte-identical legacy shape (same-author containment
  stays unbased), the advisory scope (distinct verdicts by different
  hands stay silent), and the judge guards (one-sided, same-value,
  word-roman, and the documented year-pair trade).

# 3.86.0 (2026-11-09)

### The cquarry 1.29.1 floor: author_sort flip assembly reaches the import path (issue #52)

Adoption release, the #42/#35/#49/#14 precedent: the fix lives upstream
and the floor bump is how it reaches this workflow. cquarry 1.29.1
(upstream 748482e) fixes cquarry issue #11 -- THIS repo's live report
from the 2026-11-08 30-book phase-2 batch: the 1.26 port of upstream's
`author_to_author_sort` transcribed the token discovery faithfully but
comma-joined EVERY flipped token, so new author rows created through
the import path stored `Kemp, Paul, S.` where Calibre writes `Kemp,
Paul S.` (and `Egremont, Carlton, III` where Calibre writes `Egremont,
Carlton III`). Two-token names never diverged, which is why the suite
and the live library missed it.

- **The floor is `>=1.29.1`, and nothing in this frontend changes.**
  Every phase-2 import creating a three-or-more-token author through
  `add_book`/`set_authors` gets Calibre-shaped row sorts and
  book-level `author_sort` from 1.29.1 on; the adoption is the floor,
  the spec's 2.1 per-bump bullet, and the pin. `uv.lock` relocked in
  the same pass (the 3.77.0 contract).
- **`TestImportAuthorSortFlipParity` (tests/test_write_flow.py,
  version-gated, skipped below 1.29.1) pins the seam the verb rides.**
  The call shape run.py's import batch makes (`add_book(title,
  ["Paul S. Kemp"])` over the fixture schema), asserting the author
  row's `sort` AND the book's recomputed `author_sort` together:
  `Kemp, Paul S.` for the three-token name, `Egremont, Carlton III`
  for the suffix shape. Both facts proven live: under 1.29.0 the same
  call stores `Kemp, Paul, S.` in both places; under 1.29.1 the
  upstream shape.
- **Rows written while on 1.26-1.29.0 keep the broken sorts.**
  Author-row reuse stores the row's sort verbatim by design, so
  nothing converges them; the repair is one `set_author_sort_name(
  display_name, proper_sort)` call per affected row (the heal
  cquarry#11 itself used, the eight-row batch). The screen: a stored
  `authors.sort` carrying a comma immediately after the first given
  name. Library-lane work, deliberately not repo code.

# 3.85.0 (2026-11-09)

### The duplicate screen judges the placeholder pair instead of refusing it (issue #50)

Two genuinely unrelated PDFs in one phase-1 batch (the 2026-11-08
wave, 32 files) both carried placeholder embedded metadata -- title
"Untitled", Author(s) "Unknown"; one a PDFsam build -- and the screen
refused BOTH as mutual batch duplicates on the basis "title+author,
isbn absent on one side". A Little Java, A Few Patterns and The New
Turing Omnibus: 66 Excursions in Computer Science are real, distinct
books; the title+author leg was judging two stripped files, and any
two unstamped files in one batch collide on that pair. The live
override (flip verdict, approve, sign -- the sanctioned three steps)
absorbed this occurrence, but the class is systematic: it fires on
every future batch that carries two metadata-stripped files.

- **The full-placeholder pair binds nothing and surfaces as the
  judged advisory.** When BOTH titles are sentinel (`_PLACEHOLDER_
  TITLES`: "untitled", "untitled document", "unknown" -- exact
  case-folded membership through the title judge's own stripping, so
  "Untitled (z-library.sk)" reads as the sentinel it normalizes to;
  the set grows as shapes surface, the `_IMPRINT_TAG` precedent) AND
  neither side carries real author evidence (`_real_authors` empty:
  an all-"Unknown" list is no author evidence, the 3.83.0 rule), the
  title+author refusal stands down and the pair lands in
  `batch_related` both ways with basis "placeholder title, no author
  evidence" -- never a refusal. run.py already mirrors
  `batch_related_basis` into the manifest's `checks.related_works`
  (issue #48's plumbing), so the advisory flows through with zero
  consumer changes: the report prints "related within batch (judge)",
  exit 1, and the review pass judges. The advisory keeps the one
  thing the old refusal was accidentally catching: two stripped
  copies of the SAME work in one batch still get their human look
  instead of passing silently into a doubled library.
- **The library door stands down for a full-placeholder record.** Its
  title routes (the strict `title:=X AND author:=Y` pair search, the
  surname supply, the issue-#48 title-only lane) could only ever bind
  such a file to a placeholder-titled library row -- any import made
  outside the stamp flow -- and the sentinel names no work, so the
  routes skip it entirely. The gate narrows on
  `_is_placeholder_title(title) and not _real_authors(authors)`,
  never the title alone: a sentinel title beside REAL credits keeps
  every route, because the strict search cannot match an unstamped
  "Unknown" row's author and a work genuinely titled "Untitled" must
  not lose its library doors (the title-only lane reads the unstamped
  row honestly, as "title only, authors differ").
- **The binds that carry real evidence outrank the disarm.** A shared
  ISBN (the issue-#28 shape gate) or ASIN over a placeholder-titled
  pair still refuses, on the identifier basis. The filename-seed path
  (issue #5) is untouched: an exact sentinel holds no paren group, so
  the two paths are structurally disjoint. The unobserved adjacent
  shape -- sentinel titles over REAL agreeing authors -- still
  refuses (the credits are the only real evidence; deferred under the
  grows-as-shapes-surface doctrine) and is pinned as the boundary.

Verified: the issue's live shape drives both doors -- within the batch
the two stripped files surface as the advisory with the honest basis
(no `batch_duplicates`), and against a fixture library holding an
unstamped "Untitled"/"Unknown" row (what any producer-stripped PDF
imports outside the phase flow) the stripped arrival binds nothing at
all. Five pins: the advisory both ways, the library stand-down, the
real-credits route keeper, ISBN-outranks-disarm, and the refuses-still
boundary. The phase-1 skill's judgment rules gain the placeholder
bullet in the same pass.

# 3.84.1 (2026-11-05)

### The real-instrument screen test runs again (tests only; no behavior changes)

`test_screen_duplicates_against_the_real_script` (tests/test_run.py)
had skipped itself on EVERY machine since the 2026-09-08 sweep: its
`ebook-meta` guard read the shared `shutil` module, which
`RunCase.setUp` had just patched to return None (`mock.patch` on
`cquarry_cli.run.shutil.which` retargets the module object both
modules share), so the guard always saw the stub. The suite's local
"1 skipped" was this test, not an environment skip. Found by the
2026-11-05 verification pass.

- **The body was verified current before the fix landed.** Run by hand
  with the guard bypassed, it passes against the live pipeline: real
  ebook-meta 9.18 over the invalid fixture payload, the screen's
  filename fallback, the seeded library hit, and the refusal
  descriptor carrying its 3.68.0 `basis` field. The test had survived
  seven screen waves (3.63.7 through 3.83.0) untouched, so the fix
  turns the pin back on rather than exposing a stale test.
- **The fix is two lines in the house idiom.** `setUp` saves the real
  `shutil.which` on self before the patch (`self._real_which`), and
  the guard consults that saved callable. Machines with calibre get
  the real-instrument pin again (the one layer the mocked tests
  cannot cover: the real screen subprocess over real ebook-meta over
  the real search engine); CI, with no ebook-meta, skips it
  correctly. Zero `src/` changes.

# 3.84.0 (2026-11-05)

### the cquarry 1.29.0 floor: the Calibre 9.18 date-search vocabulary (issue #49)

Adoption release, the #42/#35/#14 precedent: the vocabulary lives
upstream and the floor bump is how it reaches this workflow.

- **The floor is `cquarry >= 1.29.0`.** 1.29.0 mirrored Calibre 9.18's
  new date-search words (upstream d318054731): `lastmonth`, `thisyear`,
  `lastyear`, `N monthsago`, and `N yearsago`, joining the
  `today`/`yesterday`/`thismonth`/`N daysago` forms the engine already
  carried. Every search surface here routes user queries through the
  cquarry engine, so on the 1.28.3 floor a patron typing
  `date:lastmonth` or `pubdate:<2yearsago` got a `ParseException` while
  the installed 9.18 GUI understood the same query. The words work with
  every relational operator and everywhere date queries are accepted
  (`pubdate`, `timestamp`, `last_modified`, date custom columns, saved
  searches). Precision follows the standing rule: month words compare
  year + month, year words year only; the ago forms bound at the first
  day of the month N months back.
- **`TestDateSearchVocabulary` (version-gated, skipped below 1.29.0)
  pins the seam.** Two books at fixed relative offsets: `date:thisyear`
  binds by added year (the fresh book matches, the 3-years-back one
  does not), `pubdate:<2yearsago` bounds at the first of the month 24
  months back (the old book matches, the fresh one does not), and the
  months word is judged semantically at month precision
  (`pubdate:<13monthsago` matches the old book, `pubdate:<48monthsago`
  matches nothing) -- at every calendar position, so the test never
  goes stale on the date it runs. One recorded trap from the review
  pass: the engine's bare-word token is `[^"()\s]+`, so an unquoted
  spaced spelling (`pubdate:<3 monthsago`) never reaches the date
  parser at all -- it is a year-3 filter ANDed with a text match,
  silently empty. The glued spellings are what the calibre manual
  documents; the spaced form works only quoted
  (`pubdate:"<13 monthsago"`, pinned in the same test). The suite
  verified green against 1.29.0 before the bump landed (1279 passed,
  1 skipped, 68 subtests).
- **The lock relocked in the same pass** (the 3.77.0 contract: a floor
  bump never leaves `uv.lock` behind), and the README's grammar
  summary names the new words beside the old examples.

# 3.83.0 (2026-11-02)

### The duplicate screen judges new editions instead of passing silently (issue #48)

Mage, the Awakening Second Edition and Vampire, the Requiem Second
Edition (PDFs, the 2026-11-02 batch) arrived beside the held first
editions (#11531, #11535) and the phase-1 screen passed all four pairs
with zero candidates; both imports were wanted (new editions are new
books, both kept) but the pass was silent rather than judged, caught
only by the hand-check. Two independent gates kept each pair
invisible, and either alone sufficed:

- The judge's edition-tag strip (issue #17, 3.64.0) knew the digit
  ordinals (", 3rd Edition", ": 2nd Edition", "4th ed.") but not the
  spelled-out ones, so "Mage: The Awakening Second Edition" judged
  against the held "Mage: The Awakening" read as differing real
  subtitles over one base: `distinct`, no opinion, silence.
- Even with a title bind, the library door's candidate supply is a
  surname search on the file's FIRST author. The 2e writer rooms share
  no surname with the held 1e trios (Rose Bailey against Marmell,
  Shomshak, Suleiman), so the held row never reached the judge at all
  -- and the same-first-author gate would have refused it anyway.

Three lanes close it:

- **The strip covers the spelled ordinals.** `_EDITION_TAG` now also
  matches `first` through `twelfth` before `edition`/`ed`, same
  lookahead anchors as the digit forms (segment end, colon, comma,
  semicolon, closing bracket). Mid-title prose ("A First Edition of
  Poems"), look-alikes ("New Edition", "Second Education"), and the
  volume rules' raw-title reads stay exactly where they were.
- **The library door gains a title-only lane.** When every
  author-gated route missed (no ISBN/ASIN bind, no surname hit), the
  door now supplies candidates by the normalized base title
  (`title:<base>`, contains) and classifies each. A pair the judge
  reads as the same work surfaces: an author-agreeing one as a
  duplicate hit (the conservative path, should the author search ever
  miss a book the tokens bind), an author-differing one as a RELATED
  candidate with basis `title only, authors differ` ("title only, file
  has no authors" when the list is all placeholder). Containment
  verdicts stay out: base-EQUAL titles by different hands are the
  edition signal, base-PREFIX pairs by different hands are half the
  library.
- **Within the batch, the same shape is an advisory.** A duplicate
  verdict over disagreeing credits lands in `batch_related` both ways
  with a `batch_related_basis` map ("title only, authors differ" /
  "title only, authors absent on one side") -- never a refusal, and
  differing valid ISBNs do not suppress it: that is what an edition
  looks like.

The advisory is the issue's own desired shape: a hit with a basis, not
a refusal. The screen exits 1 (candidates found), `related_hits`
mirror into the manifest's `checks.related_works` (the notes now carry
the basis), and the report prints the basis after the id with an
edition-specific hint ("same work by the title, different credits: a
new edition or a different work? decide by hand."); the older
author-gated related rows render byte-identical. Verified live on the
issue's own books: against the pre-import library state, the Mage PDF
surfaces #11531 and the Requiem PDF surfaces #11535, both
`on title only, authors differ`, exit 1.

Deliberate widenings, each pinned by a test: the no-ASIN Mabinogion
imprint twin (translator-form author, issue #13's shape) and the
same-surname different-author twin ("Sara Alexander" against the held
Christopher W. Alexander) now surface as advisories where they passed
silently. Same-author edition twins (a shared credit spans editions,
the Malcolm Sheppard case) become duplicate REFUSALS, the #17
compare-then-rule precedent the issue's own Ghidra sentence
anticipates: the judge cannot tell a same-edition twin whose tag was
stripped from a genuinely new edition, and the refusal is what routes
the pair to the hand-compare. Same-author edition twins carrying two
VALID different ISBNs within one batch stay silent, 3.68.0's recorded
acceptance (the library door and phase 3's byte-identity floor remain
the backstops).

# 3.82.0 (2026-11-01)

### The audit's corroboration reads the ebook block (issue #47)

audit_isbns.py read NO_ISBN_PRINTED on 11536 A Christmas of Chaos
(Scarlett St. Clair, self-pub 2025) although the book's copyright page
prints both of its ISBNs and the 3.78.0 full-file rescan had the first
one in hand:

```
Ebook ISBN: 978-1-7374559-3-6 (Kindle)
978-1-7374559-4-3 (Epub)
```

The issue's three suspects were each already handled by the 3.78.0
patterns: the separators cross the single-digit hyphen groups after the
978-1 prefix (both numbers matched), and a continuation line carrying
no label of its own is exactly what the bare 978/979 shape reads. The
blocker was corroboration. The page's classic furniture ("Copyright
© 2025", "All rights reserved") sits 472-718 characters above the
numbers, past the 260-character SELF_ID window, and this page
corroborates instead the modern way: the "Ebook ISBN:" label and
per-binding tags ("(Kindle)", "(Epub)") against the numbers
themselves. SELF_ID_RE knew neither: the parenthetical binding group
knew (pbk|paperback|hardback|hardcover|cloth|e-book|ebook|alk) but not
epub or kindle, and the binding-label group
("paperback|hardcover|hardback isbn/edition") knew no ebook bindings
at all. A labelled find with no corroboration counts as printed but
never self-identified, so the claimed set stayed empty and classify
fell through to NO_ISBN_PRINTED with the numbers already extracted.

- **The binding vocabulary grows on both shapes, the curated-set
  precedent.** `epub|kindle` join the parenthetical group beside the
  ebook spellings it already carried, and `e-?book|epub|kindle` join
  the binding-label group beside paperback/hardcover/hardback. The
  window stays 260: the doctrine is furniture NEAR the number, this
  page's rights lines stay outside it on purpose, and the vocabulary,
  not the horizon, is what grows.
- **Verified live on the issue's own books.** 11536 reads CONFIRMED
  (the stored 9781737455943 is the EPUB binding printed bare on the
  second line; the Kindle twin sits directly above it), and the
  honest-NO contrast 11537 still reads NO_ISBN_PRINTED with nothing
  printed anywhere. A seeded 150-book sample over the live library
  moved exactly one other row (561 Wings of the Storm), the same
  mechanism: its own ISBN prints bare with a binding tag nearby and
  was already being extracted but never corroborated, so
  NO_ISBN_PRINTED became CONFIRMED. No verdict in the sample moved in
  the other direction.
- **Tests.** The verbatim block test pins both numbers printed AND
  self-identified on the label-plus-tags evidence alone
  (`test_the_issue_verbatim_ebook_isbn_block`), and the end-to-end
  test drives the real rescan path through main(): a mid-book
  copyright doc the window misses, corroborated only by the label and
  the binding tags (`test_main_confirms_the_ebook_block_shape`;
  `_library` now takes the stored isbn). The phase-3 skill's
  audit_isbns paragraph gains the same note in the same release.

# 3.81.0 (2026-11-01)

### The cquarry 1.28.3 floor: covers are cover.jpg-only (issue #46)

Upstream aligned both sides of its cover surface with Calibre itself,
which reads ONLY `cover.jpg` (`calibre/db/constants.py`
`COVER_FILE_NAME`; zero cover-filename references in
`calibre/db/backend.py`). The trigger was this repo's own 3.80.0
pipeline: the 2026-11-01 CofD batch's nine PDF books carried page-1
renders that passed every programmatic check yet showed nothing in the
GUI, because 1.28.2's `set_cover` filed a PNG payload as `cover.png`
(cquarry issue #10). cquarry 1.28.3 writes `cover.jpg` always, PNG
payloads included, bytes verbatim (no transcode), and sweeps a stale
`cover.png`; the reads (`get_cover_path`/`get_cover_bytes`/
`get_cover_last_modified`) resolve `cover.jpg` only, so a legacy
png-only row answers None, the GUI's own answer.

This frontend needed no code change: the release is the floor bump plus
the pin, the issue-#42 precedent.

- **`run cover-source` is fixed by the floor, not edited.** The
  ladder's writes ride `wdb.set_cover` untouched, so rung-2 page-1
  renders (PNG by construction) and rung-3 sibling donations land at
  `cover.jpg` and become GUI-visible. The read-side drop shifts rung 3
  gracefully: a png-only sibling now yields None from
  `get_cover_bytes` and the target declines with the existing
  "has no cover file" note. `scripts/audit_cover_aspect.py` moves
  png-only books into its skip bucket the same way; the cure for those
  books is the healing one-call below, not an audit change.
- **`TestCoverJpgNaming` (version-gated, skipped below 1.28.3) pins
  both sides at this repo's seam.** A PNG payload lands at `cover.jpg`
  and round-trips through `get_cover_bytes`; a stale `cover.png` is
  swept by the next write; a legacy png-only row (built by hand:
  set_cover, then rename) reads None through both `get_cover_path` and
  `get_cover_bytes`; and a png-only sibling stops donating, declined
  through the ladder with its no-file note. The
  `has_cover`-flag-without-a-file test's stale comment (it named
  `cover.png` as what set_cover writes) is swept to the new naming.
  Tests: 46 in `tests/test_coversource.py` (the 42 plus these four).
- **Healing legacy png-only books** (anything a cquarry <= 1.28.2
  write ever filed as `cover.png`): one `set_cover(book_id, png_bytes)`
  call rewrites the same bytes at `cover.jpg`;
  `cquarry.integrity.find_missing_cover_files` lists exactly the
  affected ids. The phase-3 skill's "Cover renders must land as JPEG,
  never PNG" workaround paragraph is retired by the same stroke and
  was swept in this release.

# 3.80.0 (2026-11-01)

### `run cover-source`: the coverless-import pipeline as a verb (issue #45)

The 2026-10-31 TTRPG wave and the 2026-11-01 CofD wave arrived as PDFs
with no catalogued cover (the #34 extractor is EPUB-only by design), 54
books fixed by hand through an agent-side pipeline: page-1 renders for
51 of 54, one front/back spread cropped by a second `pdftoppm` run
measured from the render's own pixels (a points-based first crop landed
on the wrong half), an indie two-volume pair whose art volume carries no
cover anywhere in its own file, and a residue whose covers live on
publisher product pages. The verb is that pipeline, in the issue's
order, over every coverless book (the default target; `--search`/
`--ids` narrow it, the flush precedent -- a verb whose interesting set
IS "everything coverless" does not demand a target list).

- **The ladder.** Rung one: the EPUB's own declared cover
  (`coverfind.declared_epub_cover`, the #34 extractor; catches
  pre-3.72.0 verb imports). Rung two: `pdftoppm -f 1 -l 1 -r 150 -png
  -singlefile` behind two gates. Rung three: when exactly one other
  book sharing a case-folded author has a catalogued cover, it donates
  it -- the indie rules-volume/art-volume shape, where the art volume's
  true cover lives on the sibling's page 1; two or more covered
  siblings is a declined ambiguity, zero is a silent miss. Rung four:
  an explicit `--url ID=URL` (repeatable), which overrides the ladder
  for that book (news's explicit-over-curated rule).
- **The gates fail toward skipping, never toward writing.** The blank
  gate walks the render with the stdlib (zlib + unfilter + a sampled
  grid): a page whose modal quantized color covers 95% of the samples
  is an empty or near-empty sheet (or a sparse half-title), not cover
  art; a fully typeset title page still passes, the gate's named
  residual, and the dry run is where a human sees it before --apply.
  The wrapper gate runs
  `pdftotext` over page 1 and declines on a curated document-mill host
  list (ilide, pdfcoffee, vdoc.pub, dokumen.pub, and siblings; the list
  grows as rips surface shapes, the `_IMPRINT_TAG` precedent). A
  landscape render declines as a likely front/back spread unless
  `--spread-crop` takes the right half -- cropped in RENDER pixels
  measured from the PNG's IHDR (`-x`/`-W` on the second render), the
  manual pipeline's recorded lesson, never from the PDF's points. A
  declined book joins the report's worklist with the reason; it is
  never a failure and never a guess.
- **The url rung touches no search API.** Image URLs are used directly
  and sniffed (cquarry's JPEG/PNG signature gate); an HTML product page
  has its og:image/twitter:image extracted and fetched in a second
  request (relative URLs resolved against the page). Nothing is scraped
  beyond the URL the caller supplied; bodies over 32 MB are refused.
  Network at `--apply` only; `--timeout SECONDS` bounds each fetch
  (default 60, shared with news whose default stays 1200).
- **The dry run fully evaluates the offline ladder.** The renders are
  read-only spawns over the files (the phase-1 ebook-meta precedent),
  so the plan shows the cover each book WOULD get -- rung, source,
  size -- not what might happen. The url rung is planned only there.
  `--apply` writes through `set_cover` behind the house rails (closed
  Calibre, `--backup-dir` outside the library, one write per book, a
  failed row never stops the pass). Exit 1 means failed rows only;
  declines are the worklist the report names.
- **The render-first trade, on the record.** A busy art-volume page 1
  that survives both gates beats the sibling rung -- the target's own
  page 1 is the strongest per-book evidence when it passes, and the
  gates cannot tell a collage from cover art. Every row names its rung
  and source, a unique covered sibling is noted beside a render
  candidate ("sibling cover also available: #id"), and a wrong write is
  visible in the report and one `run cover --remove-cover` away.

`coversource.py` owns the ladder (the news.py precedent: a verb with
enough surface owns its module; integrate.py dispatches it and shares
`resolve_targets`). Tests: 42 in `tests/test_coversource.py` -- mocked
seams for the rungs and rails, real cquarry writes read back through
`get_cover_bytes`, and a live class driving real pdftoppm/pdftotext
over crafted PDFs (busy, blank, wrapper-banner; skipped when poppler is
absent, which is CI's shape). The `--help json` surface carries the
verb (24 run verbs now); spec.md's verb row and the network-verb count
(four, the url rung joining backfill/phase2/news) moved with it.

# 3.79.0 (2026-10-31)

### stamp_pdf self-heals the refused-predictor write class (issue #44)

The third member of the recovery family. `RuneQuest - King of Sartar.pdf`
(25 MB Chaosium 1992 scan, the 2026-10-31 wave) died STAMP_FAILED with
`Error: FlateDecode Predictor 2 currently not supported` while `qpdf
--check` called the file clean: exiftool's PDF.pm supports exactly
FlateDecode predictors 1 and 12, and the write path's object capture must
decode the ObjStm holding the Root, so an undecodable object stream
escalates the captured Warning into a write refusal (WritePDF.pl names
the warning when Main/Root/xref fails to capture). The manual cure that
worked live -- one `qpdf --replace-input`, delete the `.~qpdf-orig`,
retry the identical command -- is exactly the one-shot rebuild the
bad-xref class (issue #21) already gets, so the script runs it itself
now.

- **`_PREDICTOR_FAIL_RE` matches the refused-predictor family
  generically.** `FlateDecode Predictor <N> currently not supported`,
  any N, case-insensitive, stderr or stdout: PDF.pm refuses every
  predictor except 1 and 12, and the cure is identical whatever the
  number (qpdf re-encodes the streams; the live file's ObjStm read
  predictor 2 before the heal and 12 after). `_predictor_detail` and
  `_is_predictor_failure` mirror the xref pair, and the recovery block
  is now the three-predicate disjunction with the same shape as before:
  exactly one rebuild, page count verified preserved (a changed count
  restores the backup and keeps the failure), ONE stamp retry, the
  sort-erase detection re-read after the rebuild, and a failed retry is
  never rebuilt again. The LZWDecode predictor twin (PDF.pm's other
  refusal, line 1330) is deliberately not matched: no live case, and a
  different filter family.
- **Pinned by `TestStampPdfGuards` at the same three seams as the xref
  class**: refusal -> rebuild (page count preserved) -> retry stamps and
  verifies; retry still failing -> STAMP_FAILED with no second rebuild;
  and the predicate shapes (any refused number matches; rc 0, the
  parse-crash class, the xref class, and plain tool errors never do).
- **Live-verified end to end.** The issue's originals were all healed in
  place by the manual recipe (the issue's /tmp pointer is post-qpdf now
  and no longer exhibits the failure, which is the point), so the
  specimen is crafted: a 1-page PDF 1.5 whose catalog lives in a
  Predictor-2 ObjStm over a proper xref stream. It reproduces the exact
  fatal (`Error: FlateDecode Predictor 2 currently not supported`, rc 1)
  on the pre-fix recovery block, and the fixed script self-heals through
  the real qpdf 12.3.2 / exiftool 13.50 / calibre 9.17 binaries:
  rebuild verified (1 page preserved), retry lands, stamped and
  verified.
- **The phase-1 skill's stamp-recovery paragraph is swept to THREE
  shapes** in the same release, naming this class and its live case;
  the manual-recipe knowledge it retired is now the STAMP_FAILED
  residual's diagnosis path (rebuild refused or retry failed too).

# 3.78.0 (2026-10-30)

### the printed-ISBN scan batch: bare numbers, typographic dashes, and the mid-book copyright page (issue #43)

The audit lost confirmations three ways at once, all on real 2026-batch
books, and all three are fixed. Verified live against the 24-book sample
the 2026-10-25 through 2026-10-30 imports contributed: the 14 false
NO_ISBN_PRINTED rows became 13 CONFIRMED and one honest AMBIGUOUS, and
nothing else in the sample changed verdict.

- **The scanner reads the label-free and typographic-dash shapes now**
  (scripts/audit_isbns.py). A new bare pattern matches exactly 13 digits
  on a 978/979 prefix, separators optional and single-character so the
  match ends at the check digit, with digit-run boundaries on both ends
  so a longer numeric token cannot donate a checksum-valid phantom: the
  audit-side twin of extract_stamp_evidence.py's issue #41 fix. A bare
  run counts only with copyright furniture nearby (the SELF_ID window),
  so unlabelled numbers are still dates, phone numbers, and part numbers
  everywhere else and the citation protections stand unchanged. The
  labelled pattern's separator class widened to the typographic dashes
  publishers actually set between digits: the Pushkin Press copyright
  pages print the whole number in en dashes
  ("ISBN 13: 978–1–78227–833–7"), which [-\s] never crossed
  (live 11421 The Mill House Murders, whose stored eISBN sat two lines
  from its print twin).
- **A window that yields nothing self-identified is rescanned whole
  before the verdict.** The default read is a head/tail window, and the
  copyright page can sort mid-book: the issue's live specimen (11468
  Sorrow and Starlight) files it at position 87 of 94, after forty
  lowercase chapter-*.xhtml docs. EPUB and PDF now take one full-file
  second pass whenever the window's finds are all uncorroborated
  (citations included), not just when it comes back empty; verdicts the
  window already settled stand untouched, the full text is a strict
  superset of the window so the second pass only ever adds evidence, and
  djvu (already front-matter-bounded) stays out of the rescan.
- **The one verdict that changed shape is honest.** 11419 The Fourth
  Door reads AMBIGUOUS now instead of NO_ISBN_PRINTED: the rescan found
  its file prints two ISBNs, neither of them the stored one. That is the
  exact "several printed, none stored: a human picks" case the tool
  exists to surface, not a regression.
- **Tests carry the real lines.** The issue's verbatim
  "ISBN-13 - 978-1-914425-59-2" line, the Pushkin en-dash page, the
  Macmillan space-set block, the NYRB mixed form, the Vellum label-free
  shape beside its furniture, a 15-doc fixture whose copyright doc sorts
  outside the window (unit and end-to-end), the pdf fallback through a
  mocked pdftotext, and the no-ISBN-anywhere true negative (11419's
  original verdict, pinned so the rescan never becomes a confirmatory
  bias).

# 3.77.0 (2026-10-29)

### the cquarry 1.28.2 floor: the format-row setters refuse extension-carrying names (issue #42)

Adoption release, the #35/#14 precedent: the fix lives upstream and the
floor bump is how the guard reaches this workflow.

- **The floor is `cquarry >= 1.28.2`.** 1.28.2 closes cquarry issue #9:
  its `add_format`/`set_format` accepted a `name` argument carrying the
  format's own extension and stored it verbatim into `data.name`, so
  every consumer that resolves a format file as `<name>.<fmt>` built a
  double-extended path. That was the live 11305 case from the
  2026-10-28 supersede swap: reconcile's embed built `<stem>.epub.epub`,
  failed `fpath.exists()`, and reported "1 unreadable/missing" while
  `ebook-meta` on the real path succeeded -- a debug cycle spent before
  a row diff named it. Both upstream setters now raise `ValueError`
  before any SQL, naming the stem to pass; legitimate dotted stems
  (`Anon.2023`) pass, and `ORIGINAL_<FMT>` rows refuse their own
  `.original_<ext>` spelling.
- **This frontend's doors fail loudly instead of propagating.** The
  free-text paths that can feed an extension-suffixed name are
  `--add-format` (writeops `action_add_format`) and the TUI Add Format
  prompt: on the new floor a mistaken filename exits 1 with
  `ERROR: name must be the filename stem, not the filename: ...`
  (`run_write`'s `ValueError` mapping), nothing written -- desired
  behavior, no code change. The `integrate.py` sites stay legal on
  healthy libraries; on a library still carrying a pre-1.28.2
  double-extended row, `run_polish`/`run_merge` now raise where they
  previously re-registered the corrupt spelling, which surfaces the
  corruption. The remedy is the incident's own: fix the row stem first.
- **The stale lock relocked, and both seams are pinned.** The local
  `uv.lock` (untracked by the 3.21.0 always-latest policy, but the
  state `uv sync` resolves from) still pinned cquarry 1.23.2 against a
  leftover `>=1.22.0` specifier while pyproject said `>=1.28.1` -- the
  floor line had moved twice since the last relock; `uv lock` rode
  this same pass and now pins 1.28.2 from PyPI.
  `TestAddFormatExtensionRefusal` (version-gated, skipped below
  1.28.2) pins both seams: the API refuses the extension and names the
  stem to pass while a dotted stem stores verbatim, and the
  `--add-format` verb fails with the ERROR line, exit 1, and an empty
  `data` table.

# 3.76.0 (2026-10-29)

### screen + evidence extractor: the parenthetical series annotation joins the strip list, and the copyright page's tail reaches the evidence row (issues #40, #41)

Two vetting-session misses, one per tool, the same family: the evidence
was on the page and the reader refused to see it.

- **The title judge strips a trailing parenthetical qualifier**
  (screen_duplicate.py, issue #40: the 2026-10-28 wave's z-lib rip
  "A Court of Splintered Harmony (A Court of Thorns and Roses)" passed
  the screen with zero candidates against the held bare-form title --
  book 6.0 of the held ACOTAR row, no shared ISBN or ASIN). The
  judge's normalization pass now runs imprint tags, edition tags, then
  ONE trailing `(...)`/`[...]` group off every compared string (base,
  full, subtitle, core), so a qualifier on one side strips and the pair
  binds the bare held copy as a duplicate: the refusal the phase-1
  hand-check then rules on, where before it read clean. The strip is
  judged, not blind. When BOTH sides carry a trailing qualifier and
  they disagree over an equal base, the pair is `distinct` (the Plantz
  ARM-vs-x86 rule in its parenthetical form). The volume rules keep
  reading the RAW title, so a paren-wrapped "(Book 8)" still declares
  its volume: disagreeing declarations stay volume_sibling and a
  one-sided arabic declaration stays the silent gap-fill. A bracket
  that is not at the end of the title stays title text, and the known
  imprint and edition tags strip FIRST, so "(Oxford World's Classics)"
  never counts as parenthetical content and the two-imprints-collide
  pin stands. One pinned behavior retires on purpose: an unknown
  trailing parenthetical against the bare held title ("The Mabinogion
  (Translated by Sioned Davies)") was no-opinion, now binds. The
  strip's one widening beyond the issue is pinned too: "Foo (Bar)"
  against "Foo: Bar" is now a related candidate, was silent.
- **The evidence row reads the label-free ISBN and the full front
  text, and gains a `copyright_snips` field** (extract_stamp_evidence.py,
  issue #41: the Zando/Slowburn Weaver trilogy's rows all came back
  `isbn_snips: []` while the books' own copyright pages printed
  everything, and the stamps were nearly settled NONE). Two gaps, both
  closed, and the live books' mechanism was the first one: the labeled
  snip shape requires an "ISBN" label, and Vellum builds print the
  number block bare ("978-1-63893-180-5 (ebook)") -- the three pages
  were never actually truncated, they were unlabeled. A second shape
  now matches exactly 13 digits on a 978/979 prefix, separators
  optional and single-character, so the match ends at the check digit.
  The truncation class the issue names is closed too: the snips
  scanned the size-capped front sample, so evidence riding a long
  copyright doc's tail was lost; the scan now runs over the full text
  of the same front documents, and `front` itself stays the capped
  display shape, byte for byte. `copyright_snips` carries the edition
  lines ("First Edition: June 2024", month and year included) and the
  LCCN in both printed spellings ("LCCN ..." and the words the trade
  pages actually spell out). One number printed in two spellings lists
  once (digit-form dedup, X/x folded). Snippets stay snippets: the
  research pass still checksum-validates before anything becomes a
  stamp. Live-verified on the three library books the issue names
  (11452/11455/11457): every corrected stamp value reaches its row.

# 3.75.0 (2026-10-25)

### reconcile: the embed's NCX scar is healed by a third pass and the scars it cannot heal are on the record (issue #37)

The 2026-10-25 structural apply embedded database metadata into 1,266
drifted files, and the embed itself damaged wiring at scale: 1,133 EPUBs
took epubcheck NCX-001 (calibre's writer updates the OPF's
unique-identifier element and never the EPUB2 NCX's `dtb:uid` meta, so
every file whose NCX carries a producer uid -- an ISBN, an old uuid --
fails from that day on), and 27 previously-clean books took
unbound-XML-prefix fatals from the same writer (26 the `ns0` attribute
class, 1 the `dc:date` element class; bindery-cli#9 and #22). The
remediation that worked was a scoped bindery pass over the embedded ids,
and it lived only in session memory. It is structural now:

- **The NCX dtb:uid sync is a third post-embed pass.**
  `normalize_epub_ncx` (in `cquarry_cli/epubdates.py`, the shared module)
  reads the freshly normalized OPF's unique-identifier element and
  rewrites every `dtb:uid` meta's content in the NCX the OPF's manifest
  declares (the spine's `toc` attribute names THE one when several; the
  href resolves against the OPF's directory, fragment-stripped and
  percent-decoded). Like the two OPF passes it is regex surgery, not an
  XML rewrite, precisely because a scarred OPF must stay rewriteable.
  Already-synced files are byte-identical no-ops; the no-sync states (no
  unique-identifier element, the dangling OPF-030 slot, no NCX declared
  or present, no `dtb:uid` meta) are no-ops too, because none of them can
  mismatch. reconcile --apply and `run flush` both run it, after the
  identifier pass; a refusal joins reconcile's existing normalization
  arbitration and fails the flush verb like the other two passes.
- **The verify grew a structural half.** A file can converge the field
  diff while staying unparseable -- the unbound-prefix fatals leave the
  fields inside comparing clean -- and no field diff ever reads the NCX.
  After the passes, reconcile parses each embedded EPUB's OPF and NCX
  with a strict XML parser (`epub_parse_errors`, same module) and reports
  every refusal as a SCARS row in its own block (order: RESIDUAL, SCARS,
  FAILURES, NOTES, DONE). A scar is structural damage, not drift, so the
  in-sync read-back never arbitrates it away: scars fail the run and
  count in the summary ("N file(s) structurally scarred").
- **The follow-up command prints itself.** Under the SCARS block goes the
  exact scoped remediation, dry-run as printed: `bindery library <root>
  --id <scarred ids> --fix-unbound-prefix` (add `--apply
  --backup-inplace` to write). This script already synced the NCX half;
  the flag covers the attribute-prefix scar, and the printed note says
  plainly that the `dc:date` element-prefix class has no bindery repair
  yet (bindery-cli#22). A strict parser stops at a document's first
  well-formedness error, so a multiply-scarred document reports one row
  here; the bindery probe enumerates the rest. A file that is not a
  readable zip is never a scar row: the read-back's `<unreadable after
  embed>` residual owns that class.
- **The reconcile floor moves to 3.75.0** (the two new imported names;
  the previous floor was 3.63.5's identifier synthesis). An imported
  module older than that refuses at startup, exit 2, naming both
  versions and the pip fix, as before -- and the import fallback now
  evicts a stale cached `cquarry_cli` from `sys.modules` before
  retrying, so the skew window actually reaches that refusal instead of
  dying in a raw traceback (a stale installed copy satisfies the first
  import yet lacks the new names, and the failed from-import leaves it
  cached where a bare retry finds it again).

`run flush`'s report carries the new count (`epub_ncx_normalized` in the
JSON shape, an "NCX dtb:uid normalized in N EPUB file(s)." text clause).
The scar scan is reconcile-only.

# 3.74.0 (2026-10-23)

### fetch_library_codes: fragment work queries, throttled responses never cached, --refresh bypasses the cache, append-only misses worklist (issue #36)

Four defects from the 2026-10-23 LCC-residue session, one shared
symptom: the fallback's hit rate was 0% in four runs while the same
queries worked by hand, and the residue's own worklist kept
disappearing.

- **The work-level fallback queries a title FRAGMENT, and the author
  filters client-side.** `work_query()` built `bath.title=` +
  `bath.author=` from the DB's full title, and LoC's title index
  matches the whole indexed string, so a subtitle killed the match
  (`One Two Three . . . Infinity: Facts and Speculations of Science`
  returned nothing; the pre-colon base returned five records carrying
  LCC Q162 .G23). lx2 also answers `bath.author`/`bath.name` clauses
  intermittently with the unsupported-attribute diagnostic (1/16,
  Bib-1 114) while accepting the same forms at other times. The
  fallback now queries `title_fragment()` (cut at the first colon,
  capped at 45 characters on a word boundary) with `maximumRecords`
  raised to 20, and `parse_mods_for_author()` donates classifications
  only from records whose name headings match the book's author
  (`author_matches()`: heading equality, a comma-form stored name's
  own heading, or the heading as a whole-token tail of the stored
  name). A usable surname gates the query: an empty or `Unknown`
  author skips the fallback entirely, because the filter could never
  certify a record. Same-surname different-forename collisions pass
  by design; the work-level caveat in the report is the honest
  boundary of a surname filter.
- **A response that is not SRU is a failure, never a cached miss.**
  `parse_mods()` used to swallow an unparseable body as `{}`, so a
  throttle page cached a permanent miss (one throttled evening
  poisoned the cache with hundreds of `{}` entries out of 9,958,
  indistinguishable from genuine misses). The shared `_parse_srw()`
  gate now refuses any body that does not parse as XML or whose root
  is not `searchRetrieveResponse` (`SRUResponseError`, a
  `SRUDiagnostic` subclass), and `fetch_codes()` retries those like
  network errors and returns None, so nothing is cached from them and
  each counts toward the consecutive-failure abort. A genuine zero-hit
  is well-formed SRU carrying no records and stays a cacheable miss.
  `SRUResponseError` is never strict-fatal: the query form cannot
  produce a non-SRU body, so the first-query abort does not apply
  (the oversize-response refusal moved to it for the same reason).
- **`--refresh` bypasses the response cache.** It used to gate only
  the DB-side already-has-lcc filter, so a refresh run still read
  poisoned `{}` entries back as answers. Refresh now reads past the
  cache entirely (both ISBN and work lookups) while cache WRITES
  still land, so the accumulated cache file survives the run instead
  of being rewritten to just that run's entries. The flag's help says
  so; `--no-cache` remains the leave-the-cache-alone variant. Old
  `work:` cache keys (full title + author) are inert under the new
  fragment+surname keys and stay as harmless dead weight.
- **The misses worklist is append-per-run, never truncate.** Any
  later run, however small, used to clobber the accumulated list,
  which is how the October residue grew invisible. Each run appends a
  `# --- run <UTC stamp> (<mode>): N miss(es) of M queried` section
  carrying the id list and the usual `id<TAB>isbn<TAB>ddc<TAB>title`
  rows, and the file keeps the most recent
  `MISSES_RUN_SECTIONS_KEPT` (8) sections; pre-marker content from
  the single-run era counts as one legacy section until pruned. A
  hand-edited file is safe: the append heals a missing trailing
  newline (otherwise the next marker glues onto the last line and
  fuses the sections permanently) and the legacy read decodes with
  `errors="replace"`, so a stray byte never kills a finished pass at
  its tail.

Test evidence: the new `TestWorkFragmentAndAuthorFilter`,
`TestSruResponseGate`, `TestParseModsForAuthor`,
`TestRefreshBypassesResponseCache`, and `TestMissesWorklistSections`
pin every half of all four fixes at unit and flow level; the existing
fallback flow tests pass unchanged (the mocked seam absorbs the new
`max_records`/`author` kwargs).

# 3.73.0 (2026-10-23)

### The cquarry 1.28.1 floor: text-family custom-column writes preserve non-breaking spaces like the 9.17 GUI (issue #35)

Calibre 9.16's whitespace collapse silently destroyed the three
non-breaking spaces (U+00A0 NO-BREAK SPACE, U+2007 FIGURE SPACE, U+202F
NARROW NO-BREAK SPACE) because Python's `str.split()` treats them as
whitespace, and upstream 9.17 shipped `normalize_whitespace` to
preserve them after users hit the corruption in text and comments
columns. This frontend's write verbs pass values straight through
`set_custom_column`/`add_custom_column_values` with no reduction of
their own, so on the old floor a `--set-column` value carrying an NBSP
stored corrupted bytes that disagreed with what the 9.17 GUI writes to
the same column. The fix is the floor bump (the issue-#12 precedent):
no frontend code changed.

- **`pyproject.toml` now demands `cquarry>=1.28.1`, and the spec's
  Dependencies line, 2.1 floor sentence, and per-bump list moved with
  it.** Under the new floor every text-family custom-column write
  normalizes through the NBSP-preserving collapse: interior
  breaking-whitespace runs still collapse to one space and ends still
  strip (a trailing NBSP strips away with them), but the three
  non-breaking spaces survive interior runs in single-valued text,
  series, enumeration, multi-valued items, and appends. Enumeration
  values are still adapted before validation, so an NBSP spelling
  matches no listed value and raises, same as upstream.
- **One version-gated seam test pins the round-trip:**
  `TestSetColumnNbspParity` (skipped below 1.28.1) drives `--set-column`
  over a value carrying all three non-breaking spaces plus breaking
  runs and asserts the exact stored form: spaces intact, runs
  collapsed, ends stripped.
- **Previously corrupted values stay as stored** (the fix changes new
  writes only); if any exist in a library they are a one-off repair
  lane, not a migration. Also in 1.28.1: `add_data_file` writes through
  a temp file + atomic replace; this CLI does not call that verb, so it
  does not drive the floor.

# 3.72.0 (2026-10-22)

### The cover-import batch: `run phase2` extracts the EPUB's own declared cover at import, so verb-door imports land `has_cover=1` like the GUI door's (issue #34)

The 2026-10-22 noir batch was the first fully verb-run phase 2, and
every import landed `has_cover = 0` on the linter's EVERY_BOOK_COVER
check even though 7 of the 8 source EPUBs carry a declared cover
(EPUB2 `<meta name="cover">` or EPUB3 `properties="cover-image"`) with
the image present in the archive. The GUI import door auto-generates
covers; the verb door never extracted one. The cquarry side was
already correct (`add_book` accepts a cover, path or bytes); the gap
was the verb's import path.

- **`run phase2` now extracts the declared cover before `add_book` and
  passes it in the same batch.** New module
  `src/cquarry_cli/coverfind.py` (the epubdates.py sibling),
  `declared_epub_cover(path)`: the EPUB2 declaration
  (`<meta name="cover" content="id">` resolved through the OPF manifest
  item that id names) first, the EPUB3 declaration (the manifest item
  whose `properties` carry `cover-image`) second, and the largest
  archive entry whose basename contains "cover" and whose extension is
  a raster image last. Preference is TIER-ordered, never size-ordered
  across tiers: a resolving declaration beats any named-cover image at
  any size; only the fallback tier compares sizes. The name gate is the
  point: one batch file declared a cover path absent from its archive
  while unrelated internal images existed, and "largest image in the
  archive" would have catalogued a distributor logo as the art.
- **Every candidate must resolve to real archive bytes AND sniff as
  JPEG/PNG** (`cquarry.helpers.sniff_image_format`, the same gate
  `add_book` applies sniff-or-raise): a declared SVG, a declared path
  not in the archive, or any content-level failure (not a zip, no
  rootfile, malformed OPF) falls through to the next tier, and a file
  with no usable cover anywhere imports uncovered EXACTLY as before -
  `has_cover=0`, never a refusal. The library linter's EVERY_BOOK_COVER
  check is the surfacing mechanism for genuinely cover-less files,
  exactly as issue #34 specifies. Hrefs resolve against the OPF's
  directory inside the zip, percent-decoded, fragment-stripped.
  Non-EPUB imports never open the extractor (the gate is the entry's
  format).
- **The manifest shape is unchanged.** A cover that lands records
  `declared EPUB cover applied` in the entry's existing `fixes` list;
  an absent cover records nothing (byte-identical to 3.71.0's manifest).
  The phase-3-import skill's 5.9 workaround paragraph (the per-batch
  manual `set_cover` mini-batch) is retired in the same release.

# 3.71.0 (2026-10-21)

### The notation-and-initials batch: the duplicate screen reads a 10-form and its 13-form as the ONE edition they are, and a middle initial no longer splits one author in two (issue #33)

The oct-21 wave's A Pattern Language rip sat next to the held #1982 and
both screen doors passed it: the rip's stamp carried the ISBN-13
(9780195019193) and the bare author form (Christopher Alexander), the
held book carries the ISBN-10 (0195019199) and the middle-initial form
(Christopher W. Alexander). The keypair search matches identifier
values exactly, so the two notations never met; the engine's exact
`author:=` search cannot supply a book whose author carries an initial
the file's stamp lacks; and the 3.68.0 evidence rule read two valid,
textually different ISBNs as evidence AGAINST a duplicate. Same
edition, three separate no-ops.

- **ISBNs compare through their 13-form.** `_isbn13_form()` builds the
  comparison value: a 13-form passes through, a 10-form converts
  through the 978 Bookland prefix with a recomputed check digit,
  anything unshaped is None and can never bind (the issue-#28 shape
  gate runs first; the arithmetic never sees an X outside the check
  position). No checksum requirement, matching that gate: mechanical
  conversion preserves whatever equality the pair already had, and a
  typo converts to a 13-form nobody holds. Within the batch, the bind
  compares canonical forms, so a 10-form and its 13-form bind as the
  one edition they are; two VALID but different ISBNs still count as
  evidence against a duplicate (the canonicals differ), and identical
  junk still reads the plain title+author basis.
- **The library keypair search also tries the cross notation.** After
  the direct search, a 978-prefixed 13-form searches its 10-form and
  the reverse (`_isbn_cross_form()`; a 979-prefixed 13-form has no
  10-form and searches once). The live pair now surfaces with the
  basis `isbn 9780195019193, 13-form of 0195019199`: both spellings
  quoted, 13-form first, order-free (`_isbn_pair_basis()`). Digit-
  identical producer punctuation variants (`978-0-14-044568-8` vs
  `9780140445688`) now bind with the plain single-value basis;
  3.70.0 read that pair as a conflict.
- **The first-author leg drops middle initials before comparing.**
  `_same_author_tokens()` matches identical folded names outright
  (3.70.0's string equality, which the non-Latin names with no ASCII
  tokens still need) and otherwise compares token sets with the
  single-letter tokens removed: "Christopher W. Alexander" and
  "Christopher Alexander" are one author; every multi-letter token
  still compares, so genuinely different names stay different.
- **The library door supplies candidates through a surname search.**
  The engine's exact `author:=` cannot see past a middle initial, so
  the relaxed supply is an `author:<last-token>` search (a real word,
  never a one-letter substring scan) whose candidates pass the author
  token gate against ANY of the book's authors before classify_titles
  judges. A name with no usable surname token (initials-only,
  non-Latin) falls back to the exact search, the 3.70.0 behavior.
  Same-surname different-author books stay out; the gate is what
  turned the surname search's ~60 live "Alexander" candidates into
  exactly #1982.
- **`_isbn_valid` carries the shape gate too** (the review's find): a
  junk reduction with an X outside the check position used to be a
  latent `int()` crash on the conflict path; it is simply not valid
  now, and an identical junk pair keeps the plain title+author basis
  3.70.0 gave it (pinned: `X123456789`, `123456789012X`).

Verified against the live library: the stamped APL file that passed
silently yesterday now hits #1982 through the cross-notation keypair,
and the surname supply adds zero related noise. New tests pin the
conversion both directions (including the X check digit and the 979
dead end), the cross-notation library and within-batch binds, the
middle-initial author gate at both doors, the initials-only and
non-Latin fallbacks, and the survived evidence rule.

# 3.70.0 (2026-10-21)

### The staging-dir batch: phase 1's inventory walk skips a populated completed/ under the vetted root (issue #32)

A post-staging vetting pass over `~/Downloads` inventoried the 184 files
already staged into `~/Downloads/completed/` alongside the 8 new
re-source arrivals and minted a manifest whose approved list double-
covers the signed completed/ mint; signing it would have re-imported
184 books in one phase-2 run with nothing catching it (the duplicate
screen reads the library, which does not have them yet). The
import-agent handoff believed the walk already skipped the staging
dir; it never did. `_inventory` has recursed everything except
`/_quarantine` and `/_stamp_backups` since Phase 17, and the handoff's
observation described an empty staging dir, not code.

- **`_inventory` skips `completed/` under the vetted root, consistent
  with `_quarantine`.** The staging contract says `completed/` holds
  exactly what phase 2 should import, so staged files are the signed
  mint's job, never the vetting pass's; a re-source round now mints its
  vetting manifest over the top-level arrivals alone, and the staged
  set stays owned by the completed/ manifest it was signed under. The
  skip matches the name anywhere under the root (a nested `completed/`
  is staging-shaped too), and the vetted root itself is exempt: the
  documented step-5c invocation, `cquarry run phase1
  ~/Downloads/completed`, still inventories the staging tree it was
  pointed at, trailing slash included. The skip is silent, like the
  `_quarantine` skip.
- **The other phase-1 scans are unchanged by design.** `_pdf_battery`
  and the duplicate screen take the inventory list, so they shrink with
  it; audit_drm's directory scan still walks the whole tree, but its
  verdicts are consumed only per inventoried entry, so rows for staged
  files are inert. Nothing about how a manifest over the staging root
  itself is built changes.

Pinned by four tests in TestRunPhase1: the populated staging dir is not
inventoried, its subtrees neither, the staging root itself still is
(with and without a trailing slash), and an end-to-end phase-1 run over
a tree with staged files mints an approved list holding the top-level
arrival only.

# 3.69.0 (2026-10-17)

### The identifier residual batch: the reconcile diff collapses identifier whitespace on both sides, and the package-slot rewrite no longer skips uuid-typed slots (issue #31)

One live book (The Chrysalids, #10842) reported `still differs:
identifiers` on every `--apply` pass, byte-identical OPF each time. The
flagged pair was never the stale uuid slot the issue names: calibre's
OPF reader drops uuid- and calibre-typed identifiers before ebook-meta
prints anything, so that element is invisible to the diff. The real
pair was the stored LC call number's double space.

- **db_record hands the diff the same collapsed form the file side
  parses.** The stored `lcc` value `PR6045.Y64 C48  1992` keeps its
  double space through the embed (calibredb writes it verbatim) and
  through ebook-meta (the reader strips only the element edges), but
  parse_identifiers runs norm_text over the whole Identifiers line and
  collapses whitespace runs, while the DB side compared
  `.strip().lower()` raw: the two spellings could never match, and no
  writer could close the drift it reported. db_record now reduces every
  identifier value through the same norm_text + lowercase the file side
  applies, which is also the comparison form the normalization pass
  builds its targets with, so diff and writer judge one pair one way.
- **The package-slot rewrite fires for uuid-typed slots.** The 3.63.3
  rule rewrites a stale package unique-identifier element in place to
  `calibre:<books.uuid>`, but the branch order let a slot typed `uuid`
  (or `calibre`) reach the writer-scheme keep first, so The Chrysalids'
  slot kept a foreign books-uuid forever. The stale-slot check now
  precedes the keep: any slot content that is not already the canonical
  `calibre:<books.uuid>` form rewrites in place (id attribute and
  position stay), a pass over an already-canonical file is
  byte-identical, and without a books.uuid a writer-scheme slot keeps
  standing while any other stale slot refuses the pass exactly as
  before. Non-package calibre/uuid elements keep as always.

Both halves are pinned against the live shapes: the double-spaced call
number (a real-sqlite db_record test plus the writer's verbatim-keep),
the foreign uuid slot rewritten and idempotent, and the already-
canonical slot never rebuilt.

# 3.68.0 (2026-10-15)

### The duplicate-triage batch: identifier bindings shape-gated, match evidence in every refusal detail, and the wave stamp driver as a tool (issues #28, #29, #30)

Three issues out of the 2026-10-15 wave (378 files, two false-binding
refusal classes, and the fifth hand-rolled stamp driver): the duplicate
screen now binds only on real identifier shapes, every refusal names
the field that bound it, and the driver that took the oct-15 wave down
twice is a script with the coverage assert built in.

- **The screen binds identifiers by SHAPE, not by value (issue #28).**
  Poem of the Cid and Return to Nevèrÿon were refused as duplicates of
  each other because both amateur conversions carried the SAME junk
  dc:identifier: the tutorial template's own URL, typed isbn by the
  converter, which calibre faithfully reports in its Identifiers line.
  An identical value now binds (within the batch and in the library
  keypair searches alike) only when it is ISBN-shaped (10 or 13 ISBN
  characters once everything outside [0-9Xx] strips, the house
  normalization, so dashed, spaced, and dotted producer spellings all
  compare equal; checksum NOT required, so a same-typo pair out of one
  rip's source still binds) or ASIN-shaped
  (B + 9 alphanumerics; an ISBN-shaped value filed under the asin type
  still binds, the pre-2001 ASINs ARE ISBN-10s). Junk URLs and uuids
  bind nothing at either site.
- **Two VALID but different ISBNs are evidence AGAINST a duplicate
  (issue #28's second half).** The same wave's completed/ mint refused
  seven Heaven Official's Blessing volumes as mutual duplicates because
  one slice agent had stamped them to an identical title; every pair
  carried a checksum-passing, different ISBN that said distinct all
  along. When both sides of a title+author duplicate carry valid but
  different ISBNs the refusal no longer fires at all (the stamps were
  the defect, and the phase-1 skill's title-form census rule covers the
  stamp-side fix); a valid-vs-junk difference is not evidence, and the
  pair still binds. The accepted trade: a genuinely two-edition pair
  (same title/author, paperback vs hardcover ISBNs) also stops
  refusing -- the held-copy screen and phase 3's byte-identity floor
  remain the backstops for that class.
- **Every duplicate refusal names its binding evidence (issue #30).**
  Library hit descriptors carry `basis`: the field that matched, in
  search order ("isbn <value>", "asin <value>", "title+author").
  Within-batch records carry a `batch_duplicate_basis` map keyed by the
  sibling path, and the title+author route names the ISBN state
  ("title+author, isbn absent on one side", "title+author, isbn
  differs: <a> vs <b>"). `_screen_duplicates` hands the map out as
  `basis` beside the refusal split, and `_duplicate_detail` suffixes it
  onto both the library-hit and batch-sibling names, so the CQ#28 pair
  and the seven-volume collapse are diagnosable from decisions_needed
  alone. A refusal without the evidence (a mocked seam) renders exactly
  as before.
- **`scripts/drive_stamps.py` is the wave stamp driver (issue #29).**
  The five hand-rolled copies (oct11 through oct15, one per wave) were
  the same driver adapted by string-replace, and the adaptation
  silently matched nothing twice on 2026-10-15: the copy ran twice
  against the WRONG WAVE's stamp table, saved its results into the
  wrong wave's directory, and only its hand-written coverage assert
  kept both runs harmless. The tool owns the whole contract now: it
  loads a researched stamps map (filename basename -> {title, authors,
  publisher, isbn, cut, notes}; a NONE/empty value OMITS the flag,
  never writes the literal string), coverage-asserts the map against
  the ACTUAL target directory passed (keys minus `--discard` entries ==
  top-level ebook files on disk, the diff named both directions, the
  loaded size printed before anything runs), dispatches
  stamp_epub.py/stamp_pdf.py by extension with `--apply --backup-dir`,
  continues past failures naming the remainder, and writes
  stamp_results.json beside the stamps file by default. Bad rows (no
  stampable field, non-list authors), a backup dir inside the target,
  and a results path inside the target or equal to the stamps map all
  refuse at exit 2 before anything runs; MOBI/AZW3/DJVU entries ride
  the coverage assert and are named skipped (the phase-1 skill routes
  them by hand). Dry-run by default; `--apply --backup-dir` writes.

# 3.67.0 (2026-10-14)

### The triage batch: machine-format stdout hygiene for the ISBN audit, the fetch-apply seam pinned field-limited, and the provenance stamp proven live (issues #25, #26, #27)

Three issues filed against the same question: does the acquisition pathway
actually do what its contract notes claim? One was a real hygiene gap, one
was a contract worth pinning, and one dissolved under evidence: the verb it
blamed had never run.

- **`audit_isbns.py` machine formats keep stdout to the payload (issue
  #27).** `--format json` and `--format tsv` move the vir_tui banner and
  the setup-error prose to stderr (text mode is unchanged, and the
  progress bar was already on stderr), so `json.load` on captured output
  and a `tsv` redirect work without offset hacks. A `--json FILE` flag
  writes the same payload `--format json` prints, beside any format's
  human output (the `check_pdf.py` shape), and the exit contract is
  untouched. `TestMachineOutput` drives `main()` end to end over a
  fixture library and pins every stream.
- **The fetched-record apply seam is pinned field-limited (issue
  #26).** The 2026-10-04 and 2026-10-15 arrivals that carried bare genre
  tags and a machine-set rating were injected by the manual import
  passes' own metadata fetch, not by this repo: `_apply_opf` writes six
  descriptive fields and structurally ignores everything else a fetched
  OPF carries, `_apply_backfill` writes only plan-requested fields, and
  phase 2 actively clears tags and rating at import.
  `TestApplyOpfWritesNoReaderCuratedFields` pins the seam so a future
  fetch path cannot start writing reader-curated fields silently:
  `dc:subject` elements and rating meta never land, curated rows
  survive, and nothing is added from zero.
- **The phase-2 provenance stamp is proven live, and the wholesale
  'Anna's Archive' waves never ran the verb (issue #25).** Every
  manifest from the six waves (2026-10-10 through 2026-10-14, all 17
  files) carries zero `imported_id`s, the field `run phase2` itself
  writes and saves, so the books arrived through the manual import path,
  which stamped its own `#source` values. The verb's stamping was
  drilled end to end on a scratch sandbox library with the real
  binaries (calibre 9.x ebook-meta and calibredb, bindery, cquarry
  1.28.0): a phase-1 mint over three fixture EPUBs (an
  `-- Anna's Archive` trailer, a `(z-library.sk)` marker, a bare name)
  signed and imported in one batch landed per-book provenance exactly
  (`Anna's Archive`, `Z-Lib`, `Z-Lib`), with `#audience` stamped
  alongside and the manifest recording the imported ids. No code
  changed; the in-batch guard was already verifying the thing it
  claims.

# 3.66.0 (2026-10-14)

### The wave-lessons batch: the research extractor stops being hand-rolled, the PDF stamper heals bad xrefs and arbitrates blind read-backs, and bare-name provenance seeds Z-Lib (issues #21, #22, #23, #24)

Every one of these started as the same sentence in the 2026-10-14 wave
log: a tool refused or misread a file, a human diagnosed it in one pass,
and the fix was "do that by hand next time too". The xref-damaged PDF
that passed the vetting battery then refused exiftool's write; two more
PDFs failed the stamp verify while exiftool held every stamped value
correctly; a bare-name file needed the same one-line provenance
correction every wave has made since 2026-10-12; and the fourth
hand-rolled copy of the research evidence extractor briefly emptied the
front matter for 87 of 111 EPUBs before a thin-front census caught it.
Each disposition is now in the tool that owns it.

- **`scripts/extract_stamp_evidence.py` is the wave evidence feeder
  (issue #24).** One JSON row per file with the field set that
  stabilized across the four waves: `file`/`path`/`fmt`, `seed` (the
  ebook-meta display dump: title, author(s), publisher, published,
  languages, isbn, identifiers -- deliberately the raw fields, the
  research pass wants the ISBN line phase 1's stamp seeding refuses; a
  read calibre refuses -- nonzero exit or its own guess plus a stderr
  traceback -- is seed=None + error, the run.py guard),
  `opf_ids` (the OPF's dc:identifier values), `front` (first 4 spine
  documents, or `pdftotext` pages 1-4), `isbn_snips` (copyright-page
  shapes; the label gap crosses the "ISBN-13:"/"ISBN 13:" spellings),
  `provenance` (the same seeder phase 1 uses, imported from
  `cquarry_cli.run` behind a 3.66.0 floor check -- the issue-#20 skew
  shape: a stale module still seeds None, so below the floor the
  vendored fallback runs -- with the same fallback covering a lone
  deployed copy), and `error` (per-file, never fatal: one unreadable
  file does not kill the run). The OPF manifest and spine parse with
  ElementTree, `id` and `href` read as separate attributes of each
  `<item>`: attribute order cannot matter by construction, which is
  the regression that retired the hand-rolled copies. The thin-front
  census is built in as the extraction's quality gate: extracted rows
  whose front came back under `--thin-chars` (default 200) are listed
  in a THIN FRONT block and the run exits 1, because evidence that
  thin must be inspected, never trusted. Reads only: directory inputs
  list top-level files (a prior phase's `_quarantine/` never sweeps
  in), and `--out` is refused when it would land inside a scanned
  directory or on a scanned file. The report is a bare list, the shape
  the wave consumers already read.
- **stamp_pdf heals the bad-xref write refusal (issue #21).** When
  exiftool exits nonzero and its output names a damaged xref ("Invalid
  xref table", "xref not found"), the file takes the 3.54.0 parse-crash
  recovery shape: exactly one `qpdf --replace-input` rebuild with the
  page count verified preserved (a changed count restores the backup
  and keeps the failure), then one stamp retry. The recovery block is
  shared; the diagnosis (`_crash_detail` or `_xref_detail`) is what the
  notice prints. Every other rc != 0 shape stays an immediate
  STAMP_FAILED, and a retried refusal is never rebuilt twice. The
  battery gap the issue named as secondary is left as-is: check_pdf
  reads qpdf's exit code alone by contract, and with the stamp-side
  heal landing the gap is cosmetic.
- **stamp_pdf arbitrates a blind ebook-meta read-back with exiftool
  before declaring STAMP_FAILED (issue #22).** On a verify mismatch the
  disputed fields are re-read through one `exiftool -j -a -G1` pass
  over the tags the stamp actually writes (docinfo Title and
  XMP-dc:Title, docinfo Author and XMP-dc:Creator, XMP-dc:Publisher,
  docinfo Keywords; any group's copy passes, list tags count
  element-wise and joined). A field exiftool holds was a blind
  ebook-meta read -- the 2026-10-10..14 class (Learning Blender, Love
  unto crypt, Martin Guerre, The Sweet Science), where the stamp had
  landed and only the reader was blind -- and the stamp verifies, with
  the arbitration on the record ("read back blind on: isbn"). A field
  exiftool also fails to hold is the stubborn-XMP class proper and
  still fails with the new message naming both readers. A dead or
  unparseable arbitration read leaves every disputed field failed
  (fail-closed: a blind arbiter never certifies a stamp). EPUB
  verification never arbitrates; ebook-meta reads EPUBs reliably.
- **phase 1 seeds provenance `Z-Lib` for markerless bare-name files
  (issue #23, the standing 2026-10-12 ruling).** The ruling left no
  None case -- marker files seed their site, bare names seed Z-Lib --
  so `_provenance_from_filename` now returns the enum value instead of
  None, and the wave's hand correction becomes a verify. The manifest
  seal, phase 2's cc6 stamp, and the review step all take the seed
  unchanged; pre-3.66 manifests carrying None remain signed history.
  Supersedes the 3.35.0 rule ("absence of evidence is not a source"):
  the rule served while the corpus's provenance was genuinely open;
  four waves of hand corrections are the evidence it is not.

# 3.65.0 (2026-10-14)

### The version-skew batch: the scripts self-identify their toolchain, reconcile floors its module, and the read-back arbiters a refused normalization (issue #20)

The evening phase-3 run chased a ghost: `uv tool upgrade calibrequarry`
put the `cquarry` binary at 3.64.0 while the pip-installed `cquarry_cli`
module stayed at 3.63.4 (the step-0 pip list named cquarry,
bindery-cli, and vir-tui but not calibrequarry), and everything the
companion scripts ran was one #16 fix behind the binary with nothing on
the record. Reconcile's identifier normalization refused eight
default-namespace EPUBs the current module handles silently, and the
skew was findable only by comparing `pip show calibrequarry` against
`cquarry --version` by hand. The upgrade command is fixed in the skills;
this release makes the tools self-announcing so the next skew diagnoses
itself.

- **Every `scripts/` entry point announces its toolchain.** One line on
  stderr, first thing after the arguments parse:
  `toolchain: cquarry 1.28.0, vir_tui 2.5.0, cquarry_cli 3.64.0`. The
  line prefers the version of the module object the process actually
  imported (a checkout fallback's src/ copy reports itself) and falls
  back to the installed distribution metadata, `absent` for a package
  that is not installed at all; it never imports anything and never
  touches stdout, so machine-report contracts (check_pdf's JSON) stay
  clean. The import is resilient: a lone deployed copy with no
  `version_guard.py` beside it (the documented deploy-a-copy pattern)
  runs exactly as before, announcing nothing; in reconcile the skipped
  floor check says so on stderr instead of vanishing silently. The
  shared helper is `scripts/version_guard.py`.
- **reconcile_file_metadata.py floor-checks the module it imported
  (the strong half of the issue's fix).** The identifier pass's
  behavior moved in 3.63.5 (the default-namespace EPUB3 synthesis), so
  an older module refuses files the current code handles silently --
  exactly the skew symptom. The script now refuses at startup, exit 2,
  naming the version found, the floor required, and the fix command
  (`pip install --user --upgrade calibrequarry`); the version that
  counts is the imported module's own `__version__`, never the dist
  metadata, which can lag a checkout. Unreadable refuses too
  (fail-closed, the pgrep-guard shape).
- **A refused normalization is judged by the read-back re-diff, not by
  the refusal itself (the issue's secondary nit).** The live run's
  apply log reported eight "identifier normalization failed" lines
  where the follow-up dry run found one drifted file: several refusals
  rode files the embed had already brought in sync, so the failure
  count overstated the work remaining. The apply pass now holds
  normalization refusals per file and arbitrates them after the
  read-back: a file still drifted keeps its refusal as a failure (the
  issue-#6 durable FAILURES-block contract is unchanged there), a file
  the read-back finds in sync is demoted to a NOTES line with the
  "(already in sync)" suffix and does not fail the run, and the DONE
  line counts the demoted passes. An unreadable read-back keeps the
  failure (silence must not stand in for a file nobody saw).
  Contract change, pinned: a refused normalization over an in-sync
  read-back used to fail the run; it is now a note at exit 0.

# 3.64.0 (2026-10-13)

### The evening-wave batch: edition-tag stripping, the refusal-split detail, and the preempted-consent record (issues #17, #18, #19)

Three follow-ups from the 2026-10-13 evening wave (117 files), two of
them aimed at the duplicate screen 3.63.7 shipped hours earlier.

- **Edition tags no longer defeat the title judge (issue #17).** The
  screen passed a second copy of The Rust Programming Language with
  zero candidates: the stamp correctly strips the edition tag from new
  arrivals, so the new title read "The Rust Programming Language"
  while the held book is "The Rust Programming Language, 3rd Edition",
  and the judge had no opinion (no shared ISBN or ASIN either). The
  Linux Command Line 3rd passed the same way and was caught only by
  hand. The judge now strips the ordinal edition forms (", Nth
  Edition", ": Nth Edition", "Nth ed.") from BOTH titles wherever it
  compares, the way the imprint batch strips storefront tags, with the
  same safety rules: the strip fires only where an annotation can end
  (segment end, colon, comma, semicolon, a closing bracket), so prose
  like "the 2nd edition of..." and non-edition shapes ("Code" vs
  "Code: Version 2.0") still compare as title text, and the volume
  annotations the series rules read stay on the raw title. The judge
  still does not decide edition-vs-duplicate: the Ghidra shape (a
  genuinely new edition whose stripped title matches the held one
  exactly) keeps surfacing, and the operator judges the copies.
  Live-drilled end to end against a scratch calibre 9.16 library on
  the issue's exact Rust shape: the held book lands in library_hits.
- **The duplicate decision's detail tells its two refusal classes
  apart (issue #18).** Two files of one edition sharing only a
  mobi-asin arrived together; the screen's raw output was exactly
  right (library_hits empty, batch_duplicates naming the sibling), but
  the runner's decision detail read "matches an existing library
  book" for both copies, and triage queried the library by title and
  ASIN for a book that was never there. The screen seam now hands the
  runner the refusal evidence the report always carried
  (`_screen_duplicates` grew an optional `refusals` dict beside
  `notes`; the refused-set contract is unchanged), and the detail
  reads "matches an existing library book: #id title", "matches
  another file in this batch: file", or both when both fire. A
  refusal without the breakdown reads a neutral "class breakdown
  unavailable" instead of guessing a class.
- **A repair sweep that preempts the consent gate leaves a record
  (issue #19).** The vetting pass flagged a lossy repair set (The
  Black Man's Burden, pagination x22) into the batch manifest; the
  step-3 repair sweep then ran `bindery library --sweep --only all
  --apply --all`, whose `--all` includes the lossy strips; and the
  completed mint's fresh battery read the file `lossy: false`, so the
  lossy_consent decision silently vanished from the signed manifest.
  Whether Brandon ever sees a lossy decision was order-dependent on
  which skill-sanctioned step-3 variant the run used. The mint now
  detects the shape: when an earlier SAME-DAY manifest recorded a file
  lossy-pending and this mint's battery (bindery present and run)
  reads it clean, the file's `repairs` note names the earlier
  manifest, lists the strips it recorded, and says they were applied
  outside the consent gate; the phase-1 summary prints a
  preempted-consent count. Informational by design: the strips already
  happened, so a blocking decision would gate the import on a moot
  consent. No note fires when the fresh mint still reads the file
  lossy-flagged (the pending state stands), when no fresh battery ran
  (no evidence either way), or when a same-day manifest already records
  the strips as applied: there the consent path ran (an --apply-lossy
  mint, or phase 2 consuming an in-manifest resolution) and its own
  record is the history, so claiming the sweep did it would be a false
  WHY. The phase-1 skill's step-6 workaround paragraph now points at
  the note.

# 3.63.7 (2026-10-13)

### The duplicate-screen keypair and imprint batch (issue #13)

The pre-import duplicate screen missed a same-edition duplicate on the
2026-10-11 live run: `The Mabinogion (Sioned Davies (Translator))` was
a byte-comparable copy of held book #10113, but the screen reported
zero candidates. Three independent factors stacked: the rip carries no
ISBN (only `mobi-asin: B005Q8EAEI`, the same value the held book
carries, and the screen matched only ISBNs against the library); the
rip's embedded title carries an imprint tag (`The Mabinogion (Oxford
World's Classics)` vs the held `The Mabinogion`), which left the title
judge with no opinion; and the rip's author is translator-form
(`Davies, Sioned`) against the held `Anonymous`, so the author gate
blocked the title path entirely. The screen now answers the first two;
the third is deliberately left to the hand-check rules, which this
release leaves honest by giving the screen the ASIN evidence.

- **ASINs are edition keys now.** `_embedded_fields` collects
  ASIN-type identifier values (`asin`, `mobi-asin`) alongside the
  ISBN, and `_library_hits` searches each through the search engine's
  exact-value keypair (`identifiers:=VALUE`), which matches ANY
  identifier type case-insensitively: a file-side `asin` meets a
  library-side `mobi-asin`. The uuid/calibre values the embed writer
  re-adds cannot collide with an ASIN-shaped string. The JSON report
  records carry the new `asins` key.
- **The same bind applies within the batch.** Two rips sharing an ASIN
  (across type spellings, case-folded) bind as `batch_duplicates`
  exactly like a shared ISBN, because rips that strip ISBNs keep
  ASINs.
- **The title judge strips the known imprint tags.** The judge's
  normalization (`normalize_title`, plus the full-title and subtitle
  comparisons) removes a curated, paren-scoped set (Oxford World's
  Classics, Penguin Classics, Modern Library, Everyman's Library,
  Norton Critical Editions, Loeb Classical Library, Vintage Classics,
  Wordsworth Classics, Barnes & Noble Classics, Bantam Classics,
  Signet Classics, Dover Thrift Editions) before judging, at any colon
  position, so the live pair classifies `duplicate` and two different
  imprints of one work collide into the hand-check class instead of
  passing silently. Unknown parentheticals (`Translated by ...`) and
  prose mentions (`The Penguin Classics Book`) compare as title text,
  as before; volume annotations still read the unstripped title.
- **Coverage:** the fixture library gains the held Mabinogion with its
  mobi-asin, and the tests pin the live shape end to end through the
  real search engine (ASIN hit across type spellings; the same fields
  without the ASIN still find nothing), the extraction (both ASIN type
  spellings kept, other types out), the within-batch ASIN bind across
  case/type variants, and the imprint verdicts (strip, collide,
  unknown-tag and prose safety).

# 3.63.6 (2026-10-13)

### The unreadable classification fix (issue #15)

Phase 1 flattened audit_drm's unreadable verdict into the quarantine
and decision reason `DRM: ERROR`: the live teacher was a dead 0-byte
EPUB download (The Truthful Art, the 2026-10-12 129-file run) whose
manifest decision sent triage down the DRM path, looking for Adobe
encryption in a file that is not a zip at all. audit_drm itself always
distinguished (its output line reads `ERROR [unreadable] <file>` and
its CSV carries the kind and the parse-failure detail); the runner's
`_drm_verdicts` kept only the status column and dropped the rest, and
the reason builder prefixed every problem row with `DRM:`.

- **ERROR rows carry their parse failure.** `_drm_verdicts` now returns
  `ERROR: {detail}` for unreadable rows (e.g. `ERROR: bad zip: File is
  not a zip file`), straight from the CSV's detail column; every other
  status (DRM, BENIGN, CLEAN, N/A, scan) stays the bare class, so the
  instrument pins and every mocked-seam test keep their exact values.
  The richer form also lands in `entry["checks"]["drm"]`, so the
  manifest's per-file checks record names the cause.
- **The quarantine gate reads the class, not the string.** The gate
  parses the first token before the colon, so a suffixed ERROR row
  quarantines exactly as before and the bare vocabulary is untouched.
  Quarantine behavior is unchanged: same is_problem set (DRM, ERROR),
  same dry-vs-move rails, same `manual_repair` decision kind.
- **The reason is its own class.** Unreadable rows read
  `UNREADABLE: bad zip: File is not a zip file` in the manifest's
  quarantines list and the manual_repair decision detail; a dead
  download and a real encryption block (`DRM: DRM`) are now
  distinguishable at decision-review time without opening the file.
- **Coverage:** a real-script instrument pin (a 0-byte epub produces an
  `ERROR:`-prefixed verdicts entry carrying `bad zip`), a verb test
  pinning the full `UNREADABLE: ...` reason in both the quarantines
  list and the decision detail, and detail assertions on the existing
  DRM and bare-ERROR tests. The phase-1-import skill's dead-download
  sweep paragraph (added on Brandon's side during the live run) now
  names the new reason shape.

# 3.63.5 (2026-10-13)

### The default-namespace EPUB3 fix (issue #16)

`normalize_epub_identifiers` refused EPUB 3's default-namespace OPF
form at both of its surgery preconditions, and the class was not
rare: 13 of the 223 books on the 2026-10-13 morning-wave reconcile
(12 held Bloomsbury/Baen-row rips and one Standard Ebooks file) stayed
drifted (`still differs: identifiers`) across repeated `--apply`
passes, each run reporting `identifier normalization failed`. The
shape: `<package>` binds the OPF namespace as the DEFAULT
(`xmlns="http://www.idpf.org/2007/opf"`, no `xmlns:opf` prefix
anywhere) and carries `xmlns:dc` on `<package>` rather than inside
`<metadata>`. That file is well-formed and calibre-readable; the pass
was refusing a legal shape, and the recorded workaround (hand-adding
redundant-but-legal namespace declarations to 13 books) is now the
pass's own job.

- **The OPF prefix is synthesized when the surgery must name it.**
  When the pass needs the namespace (a scheme-less package slot being
  rewritten, or any insertion) and no prefix is bound anywhere in the
  document, the new `_declare_namespaces` writes the binding
  (`xmlns:opf="http://www.idpf.org/2007/opf"`) as a declaration on the
  `<metadata>` opening tag: inside the block the surgery already owns,
  in scope for everything it emits, and found by `_opf_prefix_of` on
  the next pass, so the output is byte-stable (a converged file's
  second pass rewrites nothing). Removal-only passes still add
  nothing: `needs_opf_prefix` fires only when the surgery actually
  names an OPF-namespaced attribute, so the removal path keeps its
  byte-exact no-churn contract.
- **The dc binding check reads document scope.** The insertion
  precondition looked for the literal `xmlns:dc` binding inside the
  `<metadata>` block; a default-namespace package binds dc on
  `<package>`, an ancestor, and by XML rules the prefix is in scope
  inside the block. Both passes now accept the binding in the block or
  anywhere before it (in an OPF, that is `<package>`). A dc binding
  nowhere in scope still refuses: dc-namespaced content without the
  binding is malformed XML no embed could have produced, so the
  conservative refusal for genuinely unnamable shapes stays.
- **The same scope hoist went into `canonical_dc_dates`**, the sibling
  precondition in the date pass, so a default-namespace file that
  needs a date INSERTED does not die on `dc:date normalization
  failed` right after this fix teaches the identifier pass to proceed.
- **Coverage:** the sandboxed fixtures gain the exact live shape
  (default-ns package, dc on the root, scheme-less producer slot) in
  four identifier tests and one date test;
  `test_insertion_without_opf_prefix_synthesizes_the_binding` replaces
  the old refusal pin; a no-churn assertion joins
  `test_removal_only_needs_no_bindings`; and the live read-back class
  (real `ebook-meta`, skipped on CI) gained the default-namespace
  variant: the synthesized output reads back as exactly the database
  set. The round-trip was verified live on calibre 9.16 before the
  tests were written.

# 3.63.4 (2026-10-12)

### The cquarry 1.28.0 floor (the entity case-change wave)

A dependency-floor adoption in the 3.63.1/3.63.2 pattern; no frontend
code changes, one version-gated seam test. cquarry 1.28.0 (2026-10-11,
cquarry#6) fixed the silent case-variant no-op that motivated this
repo's canonical-form linter in the first place: `set_publisher(id,
"DAW Books")` on a `Daw Books` row used to resolve NOCASE and report
already-so, changing nothing. All three live occurrences (ABRAMS/Abrams
2026-10-04, Daw/DAW and ROC/Roc 2026-10-11 at 40 books) came through
this CLI's write verbs, and on the 1.27.0 floor they still ran the old
semantics. The bump is how the fix reaches the workflow.

- **Floor: `cquarry>=1.28.0`.** pyproject, the spec Dependencies line,
  and spec 2.1's prose floor sentence + per-bump list all move
  together (every carrier version-sync-pinned since 3.63.2).
- **A case-variant write consolidates now.** A name matching an
  existing entity row only by case re-cases the shared row (upstream
  `change_case`), touches and queues every linked book for OPF resync,
  and the setter returns True, so the linter's canonical-form finding
  clears through the write itself. Reporting shifts, correctly: batch
  summaries count a re-case as "applied" where it previously read
  "already-so", and a re-case dirties MORE books than the calling one
  (that is the spelling propagating). `add_tag` stops INSERTing
  duplicate case-variant rows; `remove_tag` gained a NOCASE fallback.
  `--rename-entity` remains the tool only for PRE-EXISTING
  case-duplicate rows: cquarry no longer creates them and deliberately
  does not heal them.
- **`TestSetPublisherCaseChangeParity`** (version-gated, skipped under
  cquarry < 1.28.0) pins the seam through the CLI verb: a case-variant
  `--set-publisher` re-cases the shared row in place (exactly one row,
  no case-duplicate created), the re-case propagates to every book
  sharing the row, and a repeat write stays stable. Full suite 998
  green against the 1.28.0 user-site install. CI installs cquarry from
  main, so main was already green under the new semantics; the bump is
  a behavior guarantee, not breakage repair.

# 3.63.3 (2026-10-11)

### The identifier-set convergence pass (the #11 reopen: the writer side)

The 3.63.0 read side was right and ships unchanged, but the reopen
(2026-10-11 evening wave, 114 books, 5 books affected) proved the writer
never converges: `calibredb embed_metadata` does NOT regenerate the OPF
wholesale. Verified live on calibre 9.15/9.16 and against calibre's own
`opf2.py`, the embed writer preserves the package's unique-identifier
`dc:identifier` element verbatim (its text is only reused when the
element's own scheme names a database type) and never removes
scheme-less identifier elements, so a deleted type in either shape
survived every re-embed, the read-back kept flagging identifiers, and
repeated `--apply` passes oscillated instead of converging. The evening
wave needed a hand surgical OPF edit on all five books; this release
makes the tool do it.

- **New post-embed pass: `normalize_epub_identifiers`** (in
  `cquarry_cli/epubdates.py`, the dc:date pass's module, sharing the
  same locate-OPF/scope-to-metadata/whole-archive-rewrite machinery
  now extracted into `_rewrite_opf`). After every EPUB embed,
  reconcile `--apply` and `run flush` rewrite the OPF's identifier set
  to exactly the database's, judged by the same rule the read-back
  diff applies: elements matching a database entry stay (first match
  wins, later duplicates go), the file-only extras (`uri`, `ean`,
  single-sourced as `FILE_ONLY_IDENTIFIERS` in epubdates) and the
  writer's own `calibre`/`uuid` schemes stay, everything else goes,
  missing database entries are inserted after the last identifier, and
  a stale package unique-identifier element is rewritten IN PLACE
  (id attribute and position kept; scheme and text become the book
  uuid under the writer's own `calibre` scheme, which the read seam
  never surfaces) so the package reference never dangles.
- **Scheme-less elements never satisfy an entry.** Calibre's reader
  runs scheme-less `urn:isbn:` values through `check_isbn`
  (dash-stripped, check-digit validated) while the diff compares raw
  stored values, so a kept scheme-less satisfier could read back a
  different value than it stores and never converge; they are removed
  (the embed writer itself never removes them, which is half the
  reopen) and the entry is inserted fresh in scheme'd form, which
  round-trips raw. A dashed curated isbn is carried by a dashed
  element for the same reason.
- **Same rails as the dc:date pass.** A file the surgery cannot safely
  rewrite (no metadata block, no uuid for a package rewrite, no
  namespace binding where the surgery must name a new element, no
  anchor for an insertion) is a named failure that fails the run on
  both streams; already-canonical files are byte-identical no-ops (no
  zip rewrite); the read-back re-diff stays the arbiter. `run flush`
  reports `epub_identifiers_normalized` in JSON and a text clause.
  `db_record` now selects `books.uuid` to feed the package rewrite.
- **Code-reviewer catches fixed pre-commit:** a database row whose
  TYPE is `calibre`/`uuid` (a legal identifiers-table shape colliding
  with the writer's own scheme) would have grown the file by one
  duplicate on every pass; it satisfies like any other entry now. The
  span regex runs self-closing-first so a self-closing element cannot
  swallow the next paired one.
- **Tests:** 26 new (surgery fixtures for every live shape, zip-level
  order/no-rewrite pins, re-export identity pins, flush seam + JSON +
  failure rails, a diff-interplay pin, and a live class reading the
  pass output back through the real ebook-meta, CI-skipped). Suite
  996 green; live-drilled end to end on a scratch calibredb library in
  a `CALIBRE_CONFIG_DIRECTORY` sandbox: the reopened shape converges
  on the first `--apply`, the second reads in-sync, and a full
  add-embed-clear-apply cycle converges both directions.
- **Known residue, recorded not fixed:** a database row whose type the
  read seam cannot surface (`calibre`, `uuid`) reads as permanent
  identifier drift, because no writer can put a value the reader never
  reports; the run names it as a residual instead of passing silently.
  AZW3/MOBI identifiers are unchanged: their embed writers are not the
  OPF, and any non-convergence there surfaces through the same
  residual mechanism.

# 3.63.2 (2026-10-11)

### The cquarry 1.27.0 floor (the author display-form parity wave)

A dependency-floor adoption; no frontend behavior changes, two seam
tests. cquarry 1.27.0 (also 2026-10-11) shipped the three issue-#5
follow-ups as one wave, completing the author display-form parity
story upstream started with 1.26.3: every author lookup keys by the
display form, the way Calibre's own AuthorsTable behaves.

- **Floor: `cquarry>=1.27.0`.** pyproject, the spec Dependencies line,
  and spec section 2.1's prose floor sentence and per-bump list all
  move together, and a new version-sync pin holds the prose sentence
  to pyproject's floor, closing the unpinned-carrier class the
  release-auditor caught going stale on 3.63.1.
- **The one frontend consumer is `--rename-entity authors`.** Its
  author lookup (cquarry's `rename_entity`: old-name resolution AND
  merge detection) now resolves the display comma form of a
  piped-stored row; 1.26 and earlier answered no-match. Raw-first
  resolution is untouched, so addressing a row by its stored piped
  spelling keeps working, deliberately. `TestRenameEntityDisplayFormParity`
  (version-gated) pins both directions at the verb.
- **The 1.26.3-era byline-repair caveat is retired.** "Repairing a
  reused piped row's sort takes the piped form, never the display
  comma name" described 1.26.3 exactly and is wrong on 1.27.0:
  `set_author_sort_name` resolves the display form too (along with
  `rename_entity`'s merge detection, `set_link_map(kind="authors")`,
  and `remove_entity_everywhere`). The display-form docs in the 3.63.1
  contract note and the phase-1 skill ledger are superseded by this
  release.
- **Also in the wave, no frontend seam:** `set_authors`/`add_book`
  display-normalize pipe-bearing inputs before resolution (a
  pipe-bearing creator string now behaves exactly like its comma
  form), and piped-stored authors' directories and format stems take
  the display form on each book's next write (pre-1.27 underscore
  layouts linger until then; the read side matches stored paths, so
  the tree audit and reconcile are unaffected).

# 3.63.1 (2026-10-11)

### The cquarry 1.26.3 floor (issue #12)

A dependency-floor adoption; no frontend behavior changes, one seam
test. cquarry 1.26.3 fixed `set_authors`/`add_book` crashing on
comma-bearing author names over piped artifact rows (upstream issue
VirInvictus/cquarry#5): the import path (`run phase2`'s
`wdb.set_authors(book_id, creators)` over verbatim metadata creator
strings), the set-write fixes path, and `add_book`'s author creation
all looked up only the raw spelling and died on `UNIQUE(authors.name)`
whenever a piped row already existed. The live teacher was a 143-book
import batch aborting at book 10083 on 2026-10-11; the batch machinery
rolled back cleanly and no data was hurt. 1.26.3 resolves incoming
author names through both spellings (raw first, then the piped form
the create path stores), mirroring upstream Calibre, whose author
lookups are keyed by display form and therefore never collide.

- **Floor: `cquarry>=1.26.3`.** pyproject and the spec Dependencies
  line move together (the version-sync test pins them).
- **One regression test at the frontend seam.**
  `TestSetAuthorsPipedRowParity` (version-gated, skipUnless the
  installed cquarry is at least 1.26.3) drives the `--set-authors` verb
  over a pre-seeded piped artifact row with the comma display name and
  asserts the reuse: the existing row linked, its stored spelling and
  hand-tuned sort untouched, no second author row, the book's
  author_sort recomputed to the display form, the OPF-resync queue
  carrying the book. Model: cquarry's
  `test_comma_name_reuses_existing_piped_row`.
- **Reuse semantics worth knowing (changed upstream, in the safe
  direction):** `set_author_sort_name` still resolves STORED spellings
  only, so repairing a reused piped row's sort means passing the piped
  form (`'John William Strutt| Baron Rayleigh'`), never the display
  comma name, or it raises `ValueError`; the display-form extension
  across the author write surface is recorded upstream as a follow-up.

# 3.63.0 (2026-10-11)

### fetch_library_codes: placeholder classifications read as a miss (issue #10)

The SRU parser took the 050 verbatim, so LoC's ebook-preview records
stored control numbers and acquisition placeholders as lcc identifiers
(`MLCM 2024/43047 (B)`, `CPB Box no. 305 vol. 19`, `ACQUISITION IN
PROCESS`, `Ephemera collection [item]`), and the children's-record
`[Fic]` shelf mark landed in ddc. 80 such values were found in the live
library on 2026-10-11 (roughly 70 pre-existing from earlier waves plus
10 from the 324-book `--sru-fallback` pass, whose work-level records
hit placeholder records more often); each one poisons the composite
column and rides reconcile into every embed.

- **`valid_lcc`/`valid_ddc` guard every path into the database.** The
  shape gates are the issue's suggested classification regexes, plus a
  placeholder gate naming the families that can still wear a
  classification shape (`MLC 2024/...` would pass the regex) or read as
  a placeholder outright (`IN PROCESS`). `parse_mods` checks per
  element, so a junk 050 on the first record is skipped and a later
  record's real classification still wins.
- **Cache reads sanitize too.** The on-disk cache carries entries
  written before the guard, so both cache-read sites sanitize, and one
  catch-all sanitize sits at the single consumption point before values
  become writes, report rows, or worklist lines (a value that arrives
  past `parse_mods` entirely is still caught). A sanitized junk-only
  entry reads as a clean miss, so `--sru-fallback` fires on it exactly
  like a fresh one.
- **Junk is a miss, not a code.** Nothing is written, the book lands in
  the misses worklist like any other gap, and no cache bump or
  migration is needed.

### reconcile: file-side identifiers the DB lacks are drift (issue #11)

After `wdb.clear_identifier` removed an identifier DB-side, the book's
EPUB OPF still carried the deleted `dc:identifier` (the deletion only
queues OPF resync; reconcile is the tool that embeds), and the
identifier diff's one-directional shape read that book as in sync: a
dry run said in sync, `--apply` embedded nothing, and the stale value
survived in the file until Calibre's next launch regenerated the OPF.
Observed live on the 2026-10-11 junk sweep: 72 EPUBs read in-sync with
stale values, 1 PDF drifted and embedded.

- **DB-is-source-of-truth runs both directions now.** A file-side
  identifier type the DB lacks is drift, because `calibredb
  embed_metadata` regenerates the OPF wholesale and `--apply` removes
  it. `verify_embedded` shares `diff_fields`, so the post-embed
  read-back judges the removal direction by the same rule and
  converges.
- **The recorded legitimate extras stay exempt.** `FILE_ONLY_IDENTIFIERS`
  (`uri`: the book uuid every embed re-adds; `ean`: publisher files
  keep them untracked) are still not drift, so strict equality is
  still not the rule and a freshly embedded book still reads in sync.
  PDFs are unchanged: their read-back never compares identifiers.

# 3.62.2 (2026-10-11)

### Every text-mode spawn decodes lossily (issue #9)

The strict-decode hole that killed the 2026-10-11 battery (3.62.1) was
not check_pdf's alone. Raised in the #8 close-out and approved as a
follow-up batch: 40 more spawn sites across `run.py`, `integrate.py`,
`news.py`, and seven scripts read piped tool output with `text=True`
and no `errors=`, so one non-UTF-8 byte in any tool's output (qpdf
echoing a PDF's raw bytes is the live teacher; `pdfinfo`, `exiftool`,
`calibredb`, and `ebook-convert` all write tool-chosen bytes) raised
`UnicodeDecodeError` inside `communicate()` and killed the caller.
All 41 text-mode sites in the tree carry `errors='replace'` now;
decode only, no rc handling or timeout semantics touched.

- **The blanket cannot rot.** A new AST tripwire in the suite walks
  every `subprocess.*` call under `src/` and `scripts/` and refuses
  any text-mode call (`text=`, `universal_newlines=`, or `encoding=`)
  whose `errors=` is not the string `"replace"`. The survey found 13
  sites; the tripwire's own first run found the rest
  (`compress_pdf.py`'s `check_output` spawns and `audit_truncation`'s
  capture are invisible to a capture-shaped grep), which is exactly
  the failure mode it exists to close for the next seam.
- **The tests absorb the kwarg.** The mocked seam fakes (28:
  24 in `test_integrate.py`, 4 in `test_news.py`) gained `**kwargs`, so the
  new argument rides through without weakening any assertion; the
  fakes still bind cmd/capture/text/timeout by name. Real-subprocess
  decode tests drive `run.py`'s `_run` and the stamp helpers'
  `ebook-meta`/`exiftool`/`qpdf` wrappers; the replacement-character
  assertions are locale-gated (a single-byte codec decodes every byte,
  so the crash class only exists under UTF-8).

# 3.62.1 (2026-10-11)

### check_pdf: a hung battery degrades per file (issue #8)

On a 268-file phase-1 run, the PDF battery died on one file (Building
Git, 733 pages) and took the phase-1 verb with it: `check_pdf report
unreadable: Expecting value: line 1 column 1`. Two crash modes shared
the one seam, `_run`.

- **The killer was the decode, not the timeout.** `_run` read tool
  output with `text=True` and no `errors=`, so any non-UTF-8 byte in a
  tool's output raised `UnicodeDecodeError` inside `communicate()`:
  qpdf echoes a PDF's raw bytes into its warning context (the live
  file's DocBook/FOP metadata and a damaged object stream supplied
  them), and an unhandled exception exits 1 with the `--json` report
  unwritten. The phase-1 verb's battery seam reads child rc 1 as
  "findings, report written", so it died on the empty temp file.
  `_run` now decodes lossily (`errors='replace'`); the consumers
  (detail-line truncation, presence checks, int parses) do not care
  about replacement characters.
- **A timeout no longer hides.** A `qpdf --check` that blows its
  120 s budget was caught and swallowed as a bare None, reported
  "unavailable", and the cause vanished (run alone, the live file
  checks in 0.5 s with benign warnings; the trigger was battery
  contention, environmental). It now names itself: the `qpdf_check`
  verdict is "timeout" with an advisory `qpdf_timeout` finding,
  deliberately outside the structural count, so the exit contract
  (0 clean / 1 findings / 2 setup error) is unchanged. The structural
  kinds moved to the `_STRUCTURAL_KINDS` constant to make that
  pinable. The other tool seams (page counts, fonts, text samples,
  images) read the `_TimedOut` sentinel as unavailable, unchanged;
  DJVU keeps its djvused-only path.

# 3.62.0 (2026-10-10)

### The within-batch screen reads filename-shaped records (issue #5)

Two z-lib rips of one book whose filenames render the author in
different orders (`Title (Bjarne Stroustrup) (z-library.sk, ...)` vs
`Title (Stroustrup, Bjarne) (...)`) passed the within-batch screen
silently on the 2026-10-10 wave (270 files). Both files were stripped
OPFs, so `ebook-meta` had nothing and fell back to the filename: the
whole stem as the title, Author(s) "Unknown" (verified live on calibre
9.15). The two records therefore already agreed at the author gate
("Unknown" == "Unknown"), and the miss was the title verdict, which
compared stems carrying the bracketed author segments in different
orders. The pair differed in every physical dimension, so nothing
downstream would have caught it either.

- **`_filename_seed()` parses the fallback shape.** When BOTH records
  of a pair look metadata-less (no authors, or the "Unknown"
  placeholder), the screen compares parsed seeds instead of the raw
  stems: the first parenthesized group as the author segment, the text
  before it as the title, and the author as an order-free token set, so
  "Last, First" matches "First Last". A second gate requires the whole
  stems' token sets to agree, so a marker the parse mistook for an
  author (a site-first `(z-library.sk)` group) cannot over-match two
  different works. The reported pair now surfaces as `batch_duplicates`
  both ways; a pair whose token sets disagree falls through to the raw
  stem comparison, unchanged, and records with real metadata never take
  the path. Verified end to end against the live ebook-meta fallback
  with the issue's exact filenames: 2 file(s) screened, 2 candidate
  pair(s), both directions.

### reconcile --apply: failures are listed, not implied (issue #6)

A 268-book apply pass ended `COMPLETED WITH ERRORS: some operations
failed (see above)` with nothing above. The failure lines ride stderr
inline as they happen, so a capture that lost stderr was left pointing
at an empty above, and the follow-up read-only verify (268/268 in sync)
could not say what had failed either. A routine close-out became a
re-investigation.

- **Every failed operation is collected.** `embed_calibredb` failure
  lines name the failed chunk's id span plus the stderr tail (`#1201-
  #1234`, up to 100 books per chunk); the exiftool, djvused, and
  dc:date normalization failures carry the book id and format (`#9
  [PDF] file.pdf: exiftool failed: ...`).
- **A FAILURES block prints on stdout before the summary**, and the
  summary carries the count: `COMPLETED WITH ERRORS: 2 failed
  operation(s) (listed above); 1 file(s) still drifted on read-back.`
  A residual-only failure (the #9177 class, every embed rc 0) no
  longer prints a dangling "(listed above)". The inline stderr lines
  stay for live progress; the block is the capture-proof record.

### fetch_library_codes: the misses worklist never lands in the library (issue #7)

The misses worklist defaulted to `fetch_library_codes_misses.txt` in
the current directory, and the documented invocation runs from the
library root, so the manual-research worklist landed INSIDE the
library (seen twice: the 2026-10-09 22-book wave and the 2026-10-11
268-book wave), where the tree audit flags it as a root stray.

- **The default is now beside the script** (`default_misses_file()`):
  the script directory, absolute, stable across runs, outside any
  library, and `*.txt` is gitignored in the checkout so the tree stays
  clean. `--misses-file PATH` overrides it (it already existed) and
  the help text states the new default.

# 3.61.0 (2026-10-09)

### The EPUB3 dc:date round-trip fix (issue #4)

reconcile and `run flush` now embed the canonical dc:date as a full ISO
instant, the database pubdate's date at UTC midnight
(`2020-10-01T00:00:00Z`), replacing 3.56.0's date-only canonical form.
The date-only form never round-tripped calibre's EPUB3 reader: that
reader nudges a date-only value off month boundaries (fix_only_date in
calibre's utils/date: day 1 becomes day 2, a month's last day is pulled
back one), so every day-1 pubdate read back one day off through
ebook-meta and the read-back re-diff reported permanent pubdate
residuals no --apply pass could close. Issue #4's five-book live case:
Cognitive Behavior Therapy (2020-10-01, reading back
2020-10-02T00:00:00+00:00), the Byzantium trilogy (1988/1991/1995-01-01),
and Merkel's Freedom (2024-01-01); all five are day-1 books, while the
same batch's 11 mid-month EPUB3s reconciled clean. The EPUB2 reader
uses calibre's general date parser, which never nudges, which is why
the 3.56.0 EPUB2 multi-date class (#9177/#9635) converged while these
five stayed permanent. The diff (`diff_fields`) was never at fault: it
compares date-only on both sides, exactly as the issue's repro guessed
it should; the defect was the shape the normalizer wrote, which a
midnight-UTC DB edit (the #9740 experiment) could not reach.

- **`canonical_date_target()` joins `src/cquarry_cli/epubdates.py`**
  (`norm_date` + `T00:00:00Z`; the sentinel stays '' -> zero dates) and
  both embed paths take the target from it: the reconcile apply pass
  and `run flush`. The 3.56.0 surgery (`canonical_dc_dates`) is
  unchanged and generic. A full ISO instant round-trips exactly under
  both readers, and it is the shape calibre's own EPUB3 writer emits
  (opf3.py's `set_pubdate` writes `isoformat(val)`). Live-verified
  against calibre 9.15: #9740's EPUB, previously reading back
  2020-10-02T00:00:00+00:00 forever, reads back exactly
  2020-10-01T00:00:00+00:00 after one normalization with the new
  target.
- **Books already carrying the 3.56.0 date-only canonical** stay
  in-sync when their pubdate is mid-month (the nudge never fires) and
  keep reporting DRIFT when it is day-1 or a month's last day, until
  the next `--apply` or `flush` rewrites them with the full-ISO shape.
  Nothing forces a migration; convergent states remain convergent.
- **Tests** (the suite runs 935, was 931): `canonical_date_target`
  unit pins; the reconcile wiring pin and the flush target pin flip to
  the full-ISO form; the script re-export pin covers the new helper;
  and a live class (skipUnless ebook-meta) pins the day-1 round-trip
  end to end against the real binary, plus a second-pass
  byte-identity pin. CI (no calibre binaries) skips the live class as
  designed.

# 3.60.1 (2026-10-07)

### The 2026-09-20 test-gap list closes (tests only; no behavior changes)

The fleet-sweep audit of 2026-09-20 named eight CalibreQuarry test gaps;
this batch closes five of them with 49 new tests, consolidates the
fixture schema drift the audit had counted at 10 copies (it had grown to
19), and pins the guard-placement bug class behind the stranded
`unittest.main()` finding. Zero `src/` changes: every verb, exit code,
and report shape behaves exactly as 3.60.0. The suite runs 931 tests
(was 882); CI's pinned ruff check and format are clean.

- **The twelve destructive `--batch-*` mass verbs** (clear-identifier,
  clear-languages, clear-pubdate, clear-publisher, clear-series,
  remove-format, remove-tag, set-authors, set-identifier, set-languages,
  set-pubdate, set-publisher) had zero coverage while the gentler verbs
  were tested. Each now gets the full drill through `main()` on a
  2-book temp library: the dry run writes nothing, `--apply` changes
  both books AND queues both ids in `metadata_dirtied` (the OPF
  regeneration contract every row mutation carries), one failed row
  rolls the whole pass back with the queue empty, and an absent target
  is an honest already-so. Two library contracts surface in the
  assertions: new author rows store Calibre's legacy comma-as-pipe
  display form, and `--batch-clear-pubdate` stores the `0101` sentinel,
  not SQL NULL.
- **`run cover --remove-cover`**, the destructive half of the cover
  verb, was untested (the old test's name promised removal it never
  exercised). Covered: the dry-run plan, the apply that clears the
  flag and deletes both `cover.jpg` and `cover.png` from the book
  directory after the commit, the queue entry landing exactly when the
  flag changed (an uncovered book is an honest already-so with no queue
  entry), and the `--cover`/`--remove-cover` exclusivity refusal.
- **The run flags `--quarantine`, `--stamp`, and phase 3's
  `--answer-file`** were tested only by calling the phase functions
  directly; the argv-to-kwarg wiring through `main()` was invisible.
  The phase functions are stubbed and the dispatch contract is pinned,
  defaults included.
- **`--exportlt`'s happy path** had only its self-check-failure and
  output-guard refusals covered; the actual CSV rows were never
  asserted. They are now pinned cell-exact against LibraryThing's fixed
  eleven-column template: an ISBN-10 folds to 13, the sentinel pubdate
  yields an empty year, the stored rating halves to stars, date-read
  truncates to the date, junk page counts stay empty, translator
  credits split into one tag per name, and a Read book lands in its own
  file.
- **Six `scripts/validate_metadata.py` checks** (duplicate ISBN,
  identifier types, amazon-isbn10, pubdate parseable, pubdate sentinel,
  every-book language) get the same in-memory Reporter treatment as
  their three already-tested siblings, silence cases included.
- **One fixture schema replaces nineteen.** Every test file carried its
  own `_SCHEMA` DDL copy, drifted in both directions: the write-path
  shapes (the id + UNIQUE(book, type) identifiers table, the
  id-bearing comments table, the preferences UNIQUE(key) the 3.53
  fixture trap pins, the modern custom_columns registry) were missing
  from copies that later grew tests needing them, and one copy carried
  a custom-column value table shape real Calibre never had.
  `tests/_fixtures.py` is now the one canonical copy plus a
  `build_library()`/`seed_book()` builder; files append only their
  genuinely local extras (the FTS sidecar, conversion_options, the
  reading funnel's columns, run's #source/#audience enumerations), and
  the custom-column value tables stay per-fixture on purpose: their
  ids and labels are file-specific, and an unregistered value table is
  a state no real library is in.
- **The stranded `unittest.main()` classes were already repaired**
  (0051fb5, 2026-10-02); what ships now is the pin: `test_suite_hygiene.py`
  fails if any test file's guard ever again sits above a class, and the
  two files that carried no guard at all (`test_help.py`,
  `test_version.py`) get the standard one.

Audit items deliberately out of this batch's scope and still open: the
`--all-wings` dispatch/failure-exit path (CI-invisible by machine
binding), the release-bucketed test files' stranded coverage, and
`--version` output.

# 3.60.0 (2026-10-07)

### run news: the recipe-fetch verb (the last Phase 20 parity box)

Brandon green-lit the `run news` candidate on 2026-10-07, and the verb
shipped the same day: `cquarry run news` fetches news editions through
Calibre's builtin recipes (`ebook-convert "<Recipe Title>.recipe"
out.epub`, the seam upstream's own help documents), into
`./news/<date>/` by default, one `<title>.epub` per edition.

- **The default batch is a curated subset, not --all** (the recorded
  design call): DEFAULT_RECIPES is nine free, subscription-free,
  automation-tolerant sources (the wires, the public broadcasters, two
  tech outlets, NASA), because all 1,099 recipes would be hours of
  sequential fetches against sites that actively refuse automation.
  `--recipe TITLE` (exact, repeatable) overrides; `--all` floods
  deliberately; `--list` prints the enumeration one title per line
  (`--format json` wraps it). The anti-bot caveats are on the verb's
  help page, not a README secret: news sites treat scripted fetchers
  as bots, upstream's recipes fight that war (browser user-agents; the
  recipe source itself refreshes from calibre's server at fetch time),
  and some recipes will fail anyway: that is expected, reported, and
  retried on the next run.
- **Addressing is by exact recipe title, and the verb refuses the
  titles that cannot work.** Upstream's id-level addressing
  (`builtin:<slug>` via the CALIBRE_RECIPE_URN env var its GUI sets)
  has no public enumeration, so title is the only honest key, and
  calibre 9.15 ships thirteen colliding titles (Deutsche Welle x7, The
  Economist x2, The Wall Street Journal x2, ...), where title
  resolution would silently fetch the first match. An explicit
  `--recipe` naming one exits 2 naming the collision (the GUI
  scheduler or a custom .recipe file is the escape hatch); inside the
  curated default or an --all flood the same collision degrades to a
  skip warning, never a dead batch. A curated default that went stale
  across a calibre upgrade warns and skips the same way.
- **Failure isolation and resume are the batch's spine.** One dead
  recipe is one report row (`failed`/`timeout` with the stderr tail;
  its partial output is DELETED, so a resume cannot skip on a
  half-written file standing in for a real edition, which is the
  catalog sweeps' stale-file rule), the batch continues, and exit 1
  iff anything failed. An existing non-empty edition file means
  "already" unless `--force`; the default destination is date-scoped
  so yesterday's editions never shadow today's; an interrupt reports
  the partial batch and keeps what landed. Fetches run strictly
  sequentially: no hammering. `--timeout SECONDS` bounds each fetch
  (default 1200: the live drill fetched NASA at 430 MB and BBC News
  at 128 MB; editions are heavy).
- **No library, no database, no guard**: the verb routes headless like
  `run device` (it opens nothing), takes no backup, and the fetched
  EPUBs are NOT imported. Vet the directory with `run phase1` like any
  downloads dir. It is the third network verb (with backfill --apply
  and phase2's post-commit downloads); the dry run plans offline.
  `--format json` keeps both surfaces machine-clean (plan:
  `{plan: {dest, recipes, warnings}}`; apply:
  `{results, fetched, already, skipped, failed}`), and the per-recipe
  progress lines only print in text mode.

Live drill, calibre 9.15: three real editions through the verb (Ars
Technica 12 MB in 16s, NASA 430 MB in 120s, BBC News 123 MB in 24s),
the resume pass reporting both earlier editions "already", the
enumeration at 1,099 titles with the collision census confirmed, and
the help pages (text + json) checked around the new claims.

26 new pins (882 total).

# 3.59.2 (2026-10-06)

### The 12-agent docs audit: README/spec/CLAUDE truth + mode-table pins

Four lenses (a completeness census, a usability walk, a doc-drift
fact-check, and a human+AI dual read) audited the documentation set.
The deep behavioral claims held everywhere; the failures were
propagation and two false guarantees, all fixed here (help text and
docs only, no behavior changes):

- **--health's "always exit 0" (README and spec) was false** since
  --fail-on-findings shipped: both state the gate now, and the flag is
  documented in both files for the first time. --identifierless and
  the --trash read mode joined the README Features and spec Modes
  tables (both were absent from the "complete" tables);
  --set-pubdate/--clear-pubdate, --pace-granularity, and
  --show-author-details are documented now.
- **spec's "the one network-touching verb is run backfill"
  contradicted its own phase2 row** (phase2's post-commit download
  segment drives fetch-ebook-metadata too). CLAUDE.md's 3.39.0 note
  carries an in-place SUPERSEDED marker now.
- The README's embedded help block is regenerated from live output
  (drifted by exactly the 3.59.1 help fixes); the reconcile section
  states the verify-after-embed RESIDUAL contract and the dc:date
  normalization; the TUI paragraph no longer claims a menu entry that
  does not exist and names the pubdate edits; the fetch_library_codes
  section names --sru-fallback; the intro's "no calibredb dependency"
  is scoped to the read surface; the test count is current.
- docs/REPORT-12-Sept.md carries a SUPERSEDED banner (every gap it
  lists shipped in Phases 19-20).
- Structure: a Quick Start above the fold, spec.md handed off from the
  Contents, and two new pins (TestDocsPins): every parser mode flag
  must appear in both hand-written tables, so neither can silently
  drop a shipped mode again.

2 new pins (856 total).

# 3.59.1 (2026-10-06)

### The 12-agent help audit: the docs-truth wave

Three waves of four lenses (a completeness census, a usability walk, a
fact-check of every behavioral claim against code, and a human+AI
dual-lens read) audited this help surface. The generated layer
verified complete: zero missed flags, zero invented verbs, the JSON
dump exactly matching the parser. Every defect lived in the
hand-written layer, and this release fixes the text:

- **The examples page taught a broken acquisition walkthrough**:
  phase1 silently ignores --manifest (it auto-names the manifest under
  the library's .claude/manifests/ and prints the path), so the
  documented `run sign --manifest /tmp/batch.json` targeted a file
  phase1 never wrote. The claim map drops phase1's phantom --manifest,
  the phase1 page states where the manifest lands, and the examples
  show the real flow.
- **trash and export claimed --apply demands no closed Calibre**; the
  dispatch guard refuses both (exit 1). customize's "sandboxed config"
  was false (there is no sandbox: it modifies the real config), merge
  does NOT merge tags or identifiers (only missing formats move; the
  rest is discarded with the duplicate), backfill is not the only
  network verb (phase2's download segment is one too), and phase2's
  --audience default is stated plainly.
- **The write page now says what every neighboring tier inverts**:
  these verbs commit immediately (no dry run, no --apply, no backup;
  only --remove-book gates behind --confirm-remove), the empty-value
  refusal is scoped to the set and schema doors, and --remove-book's
  non-combination is named.
- Shared run-flag help no longer bleeds across verb pages (--backup-dir
  is verb-neutral, --target names both verbs' rules), and the smaller
  truths landed: --outdir's real consumers and defaults, --db accepting
  the library directory, --book's --format json dossier, --untagged as
  a standalone mode, the TUI on-ramp and -h in the overview, the
  epilog's json topic, --restrict's --trash exception and bare
  --untagged refusal, phase3's unattended guidance and mechanical-pass
  caveat, the run overview's exit-code line, phase1's dir marked
  required, the schema verbs' dry-run clauses, the pathway footer's
  "ignores --apply", and the 28-char column collision.

No behavior changes: this release is help text and the claim map only.

# 3.59.0 (2026-10-06)

### --help json, and verb pages that tell the apply/backup truth

- An AI-grokability probe (a fresh agent learning the CLI from the help
  surface alone, source and docs forbidden) confirmed the two-level
  help works for agent operators end to end, and found real gaps. This
  release fixes the ones that were our text's fault and adds the
  machine surface.
- **The per-verb shared footer no longer lies about --apply**: the
  acquisition-pathway verbs (phase1, sign, approve, phase2, phase3)
  have no --apply (phase1's file-side writes are the separate
  --stamp/--apply-lossy/--quarantine opt-ins; sign/approve/phase2/
  phase3 execute the manifest as their pages document), and their pages
  stop advertising it. The footer is verb-aware via an APPLY_VERBS
  table; an agent could previously not tell whether the documented
  pathway examples executed or dry-ran.
- **--backup-dir appears in the flags blocks of every verb whose
  --apply demands it** (convert, polish, cover, merge, flush, backfill,
  backup-metadata; phase2 already listed it). It was prose-only before,
  so scripting from the flags list alone missed a required flag.
- **--help json**: the complete parser surface as deterministic,
  machine-readable JSON -- every top-level group and flag, every run
  verb with stage, summary, prose, claimed flags, shared flags, and
  takes_apply -- generated from the live parser, so a new flag lands in
  it by construction. Valid JSON under any environment: the json topic
  is exempt from the ANSI painter even under FORCE_COLOR. One artifact
  replaces 23 help calls for an agent (or human) wanting the whole
  CLI.
- Smaller composition truths: the read topic names the two-modes
  outcome (a usage error, exit 2, the error naming the flags), and
  flush's page states its default target (the whole OPF-dirty queue;
  --search/--ids are optional filters on it).
- 7 new tests (854 total): the apply/backup truth per page, the
  two-mode note, and the json surface (valid, deterministic,
  versioned, complete over every top-level flag, apply-table
  consistent, never colored).

# 3.58.0 (2026-10-06)

### The help surface, in color: the CPython argparse theme

- **The help is ANSI-colored on terminals now**, painted with the exact
  CPython 3.14 default theme (bold blue headings and usage, bold magenta
  prog, bold cyan long options, bold green short options, bold yellow
  metavars/labels), so cquarry's help reads like `python --help` in the
  same terminal. This is the same fix lattice-music shipped for its own
  help surface (6b88a52): staying on argparse kept the grammar but the
  custom renderer printed plain text, losing the colorization Python
  3.14's argparse paints on its own help.
- Auto-detected with lattice's shipped contract: `FORCE_COLOR` forces,
  `NO_COLOR` and `PYTHON_COLORS=0` suppress, and piped output stays
  plain so README embedding and tests are stable. Layout runs on plain
  text and painting happens on the finished lines, so column math never
  sees the (zero-width) codes; stripped of codes the painted page is
  byte-identical to the plain one, pinned across every topic page.
- One rendering fix that fell out: a flag token longer than the help
  column no longer jams against its help text (it wraps underneath,
  like every other long row).
- 7 new tests (847 total): the env contract, pipe safety, the strip
  invariant across every page, the theme codes, and both main() print
  paths (forced and plain).

# 3.57.1 (2026-10-06)

### Erratum: the 3.57.0 publish short-circuited on a format regression

- v3.57.0's CI and PyPI publish both failed at the pinned
  `ruff format --check` gate before a single test ran: the
  two-level-help commit left one three-line `next(...)` call in cli.py
  that ruff collapses to one line (the edit rode in after the last
  format check, exactly the stale-anchor trap the lane notes warn
  about). 3.57.0 never reached PyPI and its GitHub Release was never
  minted; this is the same release with the line collapsed, retagged
  v3.57.1. No code change beyond that one line's formatting; the
  v3.57.0 tag stays where it is (release tags are never rewritten) and
  carries the full 3.57.0 entry.

# 3.57.0 (2026-10-06)

### The two-level help: a compact overview, deep-dive topics, per-verb run pages

- **Bare `--help` is now a compact overview** instead of the old wall:
  the hand-written one-line usage replaces the 20-line auto-generated
  blob, the mode table (one line per mode, pick-one stated in the
  section title) leads, scoping follows, and the write/set/run surfaces
  get one pointer line each. Flag tables are GENERATED from the live
  parser's argument groups, so a flag added to a group shows up in its
  topic by construction; the README's "Full help output" section now
  embeds the overview instead of the old blob.
- **`--help read|write|set|run|examples|all` prints the focused deep
  dives** (pre-parse intercept in main(); an unknown topic exits 2
  naming the valid ones). `read` carries every mode plus its modifiers
  and the composition notes (`--book --untagged`, `--health
  --fail-on-findings`, the `--restrict` refusal set); `write` and `set`
  carry their flag groups with the transaction/backup contracts in
  prose; `run` stages the 22 verbs the way the acquisition pathway
  thinks about them.
- **`run --help VERB` (and `run VERB --help`) prints a per-verb page**
  for each of the 22 run verbs: what the verb does, its guard contract
  (dry-run by default, --apply, closed-Calibre, --backup-dir or the
  recorded no-backup exceptions), and the flags it consumes. The
  verb-to-flags claim map is the curated layer, pinned by tests against
  build_parser(): every run flag must be claimed by some verb or shared
  explicitly, so an undocumented flag cannot land quietly.
- **No grammar change**: every flag, verb, and invocation keeps
  working; tests parse the same shapes. One visible behavior detail:
  the modes are a titled section now, and argparse gives
  mutually-exclusive groups no title, so the pick-one refusal moved
  into an explicit post-parse check (same refusal, same exit 2, the
  error names the flags involved).
- **`run flush` now runs the EPUB dc:date normalization** (the
  3.56.0-pass follow-up that was raised, not built, last release): the
  surgery moved to the shared `src/cquarry_cli/epubdates.py` module,
  and after a green embed pass every flushed book's EPUB is normalized
  to one canonical dc:date exactly as reconcile does. A normalization
  failure fails the verb; the report carries the count (text line;
  `epub_dates_normalized` in JSON); the script imports the module (a
  checkout shim inserts the repo's src/), and a test pins the
  re-exports as the module objects so a fork cannot rot flush.
  Live-drilled end to end on calibre 9.15: a flush of the dirty
  #9635 shape comes back with exactly one canonical dc:date.
- 17 new tests (840 total; 13 help + 4 flush): the intercept (topics,
  unknown topics, both verb-page forms, fall-through), the anti-rot
  pins (every mode in the overview, every top-level flag in --help
  all, every run flag claimed, every run choice has a page and
  prose), and the flush normalization seam tests.

# 3.56.0 (2026-10-06)

### The dc:date convergence fix: reconcile's EPUB embed normalizes the OPF (issue #3)

- **reconcile_file_metadata.py's --apply now forces every embedded EPUB's
  OPF to exactly one canonical dc:date**: the database pubdate in
  date-only form, or zero dates for the unset/sentinel case (matching
  how the diff compares). The live class (#9177 2026-09-16, #9635
  2026-10-05): both files are EPUB2 packages carrying three dc:date
  elements (a fetch-era run-clock value, a previous embed's output, the
  publisher original), and the pubdate residual never converged because
  calibredb's EPUB2 writer rewrites only the EARLIEST dc:date in place
  while calibre's EPUB2 reader reports the MINIMUM of the dates it
  finds. Any leftover date older than the database value read back as
  permanent drift, and even a converged file kept the junk dates
  forever, silently flattening the publisher's opf:event="modification"
  stamp into a bare duplicate. The normalization deduplicates to the
  single value; dcterms:modified and everything else in the package are
  untouched; the zip is rewritten whole (entry order and per-entry
  metadata preserved) through a temp file + os.replace, and an
  already-canonical file is not rewritten at all. A file the pass cannot
  safely rewrite (no metadata block, no dc prefix binding, unreadable
  zip) is a named failure that fails the run; the read-back re-diff
  remains the arbiter either way.
- Live-drilled on calibre 9.15 before the fix: the EPUB3 embed path
  (opf3.set_pubdate) removes all dc:date and appends one, and a
  single-date EPUB2 converges on the first pass; the residual shape is
  specifically the multi-date EPUB2 package. After the fix, both live
  shapes converge end to end in scratch libraries: three dates in, one
  canonical date out, verified by read-back, second dry run in sync.
  Both live library files still carry the junk (the dry run flags
  pubdate on #9177 and #9635); one scoped
  `--apply --id 9635,9177 --format epub` closes them.
- 15 new tests (47 in the reconcile suite, 823 total): pure surgery on
  the exact live shapes (collapse, dedupe, insertion point, refusal
  cases, idempotence, EPUB3 dcterms:modified survival), zip-level
  rewrite checks, and main() wiring (the date-only target, a failed
  normalization fails the run).
- The phase-3-import skill's residual list no longer records the class
  as a format limitation; it names the fix and the convergence command.

# 3.55.2 (2026-10-02)

### The live-seam drill: catalog's real argv contract, and device's hidden answer

- **run catalog-epub and run catalog-bibtex could not work at all**: the
  unit mocks proved our logic, but the live drill (real calibre 9.15
  binaries, scratch libraries) showed calibredb catalog's hand-written
  parser requires the output filename as the FIRST token after the
  subcommand with every option after it, the library via --library-path.
  Any option before the filename, including the --library placement every
  other calibredb command accepts, dies with "Must specify the catalog
  output filename before any options". Both verbs were verified end to end
  against real libraries after the fix: a 21-entry EPUB catalog and a .bib
  with the drill library's books. The unit pin now asserts the full
  command shape. The drill also surfaced the BIBTEX plugin's own filter
  (books missing title, authors, publisher, or pubdate are silently
  absent from the .bib); that is upstream behavior, now a README caveat.
- **run device no longer papers over upstream's answer**: ebook-device
  exits 0 with "Unable to find a connected ebook reader." on stderr, and
  the verb's empty-stdout fallback line was printing over it. The message
  surfaces now. (A connected device remains the one seam the drill cannot
  cover; no hardware was attached.)
- Recorded, not fixed: fts-index reindex queues Calibre's extractor, and
  headless extraction completes only via upstream's --wait-for-completion
  or Calibre's next start (a --wait passthrough is the recorded
  improvement candidate). The drill otherwise passed against real
  binaries: clone (schema-only clone, non-empty refusal), backup-metadata
  (the sidecar regenerated with the renamed title), restore-database (a
  real rebuild that recreated the custom column and honored the sidecars
  the backup-metadata run had just refreshed), fts-index enable/status/
  queue, customize install/list/remove in a sandboxed config, and
  debug-tools' kepubify/explode/implode round-trip.


# 3.55.1 (2026-10-02)

### The seven-agent audit batch: verified bug fixes, doc truth, and 33 gap tests

- **run debug-tools no longer refuses its own documented first run**: the
  plan-door existence loop checked every path, including --explode's OUTPUT
  directory and --implode's output FILE, which upstream creates on demand
  (calibre's tweak.explode runs os.makedirs). Only the input side of each is
  checked now; diff/kepubify/un-kepubify/inspect-mobi keep the full check.
- **The schema-write company guard sees the batch verbs**: --saved-search-*
  beside a --batch-* flag used to run the schema write, exit 0, and silently
  drop the batch verb (the user believes the tag landed). The refusal now
  consults all five dest lists; SCHEMA_WRITE_DESTS joins the parser-membership
  pin in test_dests.py.
- **plan_clone refuses a file --target cleanly** (the old check iterated it
  and died on NotADirectoryError, a raw traceback past every handler), and
  **run restore-database catches its own timeout** (a whole-library rebuild
  is the likeliest hour-plus calibredb call; a hung one is exit 1, not a
  traceback).
- **run flush and run export moved their missing-binary refusals to the
  spawn points**, honoring the rule 3.55.0's own CLAUDE.md section recorded
  (both still checked ahead of their dry runs; CI's calibredb-less runner
  would have refused the plans).
- **The SRU work-level fallback fires for cached-out misses too** (found by
  the new flow tests, not by review): the fallback block sat inside the
  network branch, so a resume re-run whose ISBN miss was already cached
  never got the title/author retry. work_query also strips double quotes
  instead of emitting malformed CQL that burned three retries per lookup,
  and the customize success fallback no longer prints "Installd".
- **Docs truth**: the phantom --status flag on run fts-index is renamed to
  the real --fts-status across the parser help, the verb's error message,
  README, and a test docstring (argparse has no prefix match, so every
  documented --status was an unrecognized-argument error); README's
  "filename-derived stamps" claims corrected to the 3.49 embedded-metadata
  reality; dests.py's partition docstring counts five lists; the roadmap's
  dead modes/fts.py line pointer recast; spec's --format choices lose the
  nonexistent "text"; the audit_isbns count drift, a spec comma splice, the
  nominalized 2.1 opener, and a duplicated sentence fixed; CLAUDE.md gains
  the superseding note for the two stale raw-SQL contract notes.
- **33 new tests** close the gap-analysis top five: the subprocess failure
  arms of every calibredb-driving verb, fts-index's enable apply path and
  unpinned spawn refusals, customize's remove/enable/disable argv mapping,
  debug-tools' explode/implode shapes and missing-binary refusal, the
  schemawrite empty-string/lock arms, the SRU fallback flow, reconcile's
  RESIDUAL wiring through main(), and the appended-classes guard repair in
  test_modes.py and test_tui_degrades.py. 809 green.


# 3.55.0 (2026-10-02)

### The Phase 20 parity lane: every unwired headless Calibre verb, plus the record-integrity batch

- **Eight new `run` verbs wire the headless upstream surface** (the Phase 20
  program's committed boxes): `run backup-metadata` (calibredb
  backup_metadata over the dirtied queue, `--all` for the deliberate
  whole-library flood, flush's rails), `run restore-database` (the
  rebuild-from-stored-OPFs door behind a required `--target`, an existing
  metadata.db replaced only under `--force`, an OPF-less target refused, and
  the rebuild's losses named in the dry run), `run clone` (the schema-fresh
  half of a library copy; the dry run says NO BOOKS copy, loudly; the target
  must not exist or must be empty and never collides with the source), `run
  fts-index` (calibredb fts_index over the dirtied queue read through
  cquarry's `get_dirtied_formats()`; `--fts-status` reads upstream's disabled
  answer as a report; `--enable` writes the fts_enabled preference and
  carries its own backup rule), `run catalog-epub` / `run catalog-bibtex`
  (calibredb catalog through the EPUB_MOBI and BIBTEX plugins; the output
  extension is ENFORCED because calibredb silently falls back to EPUB on an
  unrecognized one), `run customize` (calibre-customize install/enable/
  disable/list; the Bindery Repair plugin zip's headless front door), `run
  debug-tools` (the curated calibre-debug subset: explode/implode/diff/
  kepubify/un-kepubify/inspect-mobi; `-e`/`--exec-file` is not a verb and the
  parser never offers it), and `run device` (the ebook-device USBMS subset;
  MTP and wireless stay excluded). customize, debug-tools, and device need no
  library and are routed before any database resolution; the file mutators
  are dry-run by default with `--apply` behind the closed-Calibre guard, and
  the missing-binary refusals sit at the spawn points, never ahead of a dry
  run (CI's calibredb-less runner caught the first cut refusing plans).
- **The library-schema writes land as a class**: `--saved-search-add NAME
  EXPR` / `--saved-search-delete NAME` / `--saved-search-rename OLD NEW`
  (cquarry 1.24's typed preference writer; the rename refuses to overwrite
  an existing name where upstream silently does) and
  `--add-custom-column LABEL NAME DATATYPE` (+`--column-is-multiple`) /
  `--remove-custom-column LABEL` (cquarry's column DDL; creation names the
  update_all_last_mod_dates_on_start side effect, deletion names the
  mark_for_delete purge semantics, and the NON-NEGOTIABLES labels are
  refused at both doors). The new `schemawrite` dispatcher owns the class:
  library-wide state, not books, so the verbs refuse the company of any
  book verb or set source, run one write per invocation, and hold the full
  rails (dry-run default, `--apply` with the closed-Calibre guard and an
  out-of-tree timestamped backup, exit 0/1/2).
- **`run approve` is the sanctioned verdict-flip propagation, and sign
  refuses divergence** (the 2026-09-19 Moral Letters / Arcana hole): a
  reviewer verdict flip used to require editing `verdict` AND rebuilding
  `approved_for_import` by hand, with the under-listed direction invisible
  to every gate (phase 2 silently imported less than the verdicts approved).
  `cquarry run approve --manifest FILE` re-derives the list from the
  per-file verdicts (REPLACE, so a flip back to a refusal also propagates)
  and reports the adds/removals; sign refuses the derived-vs-listed
  divergence in BOTH directions and names approve as the fix. The manifest
  validator's approved-pairing cross-check gains an opt-out flag because the
  repair door must be able to load the broken pairing it exists to fix;
  phase 2/3 loads keep the full check.
- **reconcile_file_metadata.py verifies after it embeds** (the #9177
  lesson): every file a writer claimed is read back and re-diffed after the
  apply pass, still-drifted files are reported as RESIDUAL rows and fail the
  run, so `calibredb embed_metadata`'s success-with-no-write class (the EPUB
  that keeps its own dc:date) is a finding instead of a silence. `run flush`
  names its two empty states apart ("The OPF queue is empty" versus "No
  targeted book is in the OPF queue") and reports the queue it leaves behind
  after `--apply` (`queue_remaining` in the JSON form).
- **fetch_library_codes.py gains `--sru-fallback`**: after a clean ISBN
  miss, one paced title/author SRU query (the 2026-09 hand pass recovered 15
  of 17 misses this way); work-level hits are tagged in the hit lines and
  the report because the classification belongs to the matched work, not
  necessarily this edition, and work lookups cache under a key that cannot
  collide with an ISBN entry.
- **The raw-SQL tier is clean again**: `modes/fts.py`'s dirtied-formats
  sidecar read (the frontend's one recorded raw-SQL exception since 3.37)
  is retired for cquarry 1.24's `get_dirtied_formats()`, and the cquarry
  floor moves to **1.24.0** in both carriers.
- **Docs and CI truth**: the per-mode `--format` corners box and the L4
  ranked-candidates line are resolved in the roadmap (every candidate
  shipped, was superseded by Phase 20, or died by its recorded decision);
  spec section 4's "Not a converter" claim now names the orchestration
  posture (the package's native surface stays metadata-only; the conversion
  surface is Calibre's own tools plus the out-of-contract scripts); the
  example taxonomy documents the validator-v2 `rule_options.<RULE>.allowed_ids`
  allowlist (the EVERY_BOOK_COVER suppression path; the live case resolved
  itself, zero has_cover = 0 books); and ci.yml's actions are SHA-pinned to
  the same commits publish.yml uses, with a concurrency block and a job
  timeout (the merged dependabot PRs had moved the tags without pinning).


# 3.54.0 (2026-09-26)

### The multi-author seed fix and the stamp_pdf parse-crash recovery

- **`_stamps_from_embedded` cuts the author line at the ` [` bracket BEFORE splitting on " & "** (the 2026-09-26 HFT 2nd-ed EPUB): calibre renders N authors as `A & B & C & D [SortA & SortB & SortC & SortD]`, the bracket wrapping the WHOLE list, and the seeder split the display line before cutting it, so a correct 4-author stamp seeded 7 authors: the four display names plus sort-form fragments riding along as phantom authors in the manifest seeds. The OPF and the stamp_epub verifier were both correct in the live case, and the hand-corrected signed manifest stands. The fix is the display-segment shape stamp_epub's `_display_author` already compares for single authors: the single-author `Name [Sort, Form]` form seeds exactly 1, and the Unknown-placeholder drop still works in both its bare and bracketed forms.
- **stamp_pdf recovers the exiftool parse-crash class mechanically, exactly once** (the 2026-09-26 C++23 STL Cookbook PDF): when the exiftool write exits nonzero WITH a Perl-space parse error in its output (today's shape: `Can't find Root object` off a malformed catalog Names array, on a file `qpdf --check` passes), the script attempts one `qpdf --replace-input` rebuild whose page count must be preserved (qpdf missing, an unreadable side, or a changed count restores the backup copy already made and no retry runs), then retries the stamp ONCE, re-reading the raw calibre author_sort property after any rebuild because the rebuild rewrote the XMP packet. A retry that still fails lands in the existing STAMP_FAILED path, and the stubborn-XMP class (write reports success, read-back disagrees) is untouched and keeps failing immediately. The live file was rebuilt by hand first, 496 pages preserved, the retry verified.
- **Docs and tests**: both roadmap boxes are ticked with the fix notes; CLAUDE.md gains the 3.54.0 contract-notes section; the phase-1 library skill names the one-recovery exception in its stamp_pdf prose. New tests (9): the seeder's 4-author bracket cut, single-author suffix cut, and Unknown drop; and the parse-crash battery (rebuild verified and retried once, retry-still-failing STAMP_FAILED with no second rebuild, a page-count change restoring the backup byte-for-byte and failing without retry, missing qpdf and non-Perl failures never recovering, and the `_is_parse_crash` shape table). 681 tests, one skip on ebook-meta-less environments.

# 3.53.0 (2026-09-22)

### stamp_epub: the pre-stamp ritual gets its EPUB tool (mandatory for ALL filetypes)

- **`scripts/stamp_epub.py` ships the EPUB sibling of stamp_pdf.py** (the open roadmap box; the 2026-09-22 fiction wave ran the EPUB half on a one-off batch driver, 46 EPUBs stamped and three verifier iterations to learn the identifier spellings): one `ebook-meta` invocation writes the fixed field set (`--title`/`--authors`/`--publisher`/`--isbn`); Calibre's own writer rewrites the OPF in place and REPLACES any existing isbn identifier, which IS the correction mechanism for wrong embedded ISBNs, so dc: metadata is never hand-edited. Dry-run by default; `--apply` requires a `--backup-dir` refused when it resolves inside any target file's directory; repeated `--author` flags join with " & " (ebook-meta's own separator; `cquarry --set-authors` splits on `;` instead, a CLI-layer difference only). The tool-boundary checksum gate rides stamp_pdf 3.52.0's shape: an `--isbn` failing cquarry's `isbn_check_digit_is_valid` is refused (exit 2) in dry-run and apply alike, before anything writes.
- **The verify contract is the EPUB-specific one the live exercise cost three iterations to learn.** Title/authors/publisher verify from the `ebook-meta` read-back, the author compared as the display segment before the ` [` bracket (live files render `Name [Sort, Form]`). ebook-meta's read-back never displays ISBN, so the ISBN verifies by reading the OPF directly (zipfile -> the container's rootfile entry -> `dc:identifier` elements) under VALUE EQUALITY: each identifier's value AND id attribute is normalized by dropping an optional leading urn:/isbn: prefix and then every non-alphanumeric character, and the stamp verifies when any candidate equals it. Bare `isbn:978...` values, `opf:scheme="ISBN"`, namespaced `ns2:scheme="ISBN"`, dashed values, and the ISBN carried in the element id all verify; a file that ALREADY carried the right ISBN makes `--isbn` an honest no-op (the writer never destroys a matching identifier, it may add its own canonical one alongside) and verifies, never fails; when no `--isbn` was requested the ISBN check is skipped entirely.
- **A failed stamp STOPS the list** (STAMP_FAILED, exit 1, never re-fought): the per-file report names the mismatched fields, every not-yet-stamped remainder is named, and the `--json FILE` machine report records every target exactly once (`dry_run` / `stamped_verified` / `stamp_failed` / `left_unstamped`), the bijection record the batch driver used to assert by hand. A target named twice is refused at the boundary (exit 2): one file, one stamp.
- **Docs and tests**: the roadmap box is ticked with the live notes; spec § 5 gains the stamp_epub row and the write-capable closing list names it; CLAUDE.md gains the 3.53.0 contract-notes section. New tests (29): the verify contract (bracket display segment, value equality over every live shape, wrong-ISBN failure, no-ISBN skip), the normalizer table, the OPF reader (value + id attribute as candidates, the container rootfile honored over the entry name), the guard set (checksum refusals dry and apply, backup-dir refusals, dry-run invokes nothing, missing/non-EPUB/duplicate targets), the stop-and-report flow, and a real-ebook-meta seam class (skips on ebook-meta-less machines) pinning the wrong-ISBN replace, the four already-right no-op shapes, and the clean-file gain (672 tests, one skip). The phase-1 library skill's EPUB half now drives this tool instead of raw `ebook-meta`; the skill update ships in the same release. Erratum on the 3.52.0 entry below: its closing NOTE said the phase-1 skill's duplicate-screen prose was left for Brandon; it was in fact rewritten by ZCode that same evening, so nothing is owed there.

# 3.52.0 (2026-09-21)

### The duplicate-screen semantics fix: the 2026-09-21 waves' false refusals and the silent masked duplicate, plus the ISBN and pubdate guards

- **screen_duplicate classifies title pairs instead of only comparing scrubbed equality** (roadmap 2026-09-16 and 2026-09-19 boxes, driven by the 2026-09-21 mixed wave): `classify_titles` returns a verdict per pair, and the four failing shapes now each get the right one. Differing REAL subtitles over one shared base are `distinct` ("Introduction to Computer Organization: ARM" vs "An Under-the-Hood Look at Hardware and x86-64 Assembly", two books the scrub collapsed onto each other and refused twice in one day). Differing DECLARED volume annotations (a token word plus an arabic or valid roman numeral on both sides) are `volume_sibling`: the Moral Letters vols, the roman "Vol I" vs "Vol II" pair that was a false duplicate until now, and "Monster Vault" vs "Monster Vault 2" (separated by a trailing-ordinal check over the post-colon subtitle). Containment at a colon boundary (one full title equal to the other's pre-colon base or post-colon subtitle) is `related`: the Arcana base-vs-companion shape within the batch, and the masked DUPLICATE the old equality silently passed against the library ("Mothership: Wages of Sin" vs the bare "Wages of Sin" download, caught on 09-21 only by a manual collision sweep). Related candidates surface in the report (`batch_related`, `related_hits`), count toward exit 1, and are recorded in the phase-1 manifest under `checks.related_works`; volume sets land as `batch_volumes` / `checks.volume_siblings`, informational only. Neither class ever sets a verdict: the screen advises, the reviewer judges. The regression floor is untouched: `normalize_title` keeps the Capital scrub exactly, the roman-only annotation still matches the full-subtitle edition, and the 3.25.0 arabic-signature gate stays byte-for-byte (a "Book 8" next to the bare series title remains a silent gap-fill, so the 19-candidate Wandering Inn flood stays impossible).
- **stamp_pdf refuses an `--isbn` failing its check digit at the tool boundary** (roadmap 2026-09-19 box): `_check_isbn` runs cquarry's `isbn_check_digit_is_valid` (10- or 13-form, separators tolerated) and exits 2 before anything stamps, in dry-run and apply alike, so the guard lives where the write happens instead of in every caller's batch script. Correction found while pinning the test: the Hewitt "valid form" 1-59863-503-5 named in the roadmap box ALSO fails its checksum and is refused like every other bad number; that ISBN needs re-sourcing, not re-typing.
- **The phase-2 metadata download writes pubdate at date-only precision** (roadmap 2026-09-16 box, recurred 2026-09-21): `_apply_opf` truncates every OPF date to `YYYY-MM-DD` before `set_pubdate`, because downloaded metadata carries no trustworthy time-of-day and the downloader was landing `2010-05-25 01:49:00.233821+00:00`-shaped values (42 of 47 books in one batch shared the same minute-band, all normalized by hand in phase 3). Bare years and exotic forms ride through unchanged, failing `set_pubdate` exactly as before; reconcile is untouched.
- **Docs and tests**: the four roadmap boxes are ticked with fix notes; spec § 5's screen_duplicate and stamp_pdf rows name the new behavior; CLAUDE.md gains the 3.52.0 contract-notes section. New tests: the classifier case table (all three 2026-09-21 cases plus the Moral Letters, Arcana, and roman-volume shapes), the masked-duplicate and Monster Vault library fixtures, within-batch cross-reference classes, the seam's advisory notes, phase-1's advisory recording without refusal, the ISBN guard's refusals and passes, and the pubdate truncation end to end through `_apply_opf` (643 tests, one skip on ebook-meta-less machines). NOTE FOR THE LIBRARY SKILLS: the phase-1 skill's duplicate-screen prose describes the old normalizer behavior and needs one line updated (related candidates and volume sets now surface in the report and manifest instead of nothing); left for Brandon, outside this repo.

> Erratum (2026-11-24, the docs audit): this release shipped without its
> tag; no v3.52.0 exists locally or on the remote (the lone untagged release
> since 3.26.0). The entry is history-only. No retro-tag was cut (a late tag
> push would fire publish.yml at a months-old commit); the gap is recorded
> here instead.
>
> Resolution (2026-12-01, the issue sweep, Brandon's call): the catch-up
> tag v3.52.0 is now cut at c3d51bf (message = this entry verbatim) and
> the GitHub Release minted from the same file. The era publish workflow
> failed exactly as the erratum predicted (the 2026-09-21 tree's suite
> against cquarry @main fails on the post-3.52.0 author-sort flip), so
> 3.52.0 stays absent from PyPI as it always was; the tag and the release
> page are the deliverables.

# 3.51.0 (2026-09-21)

### The bindery structured-fix records adoption: lossy consent reads data, with a version gate on the PATH binary

- **`_mirror_lossy` classes repairs from bindery's structured fix records, not summary substrings** (the 2026-09-18 box on bindery-cli's roadmap, fulfilled by its v0.45.0): every per-book record in bindery's phase-1 report now carries the `fixes` dict plus `ncx_uid_synced`/`watermark_refusals` as data, so the lossy/structural split is judged by `fixes.get(marker)` over the same five keys bindery's own gate treats as lossy strips. The rendered summary stays in the sealed record as the display line the `lossy_consent` detail quotes. The practical gain: the class no longer depends on bindery's summary vocabulary staying stable; a summary that names no marker string still classes correctly from its data.
- **A PATH bindery below 0.45.0 is a hard error, never a silent downgrade**: `_bindery_phase1` probes `bindery --version` and refuses below `_BINDERY_MIN_VERSION` (0.45.0) with the upgrade command named, because the data-driven classing against an older report would class every strip as structural (the vacuous-consent hole again). The probe result is also why this is a minor release: the consent gate's contract now includes a versioned report shape.
- **Landed from the preservation branch**: the work was written in a working tree a parallel release lane had to sweep aside mid-run on 2026-09-21; it survived on `bindery-version-gate-wip` (snapshot 9135493) and was cherry-picked onto main after 3.50.0 shipped. That branch's WIP message warned `test_dry_phase1_emits_lossy_consent_decisions` was broken; the warning was stale (the pre-fix state from the collision window), the snapshot carries all five migrated fixtures, and the full suite runs 622 green against the branch tree, verified in an isolated checkout before landing. The branch is deleted; the content lives on main.

# 3.50.0 (2026-09-21)

### The calibre-touched PDF fix: stamp_pdf erases the stale author_sort that failed verify and would have poisoned imports

- **stamp_pdf clears a pre-existing XMP `calibre:author_sort`** (roadmap 2026-09-21, found by the Effective C wave): any PDF Calibre has ever produced or touched carries that extension, ebook-meta renders the author as `Display [Sort]` from it, and the read-back disagreed on author even when every written field took (De Anima, How Software Works in that batch). The failure was never merely cosmetic: calibre's `create_book_entry` honors an embedded `mi.author_sort` verbatim instead of recomputing from the stamped authors, so the stale sort would have landed in the library on import; the verify-side tolerance idea was discarded for exactly that reason. exiftool cannot write the calibre namespace (not in its tables, and a user-defined `-config` table never associates with the packet parse), so the erase rides calibre's own writer: when the stamp sets authors and `exiftool -s3 -Author_sort` shows the property, a follow-up value-preserving `ebook-meta` pass with `--author-sort ""` (empty is null, so calibre writes no sort of its own) regenerates the XMP packet without ANY calibre-namespaced element, stale sorts, timestamps, and ratings included; the docinfo Keywords that carry the ISBN survive the rewrite, verified end to end on a calibre-touched repro (red before the fix, green after, clean XMP read). The erase re-carries exactly the stamped values, runs after the exiftool write so a failed write still leaves the file untouched, and its own failure is a STAMP_FAILED, not a blind continue. `_verify` stays strict: the file is made clean, the comparison is not loosened.
- **Docs and tests**: tests pin the erase argv (stamped values re-carried, the null sort, the file path last), the skip when no sort is present, and the erase-failure path; the two exiftool call-count assertions now filter for the write invocation since detection shells out too (619 tests). README gains a "How this compares" section, and the mixed-wave roadmap findings were recorded without code changes (screen_duplicate title-prefix containment, the stamp_pdf ISBN checksum idea, reviewer verdict-flip propagation, an EVERY_BOOK_COVER allowlist) and stay open. A stopped agent's bindery version-gate work was preserved unreleased on the `bindery-version-gate-wip` branch.

# 3.49.0 (2026-09-18)

### The roadmap findings batch: honest DJVU coverage, embedded-metadata stamp seeds, an in-batch cc6 check, and a lossy consent that only gates real strips

- **audit_drm's N/A verdicts reach the runner** (the DJVU box, observed 2026-09-17): the directory- and library-scan loops `continue`d past N/A verdicts (DJVU has no DRM scheme in practice) BEFORE the CSV append, so the manifest recorded `checks.drm = "unscanned"` for a format that was judged. N/A rows now land in the CSV (still out of the counters and the summary), the manifest says `N/A`, and N/A remains no quarantine reason. The instrument test is re-pinned from the old "unscanned" contract to the N/A one, and the phase-1 skill's coverage note matches the tool again.
- **Phase-1 stamps seed from the file's embedded metadata** (the seeding box): `_stamps_from_embedded` reads `ebook-meta`'s display output and merges title/authors/publisher/pubdate/language per-field over the filename parse; ISBN is deliberately never seeded (embedded identifiers are misidentification-prone). Guards that keep a bad seed from failing phase 2 or beating the decided conventions: a pubdate that does not parse as ISO is dropped (cquarry's add_book raises on a bare year), a read whose stderr carries calibre's traceback returns nothing (calibre exits 0 on unparseable files and prints its own reversed-order filename guess), `Unknown` placeholders are dropped, a missing ebook-meta binary degrades to filename-only with a warning, and a per-file read failure is recorded in the entry's `repairs`. The skill's step 5c is rewritten around the new seeding; the correction pass is now usually a verify.
- **The phase-2 `#source` stamp is verified in-batch** (the cc6 boxes): inside the one `batch()`, a fresh book's first `set_custom_column` must report changed, or the import rolls back and the verb exits 1 with the library unwritten. The accompanying audit is an erratum on the observations: both signed manifests carry ZERO `imported_id`s (phase 2 saves the resume record immediately after the import), so neither batch went through the verb; the DB actually shows the reviewed provenance landed correctly on 77 of 79 books, with the two mismatches being the manifest-None files (one picked up Z-Lib, one Anna's Archive) and no all-Anna's-Archive state present. The out-of-verb door is outside the verb's reach; the effect-flag check is the in-verb half (a true read-back would need a cquarry custom-column reader and is recorded as a future option).
- **lossy_consent fires only on real lossy strips** (the consent box, observed 2026-09-17 and 09-19): `_mirror_lossy` still records every gate-accepted bindery repair in the sealed record, but each repair now names its class (`"lossy": true/false`, judged by `_LOSSY_REPAIR_MARKERS`, the five fix keys bindery's own gate treats as lossy: stripped_pagination, stripped_broken_tags, stripped_watermarks, dropped_marker, stub_docs_dropped), and only lossy-marker repairs set the file's `flagged`. Structural-only files stop firing vacuous consent decisions, and the decision's detail carries the lossy summaries. Phase 2's consent re-drive flips and refuses over every recorded repair, lossy or structural, because bindery's re-drive applies all of them. The cleaner long-term home (a structured `fixes` dict in bindery's phase-1 report) is recorded on bindery-cli's roadmap.
- **Docs and tests**: CLAUDE.md gains the 3.49.0 contract-notes section; the roadmap's five findings boxes are ticked with the audit results; the phase-1/phase-3 library skills and bindery-cli's roadmap are updated in the same release (the sweep rule). New tests: the ebook-meta seam parse and phase-1 seeding merge/fallback paths, the in-batch stamp rollback, the structural-record flip and refusal on consent re-drive, the lossy class mirrors, and the real audit_drm CSV round-trip (615 tests).


# 3.48.0 (2026-09-17)

### The wave-2 refactor and consent batch: one dest-list source, one backup helper, and the lossy consent moves into the manifest

- **The parallel write-dest lists have one source** (roadmap "new work noticed", L2.14): `src/cquarry_cli/dests.py` now holds `SINGLE_BOOK_DESTS` (writeops), set mode's target sources and `--batch-*` verbs (setwrite), and the restrict-refusal aggregate `WRITE_FLAG_DESTS` (restrict). The three consumers import their slices, and tests/test_dests.py pins every member against build_parser(), so a dest that exists only in a list (or only in the parser) cannot rot.
- **One backup helper: `backups.make_backup`** replaces the triplicated `_backup_db`/`_make_backup` (run phase 2, the integrate verbs, set mode's `--apply`). The recorded error-mapping decision: a `--backup-dir` inside the library is a usage problem (exit 2) at every door, so the shared helper raises the stdlib-neutral ValueError and each dispatcher keeps its own usage path; unwritable destinations and sqlite failures raise ValueError too (set mode already wrapped them into its usage path; run/integrate previously propagated a traceback). Same timestamped sqlite-API backup, same on-disk shape.
- **bindery's `manual_watermark_repair` decisions mirror into the manifest's `decisions_needed`** as `manual_repair` entries (`_mirror_bindery_decisions`, the sibling of 3.43.0's `_mirror_lossy`): books bindery refuses to auto-strip used to vanish from the durable record entirely.
- **The lossy-pending double-manifest wrinkle is closed**: a dry phase 1 now emits a `lossy_consent` decision per lossy-flagged file, and the reviewer resolves it in the manifest (set the decision's `"resolution"` to `"apply"`, re-sign). Phase 2 then drives `bindery run phase1 --apply-lossy` itself before the import batch, flips the lossy records to applied, and consumes the decisions, so consent no longer requires the phase-1 re-run that minted a second manifest and orphaned the first. Consent is all-or-nothing (a partial resolution refuses before anything runs); a failed strip fails the verb with the library unwritten; an unresolved lossy_consent still blocks like any open decision.
- **Docs truth**: CLAUDE.md's contract-note sections are back in chronological order (newest first; 3.38/3.39 came in from the basement) with a 3.48.0 section on top, and the spec's script table gains `check_pdf.py`, `comments_census.py`, and `db_util.py`. Note: the 3.46.0 entry claimed this docs item; the work actually lands here.
- **Flag-coverage backfill**: `--show-tags`, `--show-id`, `--primary-only`, `--plugin-data`, `--show-author-details`, `--set-comments`, and `--clear-comments` had zero tests; tests/test_flag_coverage.py pins all seven against the real render and write paths (including the comments table's id column and the metadata_dirtied queue).
- **The tag tree renders real libraries again**: 3.47.0's rolled-up counts re-derived the arithmetic inline and crashed on depth-3 subtrees (a dict child recursed as an addend; the real library's Fic → Classic → African tripped it in run_tests.sh, the suite's fixtures stopped at depth two) and dropped a parent's own direct books wherever it also had children. The renderer now consumes cquarry's `tag_rollup` directly (the engine derives, the frontend renders), so every node shows its true subtree total, and a regression test pins the real shape.
- Suite: 575 → 601 tests.

# 3.47.0 (2026-09-16)

### The engine predicates adopted: identifierless listing, tag-tree rollups, pace year buckets, engine-driven duplicates

- **`--identifierless`**: books carrying no identifiers at all, listed as `[id] title` through cquarry's `find_identifierless` (L4 rank 11's curation queue for Calibre-Companion-style lookups); a fully identified library reports clean.
- **Tag-tree rolled-up counts**: every node of `--tags --tree`'s taxonomy now shows its rolled-up book count -- a node's total is the sum of the leaf tags beneath it (cquarry's `tag_rollup` arithmetic, rendered in the tree).
- **`--analytics pace --pace-granularity year`** (L4 rank 10): the addition timeline buckets by year instead of month.
- **Duplicate detection is the engine's predicate now**: the audit's hand-rolled (title, primary author) grouping is replaced by cquarry 1.8's `find_duplicate_books` -- same key shape, but the ids inside a duplicate row are sorted numerically where book-iteration order used to decide (the one visible CSV difference).
- The stale series-clear pin updated to the cquarry 1.23.1 fixed semantics: a cleared series resets `series_index` to 1.0, never NULL on real schemas.

# 3.46.0 (2026-09-16)

### The L4 headliners land -- Markdown search results, a machine-readable health digest, a TUI that finally covers the whole read surface, and honest format refusals

- **`--search QUERY --format md`** (L4 rank 1): the Markdown catalog emitter over any query's match set -- headings per author, bulleted bold titles, the library UUID provenance header, and the query recorded in a scope note. Composes with `--restrict` free (the view is already the database), and `--output` names the file as anywhere else; the default output is `search_results.md`. Delegates to `write_catalog`, so the emitter cannot drift from the catalogs.
- **`--health --format json`** (L4 rank 6, first half): the digest's counts as a machine-readable payload -- issue counts, problem tallies, metadata-quality rows, tree/FTS findings, pending OPF sync, and the annotations-dirtied count riding beside the OPF line (cquarry's `get_annotations_dirtied_books`, unconsumed since 1.23). **`--fail-on-findings`** is the second half: opt-in, flips the digest's exit from the standing 0 to 1 when anything was found, turning the dashboard into a gate. Quiet mode still gates on the exit, so scripts get both.
- **Per-mode `--format` corners refuse instead of ignoring** (roadmap 1351): `--book --format md` used to render plain text silently; `--fts --format csv/ai/md` did the same; `--health --format <not-json>` ignored the flag entirely. All three now exit 2 naming the one format the mode supports.
- **The TUI menu covers Format Stats and the Trash Listing** (roadmap 1312's residue plus the 3.45.0 gap): the README's "menu covers every read mode" claim is true again, and the 3.45.0 trash surface has a menu door.
- **The stale series-clear pin updated**: `test_set_series_with_index_then_clear` still expected `series_index = NULL` after a clear -- the exact IntegrityError the cquarry 1.23.1 fix closed on real schemas (`REAL NOT NULL DEFAULT 1.0`). The test now pins the fixed semantics (clear resets to 1.0, the link row gone).
- Docs truth: the spec's script table gains `check_pdf.py`, `comments_census.py`, and `db_util.py`; CLAUDE.md's contract-note headers return to chronological order.

# 3.45.0 (2026-09-15)

### The curation verbs land over the 1.19.0 riders, the trash gets a surface, and the live prose layer cleans up

- **`--rename-entity KIND OLD NEW`**: the fix-the-misspelled-name verb over cquarry 1.19's `rename_entity`, which had ridden the floor for two releases with zero consumers. Renames a tag, author, series, or publisher everywhere; a rename into an existing name MERGES the rows (links move to the survivor, duplicate links drop); a no-match old name is a clean exit 1 and an unknown kind a usage exit 2. Author renames recompute `author_sort` and re-lay paths; series merges renumber incoming books.
- **`--set-author-sort` / `--set-title-sort BOOK SORT`**: the passthrough sort setters, storing hand-tuned corrections verbatim; a later `--set-authors` / `--set-title` deliberately recomputes over them.
- **The trash surface**: `--trash` lists the library's `.caltrash` entries (category, book id, age, files) through a pure read-only filesystem inventory, and `run trash --empty` / `--expire DAYS` owns the lifecycle through cquarry 1.20's verbs, dry-run listing by default with `--apply` executing. The apply half opens `metadata.db` writable to reach the upstream verbs, so the closed-Calibre guard applies; no backup is owed because the database itself never changes. `--format json` carries the plan/results shape.
- restrict's refusal list, `SINGLE_BOOK_DESTS`, and the setwrite combination guard keep step with the three new write dests, with a test pinning that they must; the README's full-help dump is regenerated byte-identical from the live parser.
- **The live em-dash layer is gone**: all eleven rendered CLI separators (including the catalog header frozen into README's sample output), the README/spec titles, and every live README/spec line are recast; the patchnotes 3.40.0 entry's ASCII-dash sites are recast; the "not crying wolf" echo now appears once; the `CalibreQuarry (cquarry-cli)` rename injections are down to one first-use mention (fixing the possessive grammar break). Comments keep their dashes by convention.
- **Comment truths**: `_fetch_metadata`'s docstring names the `failed` return; the download-segment comment no longer names `calibredb`; integrate's docstring says which verbs actually drive external programs; setwrite's JSON report shape names the `ids` key; treeaudit's tolerance wording matches its `extra_cover_file` class; `audit_isbns`' exit contract names the advisory rider; `spot_check`'s 99 means "99 or more failures"; `compress_pdf`'s workflow names both synced size records; the three "Stdlib only" headers that import vir_tui say so; cli.py and tui.py carry module docstrings.
- **Polish**: the five dead `[DRY RUN]` conditionals are gone; audit's dead nested quiet-guard is unwound; `run_cover` counts already-so rows like `run_convert`; `run_flush` honors `--format json`; the FTS extraction-errors preview gains its tail; the `run.py`/`setwrite.py`/`fetch_library_codes.py` pgrep guards fail closed on OSError like integrate and reconcile already did.
- **Housekeeping**: scripts/ exec bits normalized (every shebang'd script executable; the shared `db_util.py` helper and the JSON template not), and pyproject takes the PEP 639 shape (SPDX `license = "MIT"` + `license-files`, the License classifier dropped, `Python :: 3 :: Only` added; wheel metadata verified). GitHub topics drop the duplicate `python3` and near-zero `python-314`.
- New-work boxes recorded on the roadmap: the dest-list constants module, the `_backup_db` triplication, the per-mode `--format` corners, bindery's unmirrored `manual_watermark_repair` decisions, the lossy double-manifest wrinkle, and the UI-only pypi tag policy.
- Suite: 542 → 559 tests.

# 3.44.0 (2026-09-15)

### The truth-and-hardening batch: the raw-SQL reads retire, every lying header tells the truth, and the publish path locks down

- **The frontend tier's last unrecorded raw-SQL reads are gone.** `_precedent_tags` (the phase-3 prompt's four-table JOIN) is promoted to cquarry 1.22's `CalibreDB.precedent_tags` -- released upstream under the cross-repo grant and consumed here with the floor bump (cquarry >= 1.22.0) -- and `_remove_book_dry_run` reads through cquarry's CalibreDB instead of raw sqlite3. `modes/fts.py`'s sidecar read remains the one recorded exception. Both reads are pinned end to end by tests.
- **The publish path hardens** (the workspace batch, byte-identical across cquarry and CalibreQuarry; vir-tui verified as already shipped): SHA-pinned actions (the pypa publish action was a moving branch holding `id-token: write`), a top-level `contents: read` permissions block, a no-cancel concurrency group, the CI's pinned ruff gates before the suite, a strict twine check plus a wheel smoke-install, and a `create-release` job that mints the GitHub Release from the tag's verbatim message. Tag protection ships as a `release-tags-protected` ruleset (deletion blocked for `refs/tags/v*`), and an actions-only dependabot keeps the pins current. One piece is recorded as reverted: REST-created environment deployment policies are branch-type only and reject tag deployments outright (cquarry's v1.22.0 publish proved it live); a UI-applied tag policy is the reopen item.
- **The comment/header truth batch**: the `--fields` help no longer advertises `comments` (backfill refuses it by design); `validate_metadata`'s header lists all fourteen checks (three were missing); librarything's module header documents the real `cquarry --exportlt` surface instead of a standalone CLI that never existed; integrate's convert skip comment names both shapes it swallows; `SINGLE_BOOK_DESTS` actually carries every single-book dest (add_tag/remove_tag included, and setwrite drops its duplicate inline pair); the `-> None` annotations hiding load-bearing exit codes in export and catalog tell the truth; and `reconcile_file_metadata`'s pgrep guard is fail-closed on OSError like its own comment always promised.
- **The docs tell the truth**: the spec's accreted cquarry-floor sentence (stale three times) collapses into a floor-plus-bumps list with the floor pinned against pyproject by a test; the `--format` row names `md`; the no-network claim scopes itself to the read surface and names `run backfill` as the one exception; and the README test-suite section says 542 tests across 26 files, naming every suite (it said 373 and named ten).
- **The version-sync guard is real now**: tests enforce the spec's Version header, the spec's cquarry floor, and the roadmap's `Updated as of` stamp, alongside the existing code/VERSION/pyproject/patchnotes set -- the three carriers whose drift the audit caught live.
- **Housekeeping**: `.gitignore` gains `venv/`, `.venv_ci/`, `.pytest_cache/`, `.ruff_cache/`, and `.claude/` (the tool self-ignores were masking the gap); the dead `[dependency-groups]` pytest residue is deleted; `docs/taxonomy.example.yaml` ships a placeholder `library_path`; README's LICENSE and screenshot links are absolute URLs that render on PyPI; and REPORT-12-Sept.md moves to `docs/` with its roadmap references updated.
- Suite: 536 → 542 tests. Floor: cquarry >= 1.22.0.

# 3.43.0 (2026-09-15)

### The record-integrity batch: the same-day manifest collision, the Z-Lib provenance ruling, the lossy-consent hole, and the exit-code unification

- **Two same-day batches can no longer destroy each other's manifests** (the final audit's HIGH). Phase 1 saved every batch to a fixed `{date}-batch.json`, so a second batch on the same day silently overwrote the first, destroying the durable record (imported ids, decisions) that phase-2 resume and phase-3 consume. The newcomer now takes `{date}-batch-2.json`, the same exists()-loop the backup paths already used three times. Regression-tested on a real collision.
- **Provenance seeds `Z-Lib`, the ruling's spelling.** The 2026-09-13 enum ruling renamed the #source value to `Z-Lib` (Brandon's entry spelling), but the seeder still emitted the 3.40-era `Z-Library`: every z-lib file in a 3.42-run manifest failed its phase-2 stamp until hand-corrected (19 files in the 2026-09-14 STEM run). The seeder, the test fixture's enum, and both import skills now track `Z-Lib`; manifests produced by 3.40-3.42 still carry `Z-Library` and need the hand-correction before signing.
- **Bindery's gate-accepted EPUB repairs land in the manifest's lossy records** (observed the same run). Bindery's phase-1 report carried an `apply_lossy` decision naming gate-accepted repairs, and the manifest still wrote `{flagged: false, repairs: []}`: the seal bound nothing, so signing consented to repairs it never saw. `_mirror_lossy` now walks bindery's repair records: status accept/partial becomes `flagged: true` plus the named repairs and an `applied` flag, in both dry and `--apply-lossy` runs.
- **The "Calibre is running" refusal is lock-class exit 1 everywhere.** Set mode exited 1 while the five run/integrate doors (phase 2, phase 3, dispatch_integrate) exited 2, and scripts branch on these codes; the recorded discipline ("usage problems exit 2, lock/write errors exit 1") now holds across all of them. dispatch_integrate also runs its usage guards before resolving the library, so `run convert` with a missing `--ids` is a usage error (exit 2) however resolvable the library is. The two 3.41-era guard pins were updated with the reasoning.
- **`--export` refuses honestly.** `--export --format md` (md became a legal catalog format in 3.42.0) and a bad `--show-custom` printed their refusal and exited 0, reporting success while writing nothing; run_export now returns 2 and 1 respectively, exactly like the search-export path. The implicit `--wing` catalog fallback also passes `--format` through, so `--wing W --format md` renders Markdown instead of silently plain text.
- **A typo'd TUI scope no longer runs unrestricted silently.** The `_restricted` parse-failure note was printed and then immediately erased by the next terminal reset; it now goes through the blocking notice, so the reader must acknowledge it.
- **`--restrict ... --tags` obeys the universe.** `--tags` was the last read mode reading a global aggregation through the RestrictedView; tag counts are now recounted from the scoped book rows. Correction recorded against the final audit: its ratings-recount half was a misdiagnosis (the recount's key was and is correct; a test pins it so the suggested "fix" cannot land later).
- Suite: 525 → 536 tests. Floor note: the vir-tui floor moved to >=2.5.0 on 2026-09-14 (upstream 2.4.0/2.5.0 are additive; every fresh resolution takes it automatically).

# 3.42.0 (2026-09-13)

### The blitz candidates close: --health, the era split, Markdown catalogs, and the TUI's Phase 19 surfaces

- **`--health`, the one-shot digest.** The audit's finding counts in one short screen: book issues with the top problems, duplicate groups, series gaps, conversion overrides, the metadata-quality trio, the filesystem tree, FTS coverage, and the pending OPF queue. Both renderers now consume one shared derivation (`collect_issues`), so the CSV and the digest cannot drift; `--restrict` scopes the book-level classes exactly as it scopes `--audit`, and `--health` always exits 0 (a dashboard, not the audit's CSV).
- **The reading-analytics era split.** Days-from-added-to-finished used one median over all spans, and backfilled pre-library reads (finished before their added date) dominated it: the real library's median was -489, which said nothing about how cataloged books actually read. When negative spans exist the two populations report separately (library era / pre-library, each with median, mean, min, max); a library with no pre-library reads keeps the previous single line unchanged.
- **Markdown catalogs.** `--format md` renders the catalog's Markdown shape: one `#` header with the same provenance content, `##` per author, bulleted books with bold titles, an hr and a bold total. `--catalog` passes its format through, and the wing and saved-search sweeps name their files `.md`. The plain text form is untouched when no format is given.
- **The TUI joins Phase 19.** Five new menu entries, each with a shared scope prompt that adopts the `--restrict` modifier per invocation (blank = whole library; an expression resolves once through the CLI's RestrictedView; a parse failure notifies and stays unrestricted): Content Search (FTS), Saved Search Catalogs, and Library Health in the first section; Reading Analytics and FTS Index Status under Analytics. The Catalog and Catalog Wings entries gain a Markdown prompt. The menu structure is testable now, with the Settings section pinned where the s/q aliases need it.
- **Cosmetic**: detail-less plan lines (backfill, polish, cover, flush dry runs) no longer end in a trailing space (the recorded Matrix 3 note).
- Suite: 512 → 525 tests.

# 3.41.0 (2026-09-13)

### The six-lens audit batch: three HIGH integration-seam defects, the run-verb hardening, and the routed metadata-quality rows

- **`run flush --apply` no longer writes outside the queue.** The verb joined each chunk's distinct ids into one hyphen range ("5-900"), and calibredb reads a range as EVERY book between the endpoints, so a non-contiguous dirtied set embedded metadata into books the queue never named. Ids now pass space-separated, and the regression test pins a 1,3 queue against touching the between book. A bad `--ids`/`--search` on flush is a usage error (exit 2) instead of a traceback.
- **`run phase2`'s metadata fetch can actually succeed now.** `_fetch_metadata` passed the output path after `-o`, but `-o/--opf` is a store flag whose OPF arrives on stdout: the path was a silently-ignored stray positional, the success gate always failed, every import queued a bogus `metadata_download` decision, and the ok branch, `_apply_opf`, and the clobber watch were dead code (the sibling seam 3.39.2 fixed in the backfill; this call site was missed). Stdout is staged to the temp file like the backfill does; the ambiguity sniff reads "multiple" only, since the no-result log's "No matches found" classified every empty lookup as ambiguous. The seam tests mock the subprocess, not the verb, so the revived path runs for real.
- **`run convert --apply` no longer overwrites an existing target.** Converting to a format the book already has used to plan the conversion anyway: ebook-convert overwrote the file, then the registration raised uncaught. Like the merge verb's move list, the plan skips such books ("already has TARGET"), apply counts them already-so, and a registration failure is a failed report row instead of a traceback.
- **`--restrict` is refused with the run verbs** (spec 3.4's contract, previously bypassed by dispatch order): `--restrict EXPR run ...` ran unrestricted; it now exits 2.
- **The integration-verb pgrep guard is fail-closed**: a pgrep timeout (or an unrunnable pgrep) answers assumed-RUNNING and refuses `--apply`, matching run.py's recorded semantics instead of proceeding against a live Calibre.
- **`run backfill` failures are real**: a book whose OPF fails to apply is a counted failure that fails the verb (exit 1) instead of "Applied 0, failed/skipped 0" at exit 0; a malformed OPF or refused write is a report row, not a traceback; a hung lookup times out into a failed row; `--fields isbn` prefers the `opf:scheme=ISBN` identifier and falls back to an ISBN shape through cquarry's `to_isbn13` (the first `dc:identifier` could be a Goodreads id); the fetch no longer appends a stray `--opf <path>` positional.
- **The catalog sweeps report per-file failures**: `--all-wings` discarded write failures entirely ("All wings written" at exit 0), and `--all-saved-searches` counted a catalog before the write ran. Both now count only files that exist, drop the stale file of a failed entry, warn per failure regardless of `--quiet`, report "N of M written", and exit nonzero.
- **Set mode's backup goes through the sqlite backup API** (the last copy2 door among the write paths; a file copy of a database with a hot journal can snapshot a state its WAL would never replay into).
- **`--audit` renders the routed metadata-quality rows** (the bindery ruling of 2026-09-12): cquarry 1.21's `find_invalid_uuids`, `find_sentinel_pubdates`, and `find_bad_language_codes` as advisory `issue_type` rows with the offending values in brackets and summary blocks, one class per commit with fixtures and false-positive notes. Real-library probe: all three classes are clean at the database level; bindery's 51 OPF-085 warnings were file-side (stale sidecar OPFs), not DB drift.
- **Test hygiene**: the `__main__` guards of three test files moved below the suites appended after them, so direct-file runs exercise the 3.39/3.40 regression classes again (discovery was never affected); and the phase-3/backfill guard tests now pin the closed-Calibre pgrep instead of assuming it, so a desktop Calibre that happens to be open no longer flips five outcomes.
- Suite: 483 → 512 tests. Floor: cquarry >= 1.21.0 (the write-path fixes plus the predicates).

# 3.40.0 (2026-09-12)

### The post-release decisions: whitelist, Z-Library provenance, and a retraction

- **The enum "bug" was a misdiagnosis (retracted).** The 3.37.0 notes recorded that the contains form over a normalized enum column (`#reading_status:Read`) matching the whole library was a cquarry engine issue. Instrumented comparison says otherwise: contains is honest case-insensitive substring semantics, identical to upstream's CONTAINS_MATCH (`query in t`), and in this library every status value ("To Read", "Reading", "Read") contains the substring "read", so a full-library match is the correct answer. cquarry needed no fix. Prefer the exact form (`=Read`) for precise enum selection; that guidance stands.
- **The tree audit whitelists the library root's workspace furniture** (the 2026-09-12 decision): dot-entries (`.claude/`, `.ruff_cache/`, `.nomedia`, `.trackerignore`) and the named doc/tool set (CLAUDE/AGENTS/MEMORY/README/roadmap/spec/patchnotes/refresh/TAXONOMY `.md`, `taxonomy.json`/`taxonomy.yaml`, `validate_library.py`) are never findings: a library that doubles as a working checkout carries them by design. On the real library this drops 13 findings to zero.
- **Z-Library provenance goes forward** (the enum decision pending since 3.35): z-lib filename markers (`z-library.sk`, `1lib.sk`, `z-lib.sk`) now seed #source "Z-Library" instead of "Other". Your one-time step: add the `Z-Library` value to the #source enum in Calibre BEFORE importing a z-lib batch; enum validation refuses unknown values, deliberately. Existing "Other" rows stay untouched.
- **`run backfill` live-verified** under an authorized one-off network drill on a scratch library: the fetch, the OPF round-trip, and the title write all work end to end (the drill also caught that the verb's plugin restriction allowed no metadata source at all; fixed alongside).
- Suite: 482 → 483 tests.

# 3.39.2 (2026-09-12)

### The functional-pass matrix audited backfill and the shared target plumbing; six defects fixed

- **`run backfill --apply` was dead on arrival**: the command builder orphaned its own `--opf` argument (a leftover slice dropped the temp-file path), so the metadata source could never deliver and every book failed. Fixed and proven end to end: a mocked source writes a real OPF, the fetched title lands through cquarry's write module.
- **`_apply_backfill` looked in the wrong namespace**: real fetch-ebook-metadata OPFs use `dc:`-prefixed elements; the code searched the opf wrapper namespace and would have found nothing. Fixed; the end-to-end test pins the real shape.
- **`--fields comments` was accepted, planned, and then silently ignored** while reporting "applied": comments is now refused with the available list. Overwriting a curated description from a publisher OPF is a curation decision, not a backfill.
- **`run backfill --apply` required no `--backup-dir`** despite mutating metadata.db: it is in the backup set now.
- **`--search` silently beat `--ids`** when both were given (the ids, including unknown ones, were never validated): the combination is refused (exit 2), which is what "exactly one target source" always meant.
- **A bad `--search` expression crashed with a raw traceback** in every verb: it is now a clean usage error (exit 2).
- **`--format json` and `--quiet` work after `run`** (subcommand position), matching `--db`'s dual-position treatment; plans and reports carry `{plan}/{results}` JSON either way.
- Backups moved to after plan validation: an invocation aborted by a usage error no longer writes a backup nobody needs (timestamped backups made this harmless, but it was undocumented behavior).
- Found by the functional-pass matrix (inspection + dry-run probes) and closed with 6 new regression tests, including backfill's first. Suite: 476 → 482 tests.

# 3.39.1 (2026-09-12)

### The live drills caught two calibredb seams

- **`run flush` passed metadata.db to `--library`**, which wants the library DIRECTORY: calibredb died with `apsw.CantOpenError` on every call. The verb now passes the directory and its id spans match calibredb's documented grammar (space-separated ids, hyphen ranges).
- **`run export` passed `--dont-save-opf`**, which does not exist (the real flag is `--dont-write-opf`): every export refused with a usage error. Fixed, and both verbs now regression-test the exact command line they build. Found by the live mutating drills on a scratch library, which is what they are for.
- Skills sync: swept both import skills for the C verbs; they are library-maintenance surfaces with no import-flow teaching and nothing went stale. Suite: 474 → 476 tests.

# 3.39.0 (2026-09-12)

### Phase 19 C: the integration verbs (subprocess-driven; no new dependencies; every verb dry-run first)

- **`run convert`**: `ebook-convert` over a resolved set (`--search`/`--ids`); the source is `--from-format` or the largest other format, the output lands in the book's directory under Calibre naming and registers through `WritableCalibreDB.add_format`. Failures are per-book and listed.
- **`run polish`**: `ebook-polish` with `--polish-ops` (smarten, unused-css, compress-images, subset-fonts, jacket, kepubify) on each book's EPUB; the post-verify re-syncs the polished file's size through `set_format`, so Calibre never sees a stale size.
- **`run cover`**: places an image (`--cover FILE`) or removes the cover (`--remove-cover`) through cquarry 1.19's `set_cover`/`remove_cover`; closes the loop the coverless/low-res/aspect audits open.
- **`run export`**: `calibredb export --template` per resolved ids into `--dest`; calibredb missing is a clean setup refusal, not a traceback.
- **`run merge --keeper ID --duplicate ID`**: the duplicate's unique formats are copied into the keeper's directory and registered, then the duplicate's removal goes to cquarry 1.20's trash (`.caltrash/b/<id>/`, recoverable by hand until expired or emptied).
- **`run flush`**: the headless OPF-queue flush: `calibredb embed_metadata` over the `metadata_dirtied` ids in `--chunk` batches; an empty queue is a clean exit 0.
- **`run backfill`**: drives `fetch-ebook-metadata` per book (network only at `--apply`) and applies the requested `--fields` through cquarry writes, one batch per book.
- **Shared discipline across all seven**: dry-run by default with a printed plan; `--apply` demands a closed Calibre (anchored pgrep) and, for metadata-mutating verbs, a timestamped `--backup-dir` outside the library; targets resolve read-only first and unknown hand-supplied ids abort (exit 2) before anything opens writable; one report shape with per-book results and `--format json`.
- **check_library subprocess parity: skipped** by the recorded A.3 route decision (the tree audit is CQ-native since 3.37.0).
- Erratum for 3.38.0: that release's note said the skills sweep found "nothing stale"; the sweep also ADDED teaching (phase-1's check_pdf depth note and phase-3's year_mismatch interpretation), which the released entry undersold.
- `run` now also accepts `--db` after the subcommand (the facility-run document has been suggesting that shape all along). Suite: 461 → 474 tests.

# 3.38.0 (2026-09-12)

### Phase 19 B: the audit-depth batch (one class per commit, each with its fixture and false-positive note)

- **Content-duplicate fingerprinting** (`scripts/audit_duplicates_content.py`): 64-bit simhash over 3-word shingles of each book's spine text finds re-downloads filed under different metadata; a bottom-32 shingle-sketch candidate pass catches omnibus containment (an omnibus's simhash is not close to the standalone's, so Hamming distance alone never sees it), and candidates are classified exactly: `near_duplicate` vs `omnibus_overlap`. Front-matter-only files are excluded (under 200 shingles a simhash is noise) and formats without an extractor are skipped, not guessed; legitimate public-domain reissues are findings by charter. ~1s per book: scope with `--search`/`--ids`.
- **Truncation cross-checks** (`scripts/audit_truncation.py`): the Count Pages plugin's page counts meet poppler's `pdfinfo`; more than 20% disagreement is `page_count_mismatch`, and `stale_plugin_data` (catalogued size drifted, the plugin's own needs_scan flag, post-scan mtime) is its own class. Only PDF rows are checked: the plugin's EPUB pages are word-count estimates by design.
- **Author-sort sanity** in `validate_metadata.py`: `AUTHOR_SORT_NOT_INVERTED` (sort identical to a multi-word display name) and `AUTHOR_SORT_ORPHAN` (matching no legitimate shape of the book's authors). Hosted locally by decision: cquarry never boxed the predicate, and the promotion remains a future option. The first cut compared against display names only and flagged 7718 of 7842 real books; the real-library probe caught it within minutes and the fix accepts every legitimate Calibre shape (display name, the authors.sort column, mechanical inversion, the `&`-joined multi-author sort). Real probe after the fix: 0 orphans.
- **DB-level ISBN checksum** in `validate_metadata.py`: `INVALID_ISBN` warns on any isbn identifier failing its check digit (cquarry's existing helper; no file open). Blank-ish values are "no ISBN", not invalid ones.
- **Cover aspect-ratio bands** (`scripts/audit_cover_aspect.py`): covers outside w/h 0.55-0.80 report as advisory `cover_aspect_narrow`/`cover_aspect_wide` through cquarry's header-only image readers (no image library). Legitimate landscape art exists; the audit surfaces the distribution, the operator judges.
- **FTS coverage audit** in `--audit`: the A.1 staleness classes render as `fts_coverage` CSV rows. With no sidecar the CSV stays silent (the rows would be the whole library) and the prose summary carries the absent-sidecar note instead.
- **PDF battery depth** in `check_pdf.py`: text sampled at pages 1, middle, and last (the page-1-only sample passed OCR-once scans clean; a partial pass is now `text_layer_partial`), and image DPI parsed from the existing `pdfimages -list` output as an area-weighted mean (a small sharp logo cannot hide a full-page 72-dpi scan; below 150 dpi is a `low_dpi` advisory). Advisory classes only: the structural total and the run-verb seam contract are unchanged.
- **Copyright year vs pubdate** in `audit_isbns.py`: the front-matter pass captures (c)-years (each copyright marker claims the years on its line), and an earliest-year-vs-pubdate gap over two years is a `year_mismatch` advisory with its own report section, riding the exit-1 findings contract. A reprint legitimately prints the original year; the report asks whether the pubdate describes this edition.
- Skills sync: swept both import skills for the new audit surface; nothing teaches the old shapes, no staleness found. Suite: 433 → 461 tests.

# 3.37.0 (2026-09-12)

### Phase 19 A: --restrict scopes everything; FTS content search; the tree audit; reading analytics

- **`--restrict SEARCH` scopes every read mode.** Stats, audits,
  analytics, exports, catalogs, full-text search, and the rest compute
  over the books matching a search expression (a wing composes as
  `vl:Name`). The implementation is a scoping view over cquarry's
  connection: every predicate and stat is still derived by cquarry,
  only the inputs are scoped, and the two SQL-level aggregations
  (entity counts, format stats) are recounted so they stay honest.
  Book-level audit findings follow the restriction; library-shape ones
  (orphan dirs, root strays) always report globally. Write verbs and
  `--book`/`--id` refuse the combination (exit 2); a bad expression
  exits 1 like `--search`. Upstream precedent: `--restrict-to` on
  calibredb fts_search and restricted-id category counts.
- **`--fts QUERY` searches what the books say.** Content search over
  Calibre's `full-text-search.db` sidecar (the plain `books_text`
  table; no FTS5 machinery), case- and accent-folded, every match
  naming its formats, `--format json` export through the output guard.
  Every run ends with an index-staleness summary in separate classes
  (never indexed; indexed empty; extraction errors; stale entries
  queued in `dirtied_formats`), and `--fts-status` reports just that.
  A missing sidecar (the common case until Calibre builds its index)
  degrades with a note, never an error.
- **`--audit` now walks the filesystem.** Tree rows against the
  database: missing book dirs and format files, extra format files and
  unknown files inside book dirs, covers on disk the DB does not
  claim, orphan book dirs and author dirs, malformed book-dir names,
  stray root files, and unreadable directories. CQ-native by decision
  (no calibredb dependency; the walk composes with `--restrict` and
  the shared CSV shape); upstream check_library's class list is the
  completeness checklist. `metadata.opf`, any `*.opf`, cover files,
  and `data/` are never extras; name comparison is case-insensitive.
- **`--analytics reading` (read-only).** The `#reading_status` funnel
  in the column's configured enum order with `(no status)` last;
  recent finishes from `#date_read`, newest first; days from added to
  finished with median/mean/min/max and a stale-timestamp note. The
  NON-NEGOTIABLES write ban is untouched: an mtime-pinned test proves
  nothing writes. Missing columns degrade to a clear message.
- **`--all-saved-searches`.** One catalog per saved search into
  `--outdir` (the `--all-wings` analog), each headed with the search's
  own expression; zero-hit searches write nothing and say so; an
  unresolvable search is skipped with a warning, never a dead sweep.
- **`@Name` user-category resolution: skipped by its own gate.** The
  library's preferences carry zero user categories (read-only peek),
  so the box records not-in-use instead of building a resolver. If
  categories ever appear, the right home is the cquarry search engine.
- Adopts cquarry 1.20.0 (floor bump ahead of Phase 19 C's integration
  batch; the trash lifecycle and create/delete_custom_column land in
  the shared layer this CLI's next release consumes).
- Adopts cquarry 1.18.0 (floor bump only; no behavior change required
  here yet): the FTS sidecar reads, the search-parity honesty pass, and
  the write completions land in the shared layer this CLI consumes;
  Phase 19 consumes them for real.
- Adopts cquarry 1.19.0 (floor bump only): the four approved write verbs
  land in the shared layer (rename_entity/remove_entity_everywhere, the
  misspelled-author fix; set_cover/remove_cover, which closes the
  low-res-cover audit loop; the verbatim sort setters; and
  save/restore_original_format). Phase 19's curation and cover verbs
  build directly on these.
- Found while composing `--restrict` with the status column and
  recorded for the cquarry lane: the contains form over a normalized
  enum column (`#reading_status:Read`, quoted or not) currently
  matches the whole library; the exact form (`#reading_status:=Read`)
  is correct. Fixing it belongs upstream in the cquarry search engine.
- Skills sync: phase-3-import's audit step names the new tree classes,
  runs the audit with `--output` outside the library root (a stray
  audit.csv there is now itself a tree finding), and uses `--restrict`
  to scope post-import verification to the batch's tag; phase-1-import
  swept, nothing stale. The README's full help dump was regenerated
  from the live parser. Suite: 385 → 433 tests.

# 3.36.0 (2026-09-10)

### The audit mode absorbs conversion overrides

- **`--audit` reports manual conversion overrides.** The last open box
  (promoted from the 3.34 sweep's scripts verdict): the check behind
  `scripts/audit_conversion_overrides.py` now renders inside the audit
  mode. Every book carrying a per-book `conversion_options` recipe gets
  a `conversion_override` row in the CSV (book id, title, author, the
  format, and the recipe blob's size) plus a summary block naming the
  affected books, with the pointer to Calibre's conversion dialog where
  those blobs are inspected or cleared. The rows consume cquarry's
  `get_conversion_profiles` (the predicate's library home; the frontend
  renders, never re-derives, and the pickles are never unpickled).
- **The standalone script stands.** `audit_conversion_overrides.py`
  keeps its pipeable surface (`--quiet` prints only the ids; exit 1
  when any are found, so the report feeds a repair workflow). The mode
  keeps `--audit`'s exit-0 reporting contract; no exit-code change for
  existing users of either surface.
- Housekeeping: the `--audit` help line names the new check and the
  README's full help dump was regenerated from the live parser (the
  dump had also drifted from the parser on `--format-stats`' position,
  which this regeneration fixes). Suite: 382 → 385 tests.

# 3.35.0 (2026-09-10)

### The correctness batch: the stamp convention, provenance seeding, and the qpdf verdicts

- **The filename-stamp convention is decided (roadmap :902).** The stamp
  writer is the authority: run.py's parser reads "Author - Title", the
  stamping path emits exactly those values, and the observed corpus
  (libgen.li's "[Series] Author - Title (year, publisher) - site" names,
  verified in the 2026-09-10 Redwall run) confirms the direction, so that
  convention stands. Calibre's own filename fallback guesses the opposite
  (probed on a metadata-less file: "Brian Jacques - Mossflower.pdf"
  imports as Title "Brian Jacques"). The decision is now recorded where
  the readers live: run.py states the convention, stamp_pdf's preview
  documents that it deliberately mirrors Calibre's opposite guess (that
  is what a preview of an unstamped import is for), and screen_duplicate
  names the screening gap metadata-less "Author - Title" files carry. A
  corpus regression test pins the direction.
- **`run phase1` seeds the manifest's `provenance` from the filename
  (the second Redwall box).** The field existed but was never populated,
  so phase 2's cc6 stamp fell back to a blanket "Anna's Archive"
  regardless of true source and phase 3 re-derived provenance from
  filenames every batch (observed 2026-09-08 and 2026-09-10). Phase 1
  now derives it from the same filename evidence the review already
  worked with, mapped onto the #source enum's vocabulary: the
  "-- Anna's Archive" trailer seeds Anna's Archive, libgen.li seeds
  Library Genesis, z-library.sk/1lib.sk naming seeds Other (the recorded
  practice of both runs, pending Brandon's Z-Library enum decision), and
  a name with no marker seeds nothing. The review step corrects the
  value exactly like the stamps, and phase 2 keeps stamping cc6 from the
  reviewed value. The HMAC seal now binds provenance alongside the
  stamps and lossy flags: a post-sign source swap fails every load until
  re-signing.
- **check_pdf.py classifies qpdf exit 3 by its documented contract.**
  qpdf writes its warnings (and the "operation succeeded with warnings"
  summary) to stderr, so the old stdout marker gate never matched and
  every warning-only file was recorded as `errors` in the battery
  report, the CLI summary, and the phase-1 manifest; the Redwall run
  filed two benign PDFs (unknown-token tolerance; linearization /E +
  hint-table drift) as structural damage. The class now reads the exit
  code alone (0 clean, 3 warnings, 2 errors) and a warning finding
  carries the first warning line as triage evidence. Re-triage confirmed
  both warning kinds benign; the Multics PDF re-checks clean today
  because the phase-1 stamp rewrite healed its linearization drift.
- The parser-disagreement box (:902) and the Redwall run's two (the
  provenance field, the qpdf exit-3 class) are closed; the
  `--audit` promotion of `audit_conversion_overrides` is the one box
  still open, landing next. Suite: 373 → 382 tests.

# 3.34.0 (2026-09-10)

### Batch C: the read surface, the tests, and the docs (Phase 18 closes)

- **The TUI respects the saved library.** `_resolve_db_for_tui` consulted
  a hard-coded default list that started with a CWD-relative
  `metadata.db` and never read the saved config, so launching the TUI
  from any directory with a stray `metadata.db` overwrote the shared
  config and the next CLI run read the wrong library. The saved path
  wins whenever it exists; discovery binds only when nothing is saved.
- **Failures exit like failures.** A bad `--search` expression exits 1
  (matching `--exportlt --search`, which always did); an unknown `--wing`
  exits 2 instead of leaving a stale catalog file standing in for a
  fresh one; and exportlt's self-check verdict ("do not upload") reaches
  the exit code instead of dying behind an unconditional 0 (its raw-SQL
  half was already retired by the cquarry 1.17 `export_rows` adoption).
- **Read-mode papercuts.** `--export-annotations`/`--exportlt`/
  `--format-stats` join the mutually exclusive read-modes group
  (`--format-stats` had been declared in the write-verbs group;
  `--untagged` stays a `--book` modifier on purpose); negative `--recent`
  is refused with exit 2; a corrupt epoch renders raw instead of killing
  `--reading-progress`/`--book`; the TUI Entity Browser prints a readable
  refusal for an unknown kind instead of paging a traceback; plugin
  values ride along in json/csv/ai serialization instead of vanishing;
  and a directory export target that exists as a file is refused in
  prose.
- **The suite runs the tests, and the scripts run at all.**
  `run_tests.sh` executes the hermetic unittest suite before the
  real-library smoke (following the documented command used to deliver
  smoke-only coverage). New `tests/test_instruments.py` drives the actual
  companion scripts through the actual seam adapters, and immediately
  caught a genuine bug: `check_pdf.py` referenced `args.quiet` without
  declaring the flag, so the PDF/DJVU battery crashed on every
  invocation, invisible for exactly as long as its callers ignored exit
  codes and empty reports. The flag is declared. Suite hygiene: the
  mid-file `unittest.main()` guards that silently truncated direct runs
  moved to true EOF (`test_scripts.py` had 1028 lines after its guard),
  and `test_manifest.py`'s real-library path literal is synthetic.
- **Scripts housekeeping.** `fix_cq_lint.sh` (the sweep's only delete)
  is gone; `taxonomy.example.yaml` moved to `docs/` with the README
  pointer updated; `comments_census.py`'s `--json` help no longer claims
  a runner that never consumed it. Two deferrals carry dated notes in
  the roadmap: the six drifting `_SCHEMA` fixtures still want a shared
  builder, and `db_util`'s consolidation waits because the private
  `connect_ro` copies have genuinely drifted (reconcile needs `Row` rows
  and its own temp layout); the `audit_conversion_overrides` ->
  `--audit` promotion is now its own open box.
- **Docs truth.** The README troubleshooting line claiming saved searches
  "match nothing" is corrected (they evaluate, cquarry 1.1+); the search
  engine is named where it lives (`cquarry.search`, not a nonexistent
  local file) and the "zero dependencies" claim is replaced with the real
  dependency set; the six botched "minimal-dependency (uses tqdm)"
  artifacts are cleaned. The spec absorbs the seven shipped modes its
  table never listed (`--book`, `--entities`, `--reading-progress`,
  `--columns`, `--info`, `--exportlt`, `--format-stats`),
  `--set-pubdate`/`--clear-pubdate` join the verb list, and §5's closing
  sentence names all four writer scripts. The README grows a run-verbs
  prose section (the file-side consents: `--stamp`, `--apply-lossy`,
  `--quarantine`; `--bindery-report`; `--audience`) and companion script
  sections for the five tools that had none, while the full help dump is
  regenerated from the live parser (`--yes` gone, `--quarantine` in).
  Housekeeping: Phase 17's seven malformed double checkboxes normalized,
  the patchnotes H1 moved to the top of the file, the pre-3.14 `## vX.Y.Z`
  entry headings normalized to the dominant `# X.Y.Z` style, and the
  README test count made current.
- Phase 18's 26 boxes are now 25 closed and 1 open (the
  `audit_conversion_overrides` promotion, opened from the sweep's scripts
  verdict). Suite: 362 → 373 tests.

# 3.33.0 (2026-09-09)

### Batch B: the run verbs and the write path (Phase 18)

- **Phase 1 moves files only on true DRM and only with consent.**
  Quarantine used to run for any DRM verdict that was not clean, sweeping
  in audit_drm's BENIGN (font obfuscation) and N/A (DJVU): every DJVU in a
  batch was moved and a manual_repair decision recorded for a file with no
  DRM at all. The classification is now audit_drm's own problem set (DRM,
  plus ERROR, a scan that could not verify), and the move is gated behind
  a new `--quarantine` flag: without it the verdict and decision are
  recorded and the file stays. Quarantine also no longer moves onto
  basename collisions (numbered siblings instead), stamp backups live in
  a dated temp directory outside the tree (which makes `--stamp` actually
  work, since stamp_pdf refused the in-tree backup dir it was handed),
  stamp failures print a WARNING instead of passing silently, and a
  rerun can no longer sweep `_stamp_backups` or `_quarantine` as books.
- **Phase 2 keeps its accounts.** The resume record saves the moment the
  import batch commits, before the unguarded download segment, so a
  crash there no longer costs the imported ids. `--audience` with no flag
  stamps the documented default instead of the literal string 'None'.
  Backups are timestamped and taken through sqlite's backup API, so a
  second run keeps its own restore point and a hot journal cannot leave
  an inconsistent snapshot. The rollback message tells the truth (the
  batch rolled back; nothing was written). The dead `--yes` flag is gone,
  and phase 1's `--apply-lossy` is now actually wired to the bindery
  slice. add_book's orphaned directories on batch failure are closed
  upstream (cquarry 1.15's batch-scoped compensation), as is the
  byte-identity duplicate floor.
- **Phase 3 has the same rails as every other write path.** A
  closed-Calibre guard runs before the answer gates; the answer file may
  not name `#reading_status`/`status`/`date_read` (checked against the
  shared NON-NEGOTIABLES tuple before anything opens writable);
  bindery/reconcile trouble (their exit 2) always prints, lands in the
  batch record, and fails the verb instead of hiding behind a clean
  validator; and the download segment re-checks the Calibre guard,
  deferring to phase 3 rather than racing a library that opened after
  the commit.
- **Run-verb papercuts.** The PDF battery now covers the same recursive
  inventory everything else uses (not just the top level) and honors
  check_pdf's exit codes, with its report in a temp file; answer-file
  loading produces readable errors and warns on ids the manifest never
  imported instead of dropping them silently; a download timeout maps to
  failed, not ambiguous; quarantined files appear in `files[]` (the
  quarantined verdict is no longer writer-dead); the dead
  `_existing_book_ids` helper is deleted; and phase 2's `calibredb
  set_metadata` shell-out is replaced by `_apply_opf`, which applies a
  downloaded OPF through cquarry's write module in one batch (the
  no-calibredb constraint holds again).
- **The single-verb write path batches.** `run_write` wraps every action
  in `wdb.batch()`, so an interrupt mid-verb cannot commit a torn edit
  invisible to Calibre's OPF sync (cquarry 1.15's `__exit__` rollback is
  the upstream half of the same fix).
- **`--commit-per-book` does what it claims.** Each book is its own
  outermost transaction; a book whose verbs failed rolls back alone, its
  entries read `rolled_back`/`book_committed: false`, and the pass
  continues. Partial rollbacks are reported as such; exit 0 only when
  every book committed.
- **Empty-string flag values are refused arguments (exit 2).**
  `--batch-set-title ""` used to vanish through the truthiness gates
  while `--batch-set-column audience ""` was collected and cquarry treats
  '' as a clear, wiping the column on every targeted book with rc 0.
  Both are refused now, and `_has_verbs` counts value-bearing flags by
  presence so the refusal message is what the user sees.
- **The banned-columns refusal is a shared chokepoint.**
  `#reading_status`/`status`/`date_read` were refused at set mode's door
  and open at the other two (single-book `--set-column`/`--clear-column`,
  the TUI). The refusal now lives in the writeops action builders
  (`writeops.FORBIDDEN_COLUMNS`, one tuple for every door), raising the
  argument-level exit 2; cquarry 1.17 deferred the policy upstream, so
  the frontend owns it.
- **Set/write papercuts.** `--batch-set-cover maybe` exits 2 instead of
  tracebacking; the `--batch-clear-rating` manifest gate validates the
  file with the repo's own manifest module (a plain id file no longer
  unlocks a bulk rating clear); failure detail survives `--quiet` on
  stderr; the `--remove-book` dry run is a read-only connection, never
  WritableCalibreDB; set-write backups are timestamped;
  `parse_book_id` rejects int()'s `'5_0'`; the dry-run JSON carries the
  resolved ids; and the `--backup-dir` usage check precedes the pgrep
  probe.
- **Skill sync (same release):** the phase-3-import skill's
  `--batch-clear-rating` line names the sealed-manifest gate; the
  phase-1-import skill names `--quarantine` among the file-side
  consents. Suite: 330 → 362 tests.

# 3.32.0 (2026-09-09)

### The four P0s from the deep-dive backlog (Phase 18, batch A)

- **The phase-1 seams work on real input.** `run phase1` crashed on any
  non-empty directory: the duplicate screen's JSON report is a bare list of
  per-file records and the runner read it as a dict, and the same
  comprehension would have flagged every screened file as a duplicate (only
  records with library or within-batch hits count now; an unparseable report
  is a hard error instead of a silent pass). The screener is handed exactly
  the files its own extension set covers, so a djvu-only tree is a clean
  screen rather than the script's exit-2 setup error. The bindery seam now
  passes the `--json FILE` argument bindery always required and reads the
  report back from the file; bindery's exit contract (2 = trouble found, the
  report is still written; 1 = invocation problem, no report) replaces the
  raise-on-2 that fired on exactly the case phase 1 exists to surface, and a
  missing report names a stale entry point instead of sailing on. The seam
  tests pin the instruments' real payload shapes, including one run against
  the actual screen_duplicate.py.
- **The manifest signature is a real seal.** `sign()` used to set a bare
  `"signed": true` in the same editable JSON, and a manifest whose rejected
  file was listed as approved passed phase 2 (proven end to end by the
  sweep). Signing now seals the approved set, the per-file stamps and lossy
  flags, and the decisions list with HMAC-SHA256 over canonical JSON; every
  load of a signed manifest recomputes it and refuses a mismatch with a
  re-sign hint. The seal is tamper-evidence, not secret authentication (the
  key is a schema constant); the honest re-sign path is the new
  `cquarry run sign --manifest FILE` verb, which checks structure but not
  the stale seal so deliberate edits can be re-approved. `approve()` refuses
  to list a file whose verdict is not `approved_for_import`, and validate()
  flags any list/verdict disagreement it sees, so the forged-approval attack
  is caught twice. Phase 2's own appends re-seal on save, keeping the
  retained manifest verifiable for phase 3. Manifests signed before this
  release must be re-signed (none exist outside tests: the verbs failed on
  real input until now).
- **A read mode can no longer overwrite metadata.db.** No output writer
  compared its path to the database path: `--export --output
  <library>/metadata.db` replaced a fixture database with a JSON report,
  exit 0. New `cquarry_cli/output.py` is the shared last mile for every
  read-mode file output (`--export`, `--search --output`, `--catalog`,
  `--audit`, `--export-annotations`, `--exportlt`): the database and its
  sqlite sidecars are refused before anything opens, the directory
  exporters also refuse the library root itself (their stale-file sweep
  would write and delete inside the library), every file stages through a
  temp copy replaced into place only on clean close, and the refusal exits
  2 as an argument error.
- **The TUI survives a malformed database.** CalibreDB was constructed
  outside every exception boundary in the menu loop, so a corrupt or
  foreign sqlite file at the chosen path ended the session in a raw
  traceback, and Change Database validated only the filename suffix. The
  loop now probe-opens the database every iteration; a failure prints a
  prose notice and drops into the re-prompt, Change Database refuses a
  path that does not open and keeps the configured database, and a
  sqlite3.Error raised mid-session degrades the same way.
- **Skill sync (same release):** the phase-1-import skill's known-defect
  paragraph is retired (the seams work as of this release; the
  scripts-tree caveat for wheel installs stays) and its sign instruction
  now names `cquarry run sign` with the seal semantics. The
  phase-3-import skill's manifest references were swept; none went stale.
- Suite: 298 → 330 tests.

# 3.31.0 (2026-09-09)

### Cascade: cquarry 1.17 adoption

- **The LibraryThing exporter runs on `export_rows()`.** `build_rows`
  retired its hand-rolled correlated-subquery SQL for cquarry 1.17's flat
  row provider (cquarry 1.16's native custom-column lists underneath);
  same columns, same author_sort/title order, same sentinel and empty
  shaping, so the CSV stays byte-identical for the same library state.
- **Native-list display.** With cquarry 1.16, multi-valued custom columns
  read back as native lists; the csv/ai export writers and the catalog
  renderer re-join them with the historical comma form so output shape is
  unchanged (JSON keeps the native list).
- **cquarry floor moves to >=1.17.0** (the promoted APIs this release
  adopts).
- **Test fixture fidelity:** the phase-2 fixture's `#source` column now
  mirrors the real library (enumeration, normalized storage, the real
  enum values) instead of a text+direct shape no real Calibre schema
  creates -- cquarry 1.15's datatype dispatch refuses that shape, and the
  multi-file import test payloads are now distinct so add_book's
  byte-identity floor is exercised honestly.

# 3.30.0 (2026-09-06)

### Phase 17 closes: `run phase1/phase2/phase3` and the acquisition manifest

- **The manifest (`acquisition-manifest/1`).** One JSON per batch in the
  library-local `.claude/manifests/`, RETAINED as the durable
  machine-readable record (the prose `.claude/project_*.md` files stay the
  human summary). Per-file verdicts, checks, lossy flags, filename-derived
  stamps, provenance, import outcomes, `decisions_needed` (fixed taxonomy),
  and `approved_for_import`. The six 2026-09-06 decisions are structural:
  provenance stamps `#source`, `#audience` is unconditional `Brandon`
  (no per-file column), a signed report is standing consent for the listed
  lossy repairs, refused duplicates and download failures are decisions
  while the batch continues, and phase 2 is non-interactive.
- **`cquarry run phase1 DIR`** vets a downloads directory into a manifest:
  duplicate screening and the DRM scan drive the companion scripts, the
  PDF/DJVU battery rides the new `scripts/check_pdf.py`, bindery's phase-1
  EPUB slice runs read-only (`--bindery-report` captures its JSON), and
  `--stamp` / `--apply-lossy` are the file-side consents. Read-only against
  `metadata.db`; DRM-locked files quarantine; clean files approve.
- **`cquarry run phase2 --manifest FILE`** imports the signed manifest.
  Guards first (signed; no blocking decisions; Calibre closed; mandatory
  `--backup-dir` outside the library), then ONE `batch()`: `add_book` from
  the manifest stamps (cquarry 1.14), the pathway reset (clear tags +
  rating) scoped to the imported ids, `#source` and `#audience` stamped.
  Metadata downloads run after the commit via `fetch-ebook-metadata` +
  `calibredb set_metadata`; failures and ambiguities become decisions, and
  a post-download author clobber watch records what the download changed.
  Resumable: imported ids are written back and skipped on re-run.
- **`cquarry run phase3 --manifest FILE`** curates the imports: the batch
  set is manifest ids crossed with `find_untagged`, dossiers come from
  `--book --format json`, and the decision gates (tags by precedent,
  description rewrite, field fixes) run as TTY prompts or from an
  `--answer-file` in ONE `batch()`. Then `bindery run phase3` and
  `reconcile_file_metadata.py --apply --repair-pdf` drive, the validator
  re-runs (exit 1 unless clean), and the prose batch record lands beside
  the manifest.
- **`--book --format json`** emits `get_book_dossier` dicts verbatim as a
  JSON array (raw comments included) - phase 3's structured input.
- **`scripts/comments_census.py`** stands up the phase-3 skill's inline
  three-liner: a read-only census of the mechanical description defects
  (double hyphens, spaced-hyphen dashes, markdown bold, tag debris, body
  shape, soft hyphens, zero-width characters, mojibake, lost ligatures,
  exact-duplicate bodies) with `--id` scoping and a `--json` report.
- **Skill sync + the pathway amendment.** The library `CLAUDE.md` carries
  the 2026-09-06 amendment (phase 2 tool-driven, sign-off = the signed
  manifest, the ratings ban as an anti-library-wide-predicate rule); the
  phase-1 skill names `run phase1` (its manual commands stay the
  appendix), the phase-3 skill names `run phase3` and the set forms.
- Suite 280 -> 294.

# 3.29.0 (2026-09-06)

### Phase 16: set-oriented write verbs, one target set at a time

- **One target set, many `--batch-*` verbs, one transaction.** The write
  side catches up with Phase 15's batch-shaped read side: exactly one
  target source per invocation (`--ids 1,2,3`, `--from-search 'EXPR'`
  resolved read-only through the search engine, `--from-untagged` reusing
  `find_untagged`, or `--from-manifest FILE` with ids one per line or
  comma-separated) feeds id-less verbs: add/remove/clear tags, clear
  rating, set/clear column, add-column-value (append for multi-valued
  columns, via cquarry 1.13's `add_custom_column_values`), set/clear
  pubdate, set title/authors/publisher/languages/series
  (+`--series-index`), set/clear identifier, set cover, remove format.
  Hand-supplied ids are validated read-only before anything opens
  writable: unknown ids are reported and the run aborts (exit 2).
  Deletion has no set form: `--remove-book` stays per-book.
- **Dry-run by default.** A set write prints the verbatim target, the
  resolved id count and list, and a per-verb preview; nothing opens
  `WritableCalibreDB` without `--apply`. Apply demands a closed Calibre
  (the anchored `pgrep ^calibre` guard, the `fetch_library_codes.py`
  precedent) and a mandatory `--backup-dir` outside the library directory
  (the `stamp_pdf.py` precedent), then commits the whole pass as ONE
  `batch()` transaction: any failure rolls everything back.
  `--commit-per-book` is the documented non-default escape hatch for very
  large sets.
- **The rating carve-out is mechanically encoded.** The library
  NON-NEGOTIABLES ban bulk rating edits, so `--batch-clear-rating` is
  accepted ONLY with `--from-manifest` (the manifest proves which ids
  that run imported); `--ids`, `--from-search`, and `--from-untagged` are
  refused with exit 2. The column verbs refuse `#reading_status`,
  `status`, and `date_read` by label (case-insensitive), belt-and-braces
  on the absolute ban.
- **Honest reporting.** The write path's action builders now carry
  cquarry's `changed` returns, so multi-verb summaries report
  `applied:` / `already-so:` per verb instead of a blanket `ok:` (the
  all-or-nothing rollback contract is untouched). Set mode reports
  per-verb applied/already-so/failed counts plus the per-id failure list
  on stderr, and `--format json` emits `{target, verbs, results[{id,
  verb, status, detail}], committed, dry_run}`; a failed row rolls the
  pass back and reports `committed: false` (exit 1). Exit 0 committed or
  dry-run, 1 failures or lock, 2 usage.
- **`--set-rating ID 0` now clears (behavior change).** It used to write
  a phantom 0-rating row that reads as unrated everywhere while
  polluting the ratings table; 0 now routes through the true clear
  (`set_rating(id, None)`: link deleted, orphan pruned), matching
  Calibre's own 0-stars semantics. This amends Phase 16's
  no-single-verb-change non-goal for exactly this one case, Brandon's
  call (2026-09-06); the other three open questions (flag naming,
  manifest-only carve-out, `--backup-dir`) landed as specced.
- **Skill sync.** The `phase-3-import` skill names the set forms where it
  taught per-id CLI loops, with the rating carve-out called out so
  rating changes there stay per-book.
- Suite 225 → 257.

# 3.28.0 (2026-09-06)

### `--genre-depth N`: descend the genre hierarchy

- **Second-level genres (and beyond) in the breakdown.**
  `--analytics genres` now takes `--genre-depth N` (default 1, the
  previous root-only shape). Depth 2 renders each root's children
  indented beneath it, labeled by their last path segment (`SciFi`
  under `Fic`, not the full `Fic.SciFi` path); deeper flags go deeper.
  No cquarry change was needed: `genre_distribution()` already returns
  every node of the hierarchy tree-ordered, so this is renderer slicing
  only.
- **Every level stays a share of the whole library.** A child's
  percentage is its fraction of all books, not of its parent, so
  children need not sum to their parent (a book with both `Fic.Fantasy`
  and `Fic.SciFi` counts once toward each). The TUI's Genre Breakdown
  entry prompts for the depth. `--genre-depth` below 1 is a usage error
  (exit 2).
- Suite 216 → 219.

# 3.27.0 (2026-09-06)

### `--analytics genres`: every genre's share of the library

- **Genre breakdown by percentage.** `--analytics genres` renders
  cquarry 1.12's new `genre_distribution()`: every top-level genre (the
  root of the dot-path tag hierarchy) as a share of the whole library,
  biggest first, with a bar per genre. A book counts once per genre even
  when several of its tags share an ancestor; a book tagged into two
  roots lands in both, so the shares are honest fractions of the library
  and can sum over 100% (the output says so). Untagged books get their
  own row when present. The deeper levels of the hierarchy stay where
  they belong: `--analytics tags` remains the taxonomy tree.
- **TUI menu.** The Analytics section gains a "Genre Breakdown" entry
  (between Tag Tree and Wing Overlap) backed by the same renderer through
  the pager. Shares and ordering are cquarry's math; percentages, bars,
  and the caveat are this repo's formatting, per the frontend-only split.
- Suite 213 → 216.

# 3.26.0 (2026-09-02)

### Phase 15 closes: batch dossiers, the clear verb, and the fetch script's single-pass rewrite

- **`--book` batch forms.** `--book` takes a comma-separated id list
  (`--book 8884,8885,8886`) and composes the dossier renderer in a loop; a
  bare `--book --untagged` (no ids) selects every untagged book through
  cquarry's `find_untagged()`, the phase-3 curation entry state, which used
  to mean a hand-rolled `get_book()` loop per batch. An unknown id inside a
  list renders the books that exist and exits 1, matching the single-id
  behavior; conflicting or empty forms are usage errors (exit 2).
- **`--show-custom` speaks both names.** cquarry 1.9's dual resolution flows
  straight through `load_custom_column`, so `--show-custom` now accepts the
  display name (`Status`), the bare label, or the `#label`
  (`#reading_status`); the docs' old "asymmetry" warnings are rewritten. No
  code change was needed beyond the cquarry bump; the flag routed through
  `load_custom_column` all along.
- **`--clear-identifier BOOK_ID TYPE`** existed since 3.19.0 but reached the
  deletion as `set_identifier(..., "")`; it now calls cquarry 1.9's explicit
  `clear_identifier()` (same observable behavior, honest naming).
- **`fetch_library_codes.py` gains `--all-codes` and a misses worklist, and
  its write path moves inside the sanctioned one.**
  - LCC and DDC arrive in the same SRU response, so `--all-codes` stores both
    in ONE pass and selects every book missing either code; the old flow
    (an LCC `--apply`, then `--apply --write-ddc` behind it) created exactly
    the concurrent-writer contention that bit the 2026-09-02 import.
  - Bug fix riding along: the DDC write was nested inside the LCC-hit branch,
    so a book the catalogue has DDC but no LCC for was silently dropped even
    under `--write-ddc`. The writes are now independent.
  - The writer is no longer a raw `INSERT OR REPLACE`: it goes through
    `cquarry.write.WritableCalibreDB.set_identifier` in one `batch()`
    transaction, so touched books land in `metadata_dirtied` (Calibre
    regenerates their sidecar .opfs) and `last_modified` moves; neither
    happened before. Retry/backoff over `database is locked` rides on top of
    the module's 30s busy timeout; identical values are honest no-ops, so a
    `--refresh` re-run reports the real change count.
  - Every book ending the pass with no LCC is written to a misses worklist
    (`--misses-file`, default `fetch_library_codes_misses.txt`) as
    `id<TAB>isbn<TAB>ddc<TAB>title`. The manual-research pass starts from a
    file instead of terminal scrollback (2026-08-27: three misses tracked by
    hand). The worklist is a report artifact and is written in dry runs too.
- **Version/docs re-sync.** This roadmap's header catches up (was "as of
  v3.23.1"); README, spec's companion table, and CLAUDE.md carry the new
  surface. Phase 15 is fully ticked; the phase-3 skill names the batch forms
  and the one-pass fetch invocation.
- Tests: 201 → 213 (batch/untagged forms and exit codes, `--show-custom`'s
  both-forms catalog render, `--all-codes` selection semantics, the misses
  worklist, and `write_identifiers`' change-counting, dirtied queueing, and
  wait-out-a-concurrent-writer behavior).

# 3.25.0 (2026-08-30)

- **Feature**: `scripts/screen_duplicate.py`, the phase-1 duplicate screen as a tool. Reads each download's embedded title/authors/ISBN with `ebook-meta` (filenames are display hints only; they lie), matches exact ISBN first, then normalized title + first author over cquarry's tight `=` search with Python-side normalization (accent/case fold, leading-article strip, subtitle/edition scrub; "Capital: Volume I" screens against "Capital: A Critique of Political Economy"), and screens within the batch too. Prints the comparison columns (existing id/title/authors/formats/size/pages) the skill says to report before judging keep/upgrade/re-source; `--format json` for the batch report; report-only, exit 0/1/2.
- **Feature**: `scripts/stamp_pdf.py`, the phase-1 pre-stamp as a tool. Fixed exiftool field set (Title/XMP-dc:Title, Author/XMP-dc:Creator, XMP-dc:Publisher, ISBN via `-Keywords=isbn:...`, never `-XMP-dc:Identifier`, which Calibre maps to a bogus doi); multi-`--author` joins with " & " (documented opposite of `--set-authors`' `;`); dry-run by default with the filename-derivation preview beside the requested stamp; `--apply` requires `--backup-dir`, refused if it resolves inside any target's directory (a backup beside the file gets imported); verifies with `ebook-meta` and prints STAMP_FAILED on read-back disagreement instead of re-fighting a stubborn XMP store. Mechanics only: value choice stays the agent's research step (stated in the docstring).
- **Docs**: spec §5's companion table gained both scripts; README gained a companion-scripts section; the phase-1 skill names both tools in its duplicate-screen and pre-stamp steps.
- **Dependency**: Requires the latest cquarry (1.8.x).

# 3.24.0 (2026-08-30)
- **Upgrade**: `--book` renders over cquarry 1.8's `get_book_dossier()`: the composed deep fetch lives in the library now, and the dossier gains a publication date in the facts line (`published YYYY-MM-DD`, skipped while the `0101` undefined-date sentinel stands). Output is otherwise byte-identical to 3.23.x.
- **Upgrade**: `--audit`'s per-book predicates (untagged, unrated, authorless, formatless, deprecated-format-only, coverless, missing cover file, low-res cover) are `cquarry.integrity` calls, one shared definition of "incomplete" across the ecosystem. Verified byte-identical CSV against 3.23.1 on the real library (7,641 rows). Duplicate grouping stays inline on purpose: the CSV joins ids in scan order and `find_duplicate_books()` sorts numerically.
- **Upgrade**: `--analytics` and `--stats` render over `cquarry.analytics` (`author_stats`, `addition_timeline`, `rating_distribution`, and `--analytics overlap` over `vl_overlap`, unparseable wings still skipped); output verified identical on the real library for every subcommand. `author_stats` gained an additive `rated_count` key so the "(N rated)" rendering survives the move.
- **Upgrade**: The LibraryThing exporter and `scripts/audit_isbns.py` use `cquarry.helpers`' ISBN family (`isbn_normalize` / `isbn_check_digit_is_valid` / `to_isbn13`) instead of two divergent local copies. The exporter maps `None` back to `""` so its CSV stays byte-identical; `audit_isbns.py` now reports `null` for a stored identifier that is not a 10/13-digit number (the old copy passed normalized junk through; junk matched nothing anyway). Requires cquarry 1.8.
- **Docs**: README's `--book` row notes the publication date; CLAUDE.md records the rendering-over-cquarry-modules contract.

# 3.23.1 (2026-08-30)
- **Fix**: `scripts/fetch_library_codes.py`'s "Calibre is running" guard now matches every Calibre process NAME (anchored `pgrep ^calibre`: the GUI, `calibre-debug`, and the `calibre-parallel` job workers, whose comm truncates to `calibre-paralle` and could never match the old exact-name `-x "calibre"`). The probe still never reads command lines, so a concurrent Bindery sweep mentioning "Calibre Library" in its args cannot trip it. The 2026-08-27 "args false-positive" record was a misdiagnosis (name-only matching has been in place since 2026-08-09); the real defect was the missed `calibre-parallel` workers. Verified live against a running Calibre with four workers.
- **Chore**: `scripts/fetch_library_codes.py.bak` and the orphaned `audit_epub*.pyc` removed (flagged as litter by the repo's own cleanup standard).
- **Upgrade**: `tests/test_version.py` now also pins the newest `patchnotes.md` heading to `cquarry_cli.VERSION`, catching the patchnotes-vs-code desync class by CI instead of by eye.
- **Docs**: spec header (3.15.0) and roadmap header (v3.12.0) current; spec §5's companion table gained the missing `audit_conversion_overrides.py` row; spec/CLAUDE.md cquarry floors moved to the real 1.7; README's "completed software / no new features" note rewritten (it contradicted the roadmap's open phases).
- **Dependency**: Requires the latest cquarry (1.7.x).

# 3.23.0 (2026-08-28)
- **Feature**: `--set-pubdate BOOK_ID DATE` and `--clear-pubdate BOOK_ID`: publication-date writes through cquarry 1.7's `set_pubdate`, which stores Calibre's exact TEXT convention (`'YYYY-MM-DD 00:00:00+00:00'`, naive input taken as UTC) and clears via the `0101-01-01` undefined-date sentinel. No-op honest: re-setting the same instant doesn't bump `last_modified` or queue OPF resync. The TUI *Edit Book* menu gains the matching *Set Pubdate* / *Clear Pubdate* pair. Retires the raw-SQL pubdate workaround that cost 8 linter errors on 2026-08-27.
- **Upgrade**: Multi-verb batch mode, on top of cquarry 1.7's `batch()` transaction context: several write flags in one invocation (`cquarry --set-title 42 "New" --set-pubdate 42 1991-10-01 --add-tag 42 Curated`) now run in ONE `WritableCalibreDB` inside one `batch()` transaction: all-or-nothing (a failure anywhere rolls back every verb, `metadata_dirtied` included), committed exactly once, with a per-verb `ok:` summary printed after the commit. Repeated `--add-tag`/`--remove-tag` flags join the same transaction instead of opening one per flag. `--remove-book` refuses batch combinations (exit 2). Single-verb invocations behave exactly as before.
- **Upgrade**: `writeops.py` internals: each verb's mutation now lives in an `action_*` builder so the CLI dispatcher and the TUI executors share one implementation; argument validation (ids, rating range, cover yes/no, format size) happens up front for the whole invocation before the database opens.
- **Upgrade**: Requires the latest cquarry (1.7.x).

# 3.22.0 (2026-08-28)
- **Upgrade**: The TUI now delegates to vir-tui 2.2.0's Phase-3 primitives: `interactive_session()` owns the curses session lifecycle (open, degrade-to-text, close, KeyboardInterrupt → exit 130), `prompt_float()` replaces the hand-rolled rating loop (blank now means 0/clear rather than cancel), `prompt_path()` powers the first-run and change-database flows (existence loop with a notice built in; the change-database cancel path keeps the "database unchanged" behavior), `confirm(danger=True)` gates the Remove Book flow, and report footers use the public `out_note()`.
- **Chore**: Dropped the private `_USE_CURSES`/`_SCREEN` module globals in favor of vir-tui's public `text_mode()`.
- **Dependency**: `vir-tui` tracks `@main`; requires 2.2.0.

# 3.21.0 (2026-08-27)
- **Feature**: `--book BOOK_ID`: full single-book dossier composing cquarry's read APIs: identifiers, per-format files with catalogued sizes and on-disk paths (missing files flagged), cover resolution, comments rendered through `strip_html`, custom columns (via the search-engine `field()` hook), e-reader annotations, per-device reading positions, plugin data, and conversion overrides. Unknown ids exit 1 cleanly.
- **Feature**: `--entities {authors,series,publishers,tags,languages,ratings}`: cquarry's `get_entities()` listing with per-entity book counts and the sort/link secondary columns for authors/series/publishers (ratings render as stars).
- **Feature**: `--reading-progress`: every `last_read_positions` row across devices with progress-fraction bars, newest first.
- **Feature**: `--columns`: the custom-column schema (label, datatype, editability, normalized flag, enum values, composite templates) via `get_custom_columns()`.
- **Feature**: `--info`: library dossier: identity UUID, virtual libraries with their defining expressions, saved searches, `@Name` user categories, grouped search terms, news feeds, conversion overrides, `metadata_dirtied`/`annotations_dirtied` queue depth, and tag-browser layout state.
- **Feature**: Write-verb expansion completing cquarry ≥1.5's write module: `--add-tag` / `--remove-tag` (repeatable; orphaned entity rows pruned), `--set-identifier` / `--clear-identifier` (EAV upsert, empty VALUE deletes), `--set-series` + `--series-index` / `--clear-series` (clear nulls `books.series_index` and prunes), `--set-publisher` / `--clear-publisher`, `--set-languages` / `--clear-languages` (canonicalized through Calibre's language map), `--add-format` / `--remove-format` (metadata-only `data` rows), and `--set-cover` (has-cover flag). All funnel through the shared dispatcher: argument problems exit 2 before the DB opens, lock/validation errors exit 1.
- **Upgrade**: All write plumbing (previously inline in `cli.py`) moved to `cquarry_cli/writeops.py` so the TUI reuses the exact same executors; the TUI gains Display/Info entries, Annotations + LibraryThing exports, an *Edit Book* submenu covering every write verb, and a dry-run-first *Remove Book* flow.
- **Upgrade**: Dependency policy: cquarry (and vir-tui) now tracked explicitly at `@main`; the committed `uv.lock` (which pinned cquarry 1.0.0 at an old commit) is removed and gitignored so every `pip`/`uv`/CI install pulls the latest cquarry.
- **Upgrade**: Requires the latest cquarry (1.6.x).

# 3.20.0 (2026-08-26)
- **Upgrade**: `--search` inherits cquarry 1.6's `@Name:query` user-category location, Calibre's
  `get_user_category_matches` parity (exact member matching per member location, `@Name:.query`
  for subcategories, `false` inversion, upstream's `@...:` lexer word rule so spaced category
  names work). No flags needed; unknown `@Names` match nothing instead of degrading to an
  `all:` text sweep.
- **Upgrade**: Inherited v1.6 read-side completeness: `get_book()` rows are now
  shape-identical to `get_all_books()` rows (both carry `uuid`, `identifiers`, `size`),
  `languages` follow `books_languages_link.item_order` like Calibre, `get_entities()` gained a
  `ratings` kind, and `get_feeds()` / `get_annotations_dirtied_books()` /
  `get_tag_browser_counts()` (Calibre's own `tag_browser_*` sidebar rollups with `avg_rating`)
  are available for future verbs.
- **Upgrade**: Requires `cquarry>=1.6`.

# 3.19.0 (2026-08-26)
- **Feature**: Write-verb surface completed on cquarry ≥1.5's expanded module: `--set-authors ID "A; B"` (semicolon-separated; author_sort recomputed), `--set-rating ID STARS` (0–5), `--set-comments` / `--clear-comments`, `--set-column ID #LABEL VALUE` / `--clear-column` (layout auto-detected, enumerations validated against configured values, non-editable columns refused), and `--remove-book ID [--confirm-remove]` (dry-run by default printing title+formats; irreversible with the flag). All verbs queue OPF regeneration via `metadata_dirtied`.
- **Feature**: `--format-stats` prints per-format book counts and total bytes (`get_format_stats()`).
- **Upgrade**: All write verbs funnel through a shared `_run_write` dispatcher with uniform lock/validation error handling (exit 1) and argument validation (exit 2).
- **Upgrade**: Requires `cquarry>=1.5`.

# 3.18.0 (2026-08-26)
- **Feature**: `--show-author-details`: opt-in enrichment for `--catalog`, `--all-wings`, `--export`, and structured `--search` output. Catalog lines gain a `{sort; link}` segment and JSON/CSV exports gain `author_sorts`/`author_links` fields, sourced from cquarry ≥1.4's entity secondary columns (each author's true sort key and author-page URL).
- **Upgrade**: `--search` now resolves custom grouped-search terms (`GroupName:query`, from Calibre's `grouped_search_terms` preference, with upstream union/false-inversion semantics) and the new `annotations:` location (full-text over e-reader highlights), both inherited automatically via cquarry 1.4's engine; no flags needed.
- **Upgrade**: Requires `cquarry>=1.4`.

# 3.17.0 (2026-08-26)
- **Feature**: Page counts flow through exports: `--export` JSON gains a `pages` key per book, CSV a `pages` column, and the AI format a `<N>p` segment, sourced from Calibre's native `books_pages_link` table via cquarry ≥1.3.
- **Feature**: Library provenance stamping: text catalogs (`--catalog`, `--all-wings`) carry the library's identity UUID in their header line, and `--audit`'s summary names it, so any output can be traced back to its source library after moves/restores (cquarry `get_library_uuid()`).
- **Upgrade**: The audit's cover checks now resolve through cquarry's `get_cover_path()` (canonical `cover.jpg`/`cover.png` layout logic) instead of hand-built paths.
- **Upgrade**: Requires `cquarry>=1.3`.

# 3.16.0 (2026-08-26)
- **Feature**: First write flow: `--set-title BOOK_ID TITLE` renames a book through cquarry's separate `WritableCalibreDB` module (trigger-safe: registers Calibre's `title_sort`/`uuid4` SQL functions, refreshes the sort key, bumps `last_modified`). Every mutation also records the book id in Calibre's `metadata_dirtied` queue (requires cquarry 1.2), which is what upstream consumes to regenerate the book's sidecar `.opf` and re-push metadata to wireless readers on its next startup, so external edits finally propagate. Requires closing Calibre first; lock contention fails cleanly with exit code 1.
- **Feature**: `--audit` output now includes a "Pending OPF sync" section listing the books queued in `metadata_dirtied` (via cquarry's read-only `get_dirtied_books()`), so you can see exactly what Calibre will resync next time it starts. Absent when the queue is empty.
- **Upgrade**: Requires `cquarry>=1.2`.

# 3.15.0 (2026-08-25)
- **Feature**: New `--export-annotations` command dumps e-reader highlights, bookmarks, and notes as JSON (via cquarry's `annotations` reader), optionally scoped to one book with `--id <BOOK_ID>`.
- **Feature**: New `--plugin-data NAME` flag (works with `--catalog`, `--all-wings`, and `--search`) appends third-party plugin values, e.g. `goodreads_id` or `wordcount` from `books_plugin_data`, as `<name: value>` segments on each book line.
- **Upgrade**: Migrated every mode off the retired string-typed `get_all_books()` fields. `authors`, `tags`, `formats`, and `languages` are consumed as the native `list[str]` arrays cquarry 1.1+ exposes; author names containing literal commas no longer risk splitting.
- **Upgrade**: Requires `cquarry>=1.1`. Search gains saved-search interpolation (`--search 'search:"Name"'`), multi-valued count operators (`tags:#>2`), language canonicalization (`languages:English`), slash date separators, tristate boolean keywords (`checked`/`blank`/...), strict errors on unknown virtual libraries, and new `size:`/`pages:` locations, all available through the existing `--search` flag with no CLI changes.
- **Note**: `scripts/reconcile_file_metadata.py` already fetches per-book records without a full-library scan, so the roadmap's single-record fast path was satisfied by design; no change was needed.
- **Feature**: New `scripts/audit_conversion_overrides.py` lists books carrying manual conversion recipes, using cquarry’s extractor, which never unpickles the blobs.

# 3.14.1 (2026-08-24)
- **Fix**: Replaced hardcoded custom columns logic in `librarything.py` with dynamic ID resolution from the database schema.
- **Fix**: Restored functionality in `test_queries.sh` by targeting `cquarry_cli` instead of the extracted `cquarry` module.
- **Fix**: Migrated `spot_check.py` and `audit_isbns.py` to use `connect_ro()` with WAL/SHM fallback for safe read-only locking against active Calibre DBs.
- **Fix**: Corrected NULL title bug in `spot_check.py` by coalescing absent titles.
- **Fix**: Fixed logical gap check in `display.py` series output.
- **Fix**: Reordered argument validation in `export.py` to prevent 0-byte file truncations on invalid format flags.
- **Fix**: Removed `.title()` enforcement during duplication checks in `audit.py` to preserve original casing.

# 3.14.0 (2026-08-24)
- **Refactor**: Adapted to `vir-tui` v2.0.0 public API and decoupled menu fallbacks.
- **Fix**: The non-curses fallback text menu now functions properly for CalibreQuarry by passing custom `letter_keys` and `aliases` during initialization.

# 3.13.0 (2026-08-23)

### Changed
- **TUI Extraction (`vir-tui`):** Extracted the generic CLI formatting (`core.py`) and curses menu primitives (`tui.py`) into the `vir-tui` shared repository. CalibreQuarry now depends on `vir-tui` for all UI logic, ensuring perfect parity and centralized updates for all interactive prompts across the workspace.

# 3.12.0 (2026-08-23)

### Changed
- **Shared Library Extraction (`cquarry`):** Extracted the core Calibre database reading layer and search expression grammar into a new, standalone Python library (`cquarry`). CalibreQuarry now depends on this shared library for all data access and search resolution, ensuring 100% parity across all tools in the workspace (like Hermitage and Wings).
- **Project Renamed to `calibrequarry`:** To prevent pip namespace collisions with the newly extracted `cquarry` shared library, the CLI project has been formally renamed to `calibrequarry` in `pyproject.toml`, and its internal modules have been moved to `cquarry_cli`. The terminal command remains `cquarry`.


**UI Upgrade:** CLI scripts now feature rich output (ANSI formatting, `tqdm` progress bars, and a clear summary block). The project is no longer strictly stdlib-only and now depends on `tqdm`.

# 3.10.1 (2026-08-14)

### Fixes

**CI Configuration & Code Closures.** The GitHub Actions pipeline (`ruff check`) failed because of several B023 late-binding closures inside `tui.py` which were unnoticed by the global configuration. Fixed those closures and added a test (`test_version.py`) to prevent version drift between `pyproject.toml`, `config.py`, and `VERSION` files.

# 3.10.0 (2026-08-11)

### Features

**LibraryThing Export Integration.** Ported the standalone `export_librarything.py` script natively into `cquarry`. You can now use the `--exportlt` flag to generate LT-formatted CSVs directly. Crucially, this can be combined with `--search` to export only specific subsets of your library (e.g., `--search "date:>2026-08-05" --exportlt`), making targeted updates significantly easier. The export fully handles LibraryThing data quirks, such as folding ISBN-10 to ISBN-13, expanding translators into individual tags, clearing sentinel dates, and breaking output into manageable 500-book chunks split by "Read" vs "Unread" statuses.
# 3.9.2 (2026-08-09)

A bug, maintenance and improvement sweep across the package and all seven companion scripts. Eight fixes, three additions, four cleanups, every one pinned by a regression test. The suite grows from 243 to 273 tests.

### Fixes

**Every database opener built its `file:` URI by raw interpolation.** `?` and `#` are URI syntax, so a library at `Books #2/metadata.db` resolved to a different path entirely and failed with the thoroughly unhelpful "no such table: books". This affected `db.py` and six of the seven scripts; `fetch_library_codes.py` already percent-encoded its path, which is the form the rest have adopted via a shared `db_uri_ro` helper. The package's helper is in `helpers.py`; the standalone scripts each carry their own copy, as they carry everything else.

**`--tag` scoping in `audit_isbns.py` and `fetch_library_codes.py` matched one arbitrary tag per book.** Both pulled a single tag through a `LIMIT 1` subquery with no `ORDER BY`, so a book carrying two tags was filtered on whichever one SQLite happened to return: a book tagged both `Fic.Fantasy` and `NonFic.Tech` was invisible to `--tag NonFic.Tech` roughly half the time, and `fetch_library_codes.py`'s per-branch hit-rate report was attributing books to a branch at random. Scoping now considers every tag, and a book is reported under a tag the filter actually selected on. **This is latent on the reference library**, where all 7,439 books carry exactly one tag; it was found by reading the query, reproduced with a two-tag fixture, and fixed as insurance rather than to change any result observed so far.

**`compress_pdf.py --out-dir` pointed at the PDF's own directory destroyed the original.** The output lands at `out_dir/<same name>`, which in that case *is* the source path, so the mode documented as leaving the original untouched moved the compressed temp over it, left no `.pre-compress.pdf` rollback, and then printed "Original untouched at:" followed by the path of the file it had just replaced. It is now refused (exit 2), with the comparison resolving both sides so a symlinked directory cannot slip past.

**`write_all_wings` silently overwrote colliding wing catalogs.** Sanitizing a wing name to a filename is lossy: "Tabletop: RPG" and "Tabletop RPG" both reduce to `Tabletop_RPG`, and a punctuation-only name reduces to nothing, yielding `_Library.txt`. One wing's catalog replaced another's with no warning, leaving a file that claimed to be a wing it was not. Names are now de-duplicated with a numeric suffix, and a name that sanitizes away gets a positional fallback.

**`write_catalog` could not write into a directory that did not exist yet.** `run_audit` and `run_export` both create the parent first; `write_catalog` opened directly, so `--catalog --output reports/catalog.txt` exited 1 on a `FileNotFoundError`. It now matches its siblings.

**`spot_check.py --review` crashed on an empty sample.** With no books selected (`--n 0`, or a `--limit` that selects nothing) no chunk files were written, and the closing instructions indexed `written[0]`. It now reports an empty sample.

**`audit_drm.py` and `audit_epub.py` had no locked-database fallback.** The package, `validate_metadata.py` and `reconcile_file_metadata.py` all read from a temporary snapshot when Calibre holds the lock; these two let the `OperationalError` escape as a traceback, so a library-mode run while Calibre was open simply crashed. Both now degrade the same way, pinned by tests that take a real `BEGIN EXCLUSIVE` lock rather than faking the error.

**Two writers used the locale's encoding instead of UTF-8.** `spot_check.py`'s report and bundle, and `audit_drm.py`'s CSV, were the only file writes in the repository without an explicit `encoding=`; a title outside the locale's character set raises `UnicodeEncodeError` partway through a long run. Reachable only under a genuinely non-UTF-8 locale (`en_US.ISO-8859-1` and the like) rather than the far commoner `LANG=C`, which auto-enables Python's UTF-8 mode: this is consistency with the rest of the repository more than a crash anyone was hitting.

### Additions

**`--audit` reports `cover_file_missing`.** A book whose database row says `has_cover` but whose cover file is gone from disk was silently clean: the audit flagged a missing cover record and a low-resolution cover, but not the case where the two sources of truth disagree. Every cover consumer hits that, Calibre's own grid included.

**The curses prompt accepts non-ASCII input.** It read one byte at a time and discarded anything outside 32-126, so `Brontë` could not be typed into a search query or an output path. It now reads whole characters (`get_wch`), which for a library full of translated fiction is the difference between the TUI being usable for search and not.

**Every external tool call is bounded by a timeout.** `spot_check.py` (exiftool, djvused), `reconcile_file_metadata.py` (calibredb, exiftool, qpdf, djvused, pgrep), `fetch_library_codes.py` (pgrep) and `compress_pdf.py`'s inspection probes previously had none, so a single wedged tool on a single damaged file hung a whole-library run with no indication of which book it stopped on. Each failure path is handled rather than merely raised: a hung reader flags that book and the run continues. **Ghostscript itself is deliberately left unbounded** in `compress_pdf.py`, because a legitimate 1 GB sourcebook takes many minutes and killing that mid-convert would be the wrong answer.

### Maintenance

`audit_epub.py` extracted each book's rendered text twice under `all`: `emptytext` built it per spine document and `ocr` rebuilt the same string, which is the expensive half of a pass whose entire purpose is touching each EPUB once. It is now computed once per book and shared. Two stale documentation references to `validate_library.py`, a script that is not in this repository, now point at `validate_metadata.py`; `audit_epub.py`'s usage line said "all three audits" when there have been four since v3.6.0. `audit_drm.py` imported `sqlite3` inside a function while importing everything else at module scope, and `stats.py` carried a conditional whose two branches computed the same value.

# 3.9.1 (2026-08-08)

`audit_isbns.py` counted any labelled ISBN as the book's own. Books quote other books' ISBNs constantly, and one citation is indistinguishable from a self-identification if you only count numbers, so a handful of famous false accusations followed: *The Atrocity Archives* names *The New Hacker's Dictionary*'s ISBN in a glossary entry, *Metamagical Themas* lists one among Hofstadter's self-referential joke titles, and *C++ Primer Plus* advertises six other Sams books in its back matter.

The fix is to require corroboration rather than to enumerate the ways a citation can look. A copyright page never carries a bare number: it sits beside a copyright line, a rights reservation, a binding, a printing statement, or a CIP block. A citation carries none of that, so an ISBN now counts as the book's own only when such a marker appears within 260 characters.

**Applying that symmetrically was itself a bug, caught by measuring before committing.** The first version demanded self-identification in both directions and cost **639 confirmations** across a real library while removing only 25 false findings. The two directions need different evidence: a book printing the *same* number the catalogue holds is conclusive whatever the surrounding prose says, because a citation coinciding with your own stored value does not happen. Only a *different* number needs to have been claimed. Restricting the test to the negative direction gives 46 fewer false findings with confirmations slightly *up* (2,974 to 2,979).

Both directions are now pinned by tests carrying the real passages. 243 tests.

# 3.9.0 (2026-08-08)

A new companion script, `audit_isbns.py`, and the first new capability since the v3.8 sweep. It answers a question nothing else in the Calibre ecosystem asks: does the ISBN stored against a book actually identify that book? Calibre downloads metadata but never re-examines what it stored, so a wrong ISBN stays invisible, and an ISBN is what other systems key on when you hand them a catalogue.

The motivating evidence: a four-source sweep of a 6,786-ISBN library that was already validator-clean found 51 identifiers pointing at a different book. The dominant shape is a **same-publisher sibling**, which is why the defect survives every existing check: the number is well-formed, the checksum passes, and only the book it names is wrong. *Programming Clojure* carried *tmux 2*'s ISBN, *Spelunky* carried *Super Mario Bros. 3*'s, and *A Book on C* carried `9782147483649`, the 2147483649 integer-overflow constant dressed as an ISBN.

This release ships the offline half: verification against the ISBN each book prints on its own copyright page. That is the best authority available for exactly the books no bibliographic database has heard of (small-press RPGs, indie ebooks, print-on-demand reprints), and it needs no network, no credentials, and no new dependencies.

**It reads body text only, never embedded metadata.** `reconcile_file_metadata.py` writes the database's values into those metadata blocks, so comparing against them would be comparing the database with itself and would cheerfully confirm every error the tool exists to find. A test pins this: an OPF carrying a matching identifier must not produce a confirmation.

Not crying wolf is most of the work. Three benign things resemble a mismatch and are classified apart. A **bibliography** prints other books' ISBNs (*The Art of UNIX Programming* prints 49), so above `--max-printed` distinct numbers a file is read as a citing work. A **bundle or series volume** legitimately prints several ISBNs, reported `AMBIGUOUS` for a human to resolve rather than guessed at. A **format variant** (print versus ebook) differs only in its final digits, so a printed number sharing the stored one's registrant prefix is reported `VARIANT` rather than `MISMATCH`; a genuinely wrong ISBN almost always comes from a different publisher block entirely.

There is deliberately **no `--apply`**, and there will not be one. Single-source verdicts proved wrong often enough during the motivating sweep that an auto-fixer would have "corrected" *Curse of Strahd*, *Cold Mountain*, *Kitchen* and *The Master and Margarita*, every one of which was already right.

Scoping reuses `fetch_library_codes.py`'s anchored-hierarchical `--tag` rule rather than inventing a virtual-library flag: a comma-separated prefix list covers a multi-root wing without coupling a standalone script to the package's VL resolver. Text extraction is stdlib `zipfile` for EPUB and optional `pdftotext`/`djvutxt` for PDF and DJVU, whose absence is reported rather than fatal. MOBI/AZW3 are skipped.

Three things were corrected before merge, all found by running it against a whole 6,783-ISBN library rather than a single wing.

**The severe verdict was renamed `SUSPECT` to `MISMATCH`, because the old name overclaimed.** On a real library the commonest reason a book prints a different ISBN than the catalogue holds is that the *file is a different edition*, which is worth knowing but is not a wrong book. An ISBN alone cannot separate the two, and a report that says "suspect" 100 times about mostly-benign edition drift trains its reader to ignore it.

**The publisher-prefix comparison was too long.** Registrant lengths run 2 to 7 digits and are *inversely* proportional to publisher size, so a nine-digit prefix (right for a one-book press) split HarperCollins from itself: *Sabriel*'s stored `978-0-06-447183-1` and printed `978-0-06-000548-1` are one publisher and were being reported as rivals. Six digits reclassified 28 findings from the severe bucket to `VARIANT`.

**`UNREADABLE` conflated two opposite things.** Half of those books were MOBI/AZW3, which this tool skips by design; the rest were supported formats that yielded nothing, which may be damaged files. They are now `SKIPPED` and `UNREADABLE` respectively.

Also documented: **the printed ISBN can itself be wrong**, which is the limit of the whole premise. The TSR *Forgotten Realms Campaign Setting* prints a number belonging to *The Jungles of Chult* (a permanent typo), and *Night Witches* prints *Durance*'s because a small press reused its previous copyright page. Both surfaced as `VARIANT` and both resolved in favour of the database, which is exactly why nothing is ever written automatically.

Runs: 121 books in 15s on one wing and 468 in 63s on another, both with zero severe findings; 6,783 in about 15 minutes across the library. The suite grows from 208 to 237 tests, with the real-world classifications pinned so a future refactor that silently reclassifies them fails loudly.

# 3.8.1 (2026-08-07)

A full-repository bug, maintenance, and documentation sweep: the package, all seven companion scripts, the tests, and every doc. The package core came out clean (one micro-refactor: `_num_predicate` in `search.py` returned a two-tuple whose second element nothing read; it now returns just the predicate). The scripts yielded nine real fixes, every one now pinned by a regression test. The suite grows from 195 to 208 tests, and `fetch_library_codes.py` and `validate_metadata.py` gain their first tests.

### Fixes

**`audit_drm.py` reported an unparseable PDF as CLEAN.** `qpdf --is-encrypted` exits 0 for encrypted, 2 for not encrypted, and 3 for a file it cannot parse; the code collapsed 2 and 3 into "clean". A corrupted or truncated PDF (exactly the kind of loose file the tool exists to vet) therefore skipped the trailer `/Encrypt` fallback that was built for the couldn't-classify case, and a Standard-encrypted broken file read as definitively DRM-free. Exit 3 now defers to the fallback and reports `BENIGN encrypted-unclassified` when an `/Encrypt` dictionary is present.

**`audit_epub.py content` contradicted itself on an injected signature in a declared-foreign book.** The expected-foreign flag (declared language / `NonFic.Language.*` tags) was applied to injection-signature hits too, so a piracy notice in a legitimately-French book printed under a green "(expected-foreign)" label, reported "0 file(s) need review", and still exited 1. A signature is a defect regardless of language; it is now always counted and listed as needing review.

**`compress_pdf.py` skipped verification when it mattered most.** `page_count()` returns None both when pdfinfo is missing and when pdfinfo cannot parse the file, and the page-count comparison only ran when both counts were known. A Ghostscript output so broken pdfinfo could not read it (the strongest possible bad-conversion signal) therefore passed "verification" and replaced the original. When the original's page count is known and the output's is not, the run now aborts with the original untouched.

**`reconcile_file_metadata.py` split author names on commas.** The file-side author string was split on `&`, `;`, and `,`, but `ebook-meta` only ever joins authors with `&`; a comma belongs to the name itself. "Martin Luther King, Jr." parsed as two bogus authors, never matched the database, and the book reported as drifted forever, surviving every re-embed. Same shape as the v3.8.0 identifier-space bug, one field over. The split now uses `&` and `;` only.

**`spot_check.py --record` silently truncated comma-delimited notes.** A verdict line's note field was `parts[4]` of an unbounded split, so a comma-mode note of "wrong author, should be Jane Doe" recorded as "wrong author" with the rest dropped and no error. The split now caps at five fields, keeping free-text notes intact.

**`spot_check.py --record` no longer runs without `--against`.** The id reconciliation is documented as the load-bearing part of review mode ("nothing is written unless the ids reconcile"), but `--against` was optional, and omitting it skipped the check entirely, accepting exactly the short-but-plausible verdict lists it exists to refuse. Recording without an ids file is now a setup error (exit 2).

**`fetch_library_codes.py` clobbered its own backup.** The pre-`--apply` backup was stamped with the date only, so a second run the same day overwrote the first run's restore point, the copy that actually holds the pre-change database. The stamp now carries seconds plus a collision counter; no backup is ever overwritten. Also fixed: a missing `metadata.db` exited 1 via `sys.exit(str)` while the documented contract (and every other setup-error path) says 2.

**`validate_metadata.py` inflated FORMAT_FICTION_PDF counts.** The check joined through the tags table before filtering, producing one warning per (book, tag) pair; a crossover book tagged `Fic.Fantasy` and `Fic.Horror` was reported twice. Now one warning per book, listing every matching tag.

**`audit_epub.py`'s latin-1 decode fallback was dead code.** `bytes.decode("utf-8", "replace")` can never raise, so the documented fallback was unreachable and the except path re-read the same corrupt entry just to fail again. A corrupted spine entry now reads as empty text through one honest path, and the docstring says so.

### Maintenance

- `test_queries.sh` exercised `vl:"The Tabletop"`, a wing that no longer exists (split into the two "Tabletop:" wings in the live library), so the VL-resolution smoke was silently testing the unknown-VL path. It now targets `Fantasy Wing`.
- All seven scripts are executable now (five carried a shebang without the bit; the documented `python3 scripts/...` invocation is unchanged).
- Docs drift closed across the board: `spec.md` §5 gains the missing `fetch_library_codes.py` row and the `--review` half of `spot_check.py` (and now says three scripts write, not two); `roadmap.md` gains Phase 7 recording the v3.7.0–v3.8.0 companion work; the README's test-suite section describes all seven test files instead of the original two; `CLAUDE.md`'s architecture tree adds `audit_drm.py`, `spot_check.py`, `modes/tags.py`, and the five test files it didn't list, and renames the long-gone `audit_epub_content.py` to `audit_epub.py`.

# 3.8.0 (2026-08-02)

**New companion script `fetch_library_codes.py`: derive Library of Congress Classification codes from the LoC SRU catalogue and store them as identifiers.** Written after the existing Calibre plugin for this job, "Library Codes - SRU", was diagnosed as unable to do it at all.

The plugin fails two independent ways. It refuses composite custom columns outright (`library_codes_dialog.py` validates `cc_datatype != "text"` and clears the active flag), which is fatal if you store the code as an identifier and project it with `{identifiers:select(lcc)}`. And its ISBN lookup queries the LCDB index `dc.identifier`, which the server has never supported: it answers with SRU diagnostic 1/16, `1007 (Bib-1 114 Unsupported Use attribute)`, "Unsupported index". The index that resolves an ISBN there is `bath.isbn`, confirmed live against `lx2.loc.gov:210` alongside `dc.title` and `dc.creator`, which do work and are what the plugin's author/title fallback happens to use. So the plugin's primary path, the one its own description advertises, has been dead while the fallback quietly carried it.

Storing to `identifiers` rather than to a column value is the deliberate difference. Identifiers are the catalogue's canonical home for external keys, a composite column displays the value with no second copy to drift, and `reconcile_file_metadata.py` already carries identifiers into embedded file metadata. Books that already hold an `lcc` are skipped unless `--refresh` is passed, so the tool is naturally incremental against a growing library.

Two operational facts shape the design. The Library of Congress rate-limits harder than the plugin's 1.6s pacing suggests: at 0.6s between requests it began resetting connections after roughly twenty queries, and a clean 60-query run at 2.0s posted zero errors. Pacing therefore defaults to 2.0s with exponential backoff, the run aborts after eight consecutive failures rather than hammering a service that has stopped answering, and every result including a miss is cached to `~/.cache/cquarry/library_codes.json`. That cache is what makes a multi-hour pass survivable: an interrupted run resumes for free, and a repeat of the same 12 books fell from 30s to 0.09s.

Coverage is partial and worth knowing before committing hours to it. Measured on a 7,362-book reference library, a clean 60-book random sample of ISBN-bearing books resolved **18, or 30%**. The average is misleading, because the distribution is steep: `NonFic.Tech` hit 5/7, while `Fic.Fantasy` managed 3/16 and `Fic.Contemporary`, `Fic.Horror`, `Fic.Translated` and `Gaming.TTRPG` returned nothing at all across the sample. LoC catalogues academic, technical and canonical trade titles well and genre fiction, indie and small-press releases, translations and tabletop material poorly. The dry run is therefore the default and reports a per-branch hit rate, and `--tag` scopes a pass by anchored-hierarchical tag prefix so the dense half can be run without paying for the sparse half.

`--apply` backs `metadata.db` up to the sibling `.backups` directory before writing and refuses to run while Calibre is open. `INSERT OR REPLACE` is correct here specifically because `identifiers` is `UNIQUE(book, type)`, unlike the enum custom-column link tables where the same statement would append a second row.

**New: `spot_check.py --review`, a judgement mode for the checks no pattern can make.** The mechanical lints in that script decide whether a field has the wrong *shape*. They cannot decide whether a title is the right title, whether an author field holds the person who wrote the book, or whether a description describes this book rather than another one. Review mode puts those three questions in front of a reader in a form that can be answered in bulk: full title, authors, context line and complete description, emitted in numbered chunks with a matching `.ids` file, answered with a verdict file, and accumulated in a ledger.

The ledger is what makes it worth doing more than once. Reviewed books drop out of later samples, so repeated runs converge on full coverage while the random sampling that makes a partial pass statistically meaningful is preserved. `--worklist` prints the BAD entries as a punch list; nothing is ever written back to `metadata.db`.

**Recording refuses unless the verdict ids reconcile exactly with the ids emitted**, in both directions, and refuses again on any verdict word that is not `OK` or `BAD`. This is the load-bearing part rather than a nicety: a reviewer working through hundreds of records drops some, and a short list looks identical to a complete one. On the reference library the same failure has now been recorded five times against agent output, once during the run that motivated this mode. Six tests cover the drop, invent, malformed, roundtrip, worklist, and chunking paths; the suite grows to 70.

**Also fixed: `reconcile_file_metadata.py` truncated any identifier value containing a space, and reported the book as drifted forever.** `parse_identifiers` split the `ebook-meta` output on `[,\s]+`, commas or whitespace, so `lcc:BF637.S4 G63 2007` parsed as `lcc = "bf637.s4"` with the rest silently dropped. The parsed value never matched the database, so the book was reported as drifted no matter how many times it was successfully re-embedded. The split is now on commas alone, which is the format `ebook-meta` actually emits.

This is a latent bug rather than a new one, and it went unfound because nothing could reach it: every identifier type in use until now (isbn, goodreads, storygraph, google, amazon, oclc) is space-free. Library of Congress call numbers are the first that are not, so writing `lcc` identifiers is what exposed it. Measured on the reference library, a reconcile pass over 655 freshly embedded books reported 469 of them as still drifted before the fix and 1 after, that one being an AZW3, which genuinely cannot carry arbitrary identifier types. Tests grow to 69.

One deviation worth recording: the XML comes from a plain-HTTP endpoint and is parsed with `xml.etree.ElementTree`. `defusedxml` is the conventional hardening and is not an option in a stdlib-only project, so the response is instead capped at 8 MB before parsing, which bounds the entity-expansion exposure without a dependency. ElementTree does not resolve external entities, so there is no XXE path.

# 3.7.1 (2026-07-31)

**`spot_check.py` reported a complete book as `EPUB_EMPTY_SPINE` when the package used the legacy OEB 1.0 namespace.** `check_epub` resolved the manifest and spine with a hardcoded `{"o": "http://www.idpf.org/2007/opf"}`, so any package declaring `http://openebook.org/namespaces/oeb-package/1.0/` instead (OverDrive-era conversions) matched nothing at all: no manifest, no spine, and therefore a HARD failure and a nonzero exit code on a book that opens perfectly. Found by the first full-library pass, which flagged exactly one hard failure across 7,339 books, #8048 *Dying Inside*: 31 content documents, 446,083 characters of body text, a spine listing every one of them, and a checker that could not see any of it.

Manifest items and spine itemrefs are now matched by local element name through a `_by_local_name` helper, so the package's declared namespace stops mattering. This is the same root cause as the known `audit_epub.py emptytext` false positive on legacy OEB files; that analyzer is untouched here and still carries it.

Tests grow to 64 (an OEB 1.0 package resolves its manifest and spine).

# 3.7.0 (2026-07-31)

Three `spot_check.py` correctness fixes and one new advisory flag, all found by running the checker against the 7,339-book reference library and then auditing what it did not catch.

### Fixes

**`_MOJIBAKE` missed the commonest lead byte of all, `Ã¢`.** The pattern enumerated individual accented characters (`Ã[©¨¤¶¼£±]`), which covers `Ã©`/`Ã£` but not `Ã¢`, the double-encoded form of a curly apostrophe and by far the most frequent mojibake in scraped blurbs. One live case was missed on the reference library (#2658 *Observability Engineering*, `youÃ¢??re doing`). Replaced with `[ÃÂ]` followed by anything in U+0080-U+00BF: that band is never valid text, because a real Portuguese `Ã` is followed by an ASCII vowel (`Ãvila`) and never by latin-1 supplement punctuation. Verified against ten cases including `São Paulo`, `café society` and `Ãvila`, which must stay clean.

**The comment, title, and author lints read raw markup instead of text.** `lint_comment` stripped tags but never decoded HTML entities, so a description of `&amp;` repeated forty times measured 200 characters and cleared the 120-character stub gate on 40 characters of real content (one live case). The same blindness hid any mojibake stored in entity form. A new `plain_text()` helper strips tags, drops `script`/`style` bodies, decodes entities, and normalizes non-breaking spaces; the lints and the review bundle's blurb excerpt all route through it, so every check now sees what a reader sees.

**OPF hrefs were resolved without URL-decoding.** Manifest hrefs are percent-encoded per the EPUB spec, so a content document whose filename contains a space arrives as `%20` and never matches the zip namelist, which reads as a missing spine item and therefore a HARD failure and a nonzero exit. No book in the reference library trips it (checked all 4,890 EPUBs: zero false positives cleared by decoding), so this is a latent correctness fix rather than an observed one, but the failure mode is silent and severe enough to close. Fragments are stripped before resolution as well.

### New

**Advisory `COMMENT_TRUNCATED`: a description that stops mid-word.** The motivating defect, found 2026-07-30: a metadata download returned four of six Jacqueline Carey blurbs cut off mid-sentence (`Blessed Elua founded Terre d'A`, `Raphael de Mereliot, her manipul`). Nothing caught them, because every existing check passes: the text exists, is well-formed, and is long (977 to 2,265 characters). Only the final word gives it away. A whole-library sweep then found roughly fifteen more.

The check is deliberately gated and deliberately advisory. It needs a wordlist and reads `/usr/share/dict/words` on exactly the terms the PDF and DJVU checks already use for exiftool and djvused: used when the system has it, silently skipped when it does not, never a Python dependency. Descriptions legitimately end without punctuation all the time (blurb attributions, series lists, contents dumps), so the heuristic requires the final word to be lowercase, absent from the wordlist, ASCII, preceded by whitespace, in prose of at least fifteen tokens, and not part of a URL or a numbered contents line.

Measured honestly on the reference library: **22 flagged out of 7,339, of which 6 are confirmed truncations (27% precision, 43% recall against a hand-built set of 14)**. The residual false positives are systematic and worth knowing before trusting a flag: modern technical vocabulary absent from an old wordlist (`microservices`, `autoscaling`, `lifecycle`, `asyncio`), and truncations whose final fragment happens to be a real word (`the co`, `on the st`) are missed entirely. It is a lead generator for the judgment pass, not a verdict, which is why it is not in `HARD` and does not affect the exit code.

Tests grow to 63 in `tests/test_scripts.py` (mojibake lead-byte coverage with the Portuguese and French negatives, entity decoding and the stub-gate skew it caused, and truncation detection with its proper-noun, URL, and complete-prose negatives).

# 3.6.0 (2026-07-03)

### New Features

**`audit_epub.py` gains a fourth analyzer: `ocr`, flagging OCR/conversion-damaged prose.** The defect class none of the existing three catches: a bad conversion splits paragraphs mid-sentence at line-wrap or page-break positions, so the text reflows broken ("could just make out the shape" / "of another boat"). The motivating case was a damaged Jingo EPUB that measured 80 such splits where a clean edition of the same text measured 0. The primary signal is exactly that split shape (a paragraph ending without terminal punctuation, the next starting lowercase, paired only within one spine document), reported as a per-book rate normalized by paragraph count. `all` runs it inside the same single decompression pass as the other three.

The hard problem was separating damage from intentional style, and rate alone cannot do it: deliberately unpunctuated literary prose (Fosse's Septology, Evaristo's *Girl, Woman, Other*, Kingsnorth's *The Wake*, Faulkner) posts split rates far above genuinely damaged books. The discriminator that works is where the fragment ends. Style breaks at clause boundaries ("...she started out in theatre"); damage breaks at line-wrap positions, which land on function words ("sat the disembodied" / "heads who were..."). On the reference library every style book measured at most 11% of splits ending on a function word and every hand-confirmed damage case at least 26%, so the flag gate requires 25%, alongside minimum-splits, minimum-paragraphs, and rate floors. The function-word set is a small closed list, the same spirit as the content analyzer's stopword votes, not a dictionary.

Five false-positive idioms found during validation are guarded explicitly: paragraphs interrupted by a rendered figure (an inline formula or card-diagram image reads as a split otherwise; `_Blocks` now records when an image falls between two blocks' text), display math set as text (mostly non-alphabetic fragments), back-of-book indexes rendered as paragraph blocks (the "See also" signature), epistolary sign-offs (a dangling short unterminated fragment), and the block-quotation idiom of academic prose (pairs into or out of a `<blockquote>`, plus attribution fragments ending on "that"). Secondary signals are reported but never gate: en-dashes embedded inside words (`bottom–feedin'`), doubled opening quotes (`' 'Course`, with the first quote required to follow whitespace so British single-quote dialogue's close-then-open sequences stay invisible), and space-stripped proper nouns recurring alongside their hyphenated form (`AnkhMorpork` vs `Ankh-Morpork`).

Hand-validated against the full 4,605-EPUB reference library, every flagged book inspected: 105 flagged, 104 confirmed damage, one borderline residue (display quotes publisher-styled as plain paragraphs, indistinguishable without CSS). Documented out of scope: character-substitution errors ("sonic" for "some") need a wordlist the stdlib-only contract rules out, and damage whose signature is word truncation or whitespace corruption rather than paragraph splitting. Tests grow to 60 in `tests/test_scripts.py` (split detection, dialogue-fragment and scene-break non-splits, image-interrupted pairs, style-vs-damage discrimination, threshold boundaries, and an `all` run including the new analyzer).

# 3.5.0 (2026-07-02)

The persistent-curses-screen rework, closing the last item in the roadmap's "Port from the Lattice TUI audit" section (Lattice T7, shipped there as v4.10.0). Purely a lifecycle change; no menu, prompt, or mode behavior differs.

### Changes

**One curses screen per session.** Every menu, prompt, pause, and pager used to be its own `curses.wrapper` init/teardown, so multi-prompt flows visibly flashed to the shell between widgets. `interactive_menu` now opens the screen once and every widget draws into it (`_with_screen`); a widget invoked outside a session still gets its own one-shot wrapper, so nothing changes for direct callers. `_reset_terminal` becomes a no-op while the session screen lives (running `stty sane` under curses would undo `cbreak`/`noecho` beneath it). Measured under a pty: a full menu, prompt, Esc-cancel, mode, pager, quit session enters the terminal's alternate screen exactly once, where the same flow used to enter it once per widget.

**One degradation path.** A curses failure at session startup or mid-session (unknown terminal, capability lost) funnels through `_degrade_to_text`: the screen is suspended once and the rest of the session runs the text fallback. All the v3.3.2 guarantees hold (no stuck terminal, no silent exit 0); a pager that dies mid-display now also degrades and prints the mode's output as plain text instead of eating it. Ctrl-C at the menu (curses or text fallback alike) ends the session cleanly with exit code 130 and the screen restored, while EOF at the text menu stays a quiet Quit.

`tests/test_tui.py` grows to 29 cases; the session lifecycle was additionally verified end-to-end under a pty (alternate-screen count, degraded startup on an unknown `TERM`, and a full cancel-then-run flow against the live library).

# 3.4.0 (2026-07-02)

The rest of the Lattice TUI audit ports (roadmap section "Port from the Lattice TUI audit": T2, T4, T6, and the fallback-menu generation). Lattice shipped all of these in its v4.9.0; this release keeps the two shared curses skeletons aligned.

### Changes

**Esc in a prompt now cancels back to the menu instead of accepting the default (behavior change, port of Lattice T2).** In menus Esc has always meant back; in prompts it meant "accept the default", so mis-selecting a mode and mashing Esc launched it with all defaults. A cancelled prompt now unwinds the whole prompt chain back to the menu with nothing launched; bare Enter still accepts the default, and Ctrl-C or EOF at a prompt cancels the same way (the text-fallback prompts used to exit the whole program on Ctrl-C). The hint bar now reads "Enter Accept, Esc Cancel, Ctrl-U Clear". Cancelling the first-run prompt exits without persisting anything (exit code 1, the CLI's no-database signal, so unattended runs never read as success), and cancelling "Change database path" leaves the saved path untouched.

### Fixes

**Output-file prompts expand `~` (port of Lattice T4).** `~/reports/x.txt` used to create a literal `./~/reports/` directory, since the TUI has no shell to expand it. Every output path the TUI collects now goes through a shared `_prompt_out()` that expands the tilde but does not absolutize, so relative paths keep meaning the current directory. The results pager also gains a footer naming the resolved absolute path, so "where did my report go" answers itself; the footer is suppressed when the mode errored or was cancelled, so it never claims a file that was not written.

**The no-curses fallback menu is generated from the same sections the arrow-key menu renders (port of Lattice's v4.8.1 fix).** The numbered listing and its key map were hand-maintained twins of `_MAIN_SECTIONS`, exactly the pattern that silently desynced in Lattice (fallback keys dispatching the wrong modes). `_build_fallback` now derives both from the sections, the word aliases ("catalog", "stats", ...) stay as an explicit supplemental dict, and tests pin that every entry is reachable with its number matching its label.

**Widget paper cuts (port of Lattice T6).** A bad answer at a number prompt re-asks with a "not a number, try again" note instead of silently using the default. On terminals shorter than the menu, the box shifts so the selected row stays visible instead of clipping blind below the bottom edge. The pager gains horizontal panning (arrow keys or h/l) with ellipsis markers on lines that continue off-screen, computes its width once instead of on every keypress, and keeps the scroll position valid across resizes. Ctrl-U clears a prompt field, so editing a long pre-filled path no longer means backspacing through all of it. And the export format prompt validates its answer against json/csv/ai, re-asking instead of accepting any string.

`tests/test_tui.py` grows from 7 to 24 cases, pinning all of the above.

# 3.3.2 (2026-07-01)

### Fixes

**TUI hardening ported from the Lattice TUI audit (2026-07-01).** `cquarry/tui.py` shares its curses skeleton with Lattice's; the two carry-overs from that audit's high-severity findings land here (roadmap section "Port from the Lattice TUI audit", items H7 and H6's exception-boundary half). First: a curses init failure no longer reads as Quit. On capability-poor terminals (`TERM=vt100`, dumb terminals) the color setup or `curs_set` raised `curses.error`, which the menu loop treated as the user quitting, so the TUI silently exited 0 even though the text fallback menu works. Cosmetic capabilities are now non-fatal (a monochrome TUI beats a dead one), and a real `curses.wrapper` failure flips the session to the text fallback menu instead of exiting. Second: `_run_with_capture` now has an exception boundary. A mode error used to escape as a raw traceback and lose the captured output; it is now paged under an `[Error]` heading with the traceback plus whatever was captured, and Ctrl-C pages a `[Cancelled]` notice the same way. New `tests/test_tui.py` (7 cases) pins both behaviors. The remaining Lattice carry-overs (Esc-cancels-prompt, `~` expansion in output prompts, generated fallback menu) stay on the roadmap until their Lattice counterparts land.

# 3.3.1 (2026-06-30)

### Fixes

**`audit_drm.py` no longer flags a freed EPUB on a leftover marker file.** v3.3.0 treated the mere presence of `META-INF/rights.xml` (Adobe ADEPT) or `sinf.xml` (Apple FairPlay) as DRM. But those are token/voucher files, not the lock itself: the actual lock is content encryption, which a DRM'd EPUB records in `encryption.xml` against its XHTML. When a book is freed, the content is decrypted but the marker can stay behind, so a bare marker with no content encryption is a residual artifact, not a locked book; it reads and embeds fine. The first whole-library sweep surfaced exactly one such case (Warhammer *Helsreach*: a `sinf.xml`, no `encryption.xml`, 37 plain-XHTML chapters), which is the same residual-artifact shape as the PDF that motivated the tool. EPUB classification now keys on actual content encryption (`encryption.xml` with non-font entries) and names the scheme from whichever marker is present; a standalone marker is reported BENIGN as a "residual DRM marker". PDFs are unchanged: a residual handler dictionary there still breaks metadata embedding, so it is still flagged. With this fix the library's real DRM count is 48 (all recoverable PDF ADEPT dictionaries), with the lone FairPlay EPUB correctly cleared. Tests extended to 21 cases (residual markers benign; markers plus encrypted content still DRM).

# 3.3.0 (2026-06-30)

### New Features

**`audit_drm.py`: a cross-format DRM scanner (read-only).** The metadata and structural audits never look at encryption, so a DRM-locked file can pass `epubcheck`, report its page count, and even import, yet silently refuse to let its embedded metadata be rewritten. The case that prompted this was a z-library PDF carrying a residual Adobe ADEPT `EBX_HANDLER` dictionary that `qpdf --check` and `pdfinfo` both reported as "not encrypted" while `exiftool` choked on it, failing the reconcile embed. The new script classifies EPUB, PDF, and Kindle (MOBI/AZW3) files; DJVU has no DRM scheme and is reported N/A. It runs in library mode (formats and paths from `metadata.db`, opened strictly `mode=ro`) or directory mode (a recursive scan of loose files before import, for the pre-import battery), with the usual exit codes (0 clean, 1 DRM found or scan error, 2 setup error).

The design priority was not detecting encryption; it was not crying wolf. Two benign things look like DRM to a crude check and are explicitly cleared. Font obfuscation: an EPUB `META-INF/encryption.xml` that scrambles only the embedded fonts (the IDPF or Adobe `#RC` algorithms) is not a content lock; because publishers often name obfuscated fonts `fonts/00001.dat` with no font extension, an entry is cleared when it uses a font-scrambling algorithm OR targets a font resource (extension or a `fonts/` path), which an algorithm-only or extension-only check gets wrong. Permission flags: a PDF "encrypted" with the Standard handler and an empty user password opens with no password and is only flagged against printing or copying, so it is classed with `qpdf` as PERMISSIONS, not a lock. Real DRM is `rights.xml` (Adobe ADEPT) or `sinf.xml` (Apple FairPlay) in an EPUB, a content-encrypting `encryption.xml`, a non-Standard PDF security handler found by a streaming byte scan (so a residual or inactive dictionary is still caught, which is exactly the Irodov case), a password-locked PDF, or a non-zero Mobipocket encryption-type field.

The first whole-library sweep (6,651 files) found 50 DRM-locked files (49 Adobe ADEPT, 1 Apple FairPlay), with 135 benign font-obfuscation/permission cases correctly cleared and one early false positive fixed before release: five EPUBs whose Adobe `#RC` font obfuscation targets `fonts/*.dat` were initially misread as encrypted content, which is what drove the algorithm-or-target rule above. Ships with a unittest suite (`tests/test_audit_drm.py`, 19 cases) building zip, PDF-byte, and PalmDB fixtures for each format and verdict.

# 3.2.1 (2026-06-25)

### Fixes

**`reconcile_file_metadata.py --repair-pdf` now deletes the `.~qpdf-orig` backup qpdf leaves behind.** `qpdf --replace-input`, used to rebuild a broken cross-reference table before re-embedding, writes the pre-repair original to `<name>.~qpdf-orig` beside the file and never removes it. Across many reconcile passes these full-size copies accumulated inside the library tree, which is the worst place for them: Calibre scans that tree, and each one is a complete duplicate PDF. A sweep of one library turned up 21 such files totalling 403 MB. `embed_pdf` now unlinks the backup as soon as qpdf reports success (return code 0 or 3), before retrying the embed; a missing backup is a no-op, so the change is safe whether or not qpdf wrote one. Regression tests mock the exiftool/qpdf boundary to assert the backup is removed after a successful repair and that an absent backup does not raise. Pre-existing strays from older runs are not cleaned by the tool; remove them once with `fd -H '\.~qpdf-orig$' "<library>" -X rm`.

# 3.2.0 (2026-06-23)

### New Features

**`audit_epub.py emptytext` now flags partial / placeholder exports (new PARTIAL verdict).** The whole-book character count missed a failure mode: a DRM-locked or sample export where most chapters are an identical "content unavailable" placeholder while one or two real chapters carry enough text to clear the THIN floor, so the book validates, repairs clean, and reads as full-length to the old total-char check. The canonical case was a BookShout export of *Johannes Cabal: The Fear Institute*, where 15 of 17 chapters were the same 138-char "something went wrong loading... bookshout.com" stub; even after structural repair to zero epubcheck fatals it stayed a 2-chapter sample. The analyzer now flags PARTIAL when a known DRM-placeholder signature appears anywhere in the spine, or when the same short stub (12 to 600 chars) repeats across at least 3 spine documents and at least 30% of the spine. PARTIAL is a real defect (counts as FOUND, exit 1, needs re-sourcing), distinct from the advisory THIN. The false-positive guard is the per-document distribution: a well-made book full of small but DISTINCT section dividers does not trip it (only repeated-identical stubs do), so the three full novels in the batch that surfaced this stayed OK. Library and directory modes both report it.

# 3.1.1 (2026-06-23)

### Fixes

**`audit_epub.py` now percent-decodes spine hrefs, fixing false EMPTY verdicts.** OPF manifest hrefs are IRIs, so a content document whose archive filename contains a reserved character (commonly `!`, written `%21`; Sigil and calibre emit these routinely) was matched against the raw zip namelist undecoded, failed to resolve, and dropped out of the spine. A text-full book whose every chapter file had such a name resolved to zero readable spine documents and was reported EMPTY: the exact false positive hit on Martha Wells's *The Serpent Sea* (every `split_NNN.html` was named `CR!RT...`). The resolver now decodes the percent-encoding (UTF-8, with multi-byte runs decoded together) and strips any `#fragment` before matching the namelist. Stdlib-only via a small `re`-based decoder (`_pct_decode`); no urllib dependency added. The fix lands in the shared spine resolver, so all three analyzers (`content`, `pagenumbers`, `emptytext`) benefit. Regression tests cover the decoder (reserved char, multi-byte UTF-8, invalid escape) and an end-to-end encoded-spine EPUB.

# 3.1.0 (2026-06-20)

### Changes

**The three EPUB-content audits are merged into one `scripts/audit_epub.py`.** `audit_epub_content.py`, `audit_epub_pagenumbers.py`, and `audit_epub_emptytext.py` shared the same spine resolution, library/directory dual-mode, read-only contract, and exit codes, and differed only in the per-book verdict; they are now three analyzers behind one tool, selected by subcommand: `audit_epub.py content|pagenumbers|emptytext|all [directory]`. The detection logic of each is unchanged (same thresholds, same results). Two wins beyond removing the duplicated scaffolding: `all` opens each EPUB once and runs all three analyzers in a single decompression pass (the expensive part is decompression, so this is much faster than three separate full-library runs), and there is now one spine resolver to maintain instead of three slightly-diverging copies. The old script names are removed; update any caller to `audit_epub.py <mode>`. The `--min-chars` / `--thin-chars` knobs (emptytext) carry over.

# 3.0.3 (2026-06-20)

### New Features

**`scripts/audit_epub_emptytext.py`: find empty / no-body-text EPUBs.** Catches the failure mode every other audit misses: a content-less stub that still validates. The canonical case is the "Bookmate" export, where the archive holds only cover and promo images plus a tiny HTML placeholder, the OPF spine points only at that placeholder, and the book itself is absent. Such a file passes `epubcheck`, "repairs" clean in a structural repairer (its one referenced document is well-formed), and shows no foreign text to `audit_epub_content.py` because there is no text at all; the metadata looks perfect. The detector resolves the spine, drops `<script>`/`<style>`, strips tags, decodes entities, and counts the rendered characters: EMPTY (`<=2000`, `--min-chars`) is a real defect to re-source, THIN (`<20000`, `--thin-chars`) is advisory because a genuine short story or a publisher sample can also land there. A Bookmate origin is not itself a defect; most Bookmate exports carry their full text, so the flag is on empty content, not provenance. Library mode (DB-driven, `mode=ro`) and directory mode (vet downloads before import), mirroring the other two EPUB audits. First full-library run flagged four real defects (a Bujold stub, two image-only scans with no text layer, and a Draft2Digital sample of a full novel hiding in the THIN tier) against three genuinely short stories left alone.

### Fixes

**`spot_check.py` no longer flags OCaml and NCurses as case garble.** The intercaps allowlist (`_CASE_OK`) now includes `OCaml` and `NCurses` alongside `SQLite`, `QBasic`, and the rest, so legitimate library titles stop tripping the advisory case-garble heuristic.

# 3.0.2 (2026-06-14)

### New Features

**`scripts/audit_epub_pagenumbers.py`: find print page numbers baked into EPUB body text.** Bad PDF/OCR-to-EPUB conversions capture the print page number (and often the running header) as a literal paragraph in the flow instead of real EPUB pagination, so it reflows into the middle of a sentence ("where the hay cart 16 was taking him"). The detector reads each book's blocks in spine order and flags a number only when it genuinely interrupts prose: a lowercase continuation after it, a word split across it (the previous block ends in a hyphen), or it abuts a repeated running header/footer. Section and chapter numbers (which open the next block with a capital) and endnote/footnote numbers and chronology years are left alone. Library mode (DB-driven, `mode=ro`) and directory mode (vet downloads before import), mirroring `audit_epub_content.py`. Validated by hand against the full reference library: 21 flagged, every one a true positive; the false-positive tail (an experimental footnote-poem, a scraped web-serial's vote counts, placeholder section labels) all fell under the hit-count or book-span floors. It also surfaces piracy watermarks and bad OCR scans that ride along with the page-number cruft.

# 3.0.1 (2026-06-12)

### New Features

**`scripts/spot_check.py`: randomized metadata + file-integrity audit.** Samples N random books (reproducible with `--seed`) and checks what pattern-based sweeps miss: title corruption and mojibake, junk author entries, missing or stub descriptions, EPUB archive integrity (CRC, container/OPF sanity, spine completeness, text volume), PDF header/page count, and DJVU page count. Emits a machine-readable flag report plus a review bundle (title/author/tag/series/blurb per sampled book) for a human or LLM judgment pass. Read-only against `metadata.db`; validator-owned checks are not duplicated. First 600-book run against the live library caught a wrong-book description, a truncated description, three mojibake descriptions, and an EPUB with ten dangling spine references.

### Fixes

**`reconcile_file_metadata.py` PDF embeds no longer fail silently.** Two related defects: exiftool refuses to rewrite XMP packets containing duplicate properties (seen in the wild: a doubled `prism:doi`) unless `-m` is passed, and it exits 0 with "files unchanged", which the tool read as success; The embed now passes `-m`. (An interim attempt to also write a bare `-Publisher` tag was reverted: on PDFs exiftool maps it to the same XMP dc:publisher bag, so double assignment appended duplicate entries and broke the round-trip.)

**`write_catalog` no longer corrupts the shared book cache.** It sorted the list returned by `get_all_books()` in place, silently reordering the session cache for every later consumer. It now sorts a copy; a regression test pins the behavior (`tests/test_modes.py`).

**`compress_pdf.py` cannot clobber a rollback original.** If a `.pre-compress` rollback file already exists, an in-place run now aborts instead of overwriting the only copy of the true original with an already-compressed file.

**`audit_epub_content.py` finds the library from either home.** The library root resolves to wherever `metadata.db` sits: next to the script (the copy living inside the library) or the current working directory (running the repo copy from a library), in that order.

**`reconcile --id` rejects malformed id lists cleanly** via a dedicated parser instead of an unhandled `ValueError`.

### Internals

Exception chaining (`raise ... from`) throughout `search.py` and `helpers.py`; unused loop variable removed in wing-overlap analytics; `re.Scanner` access satisfied for type checkers; new test coverage for the backup guard, library-root resolution, and cache isolation (suite: 87 tests).

# 3.0.0 (2026-05-26)

---

### Breaking

**Python 3.14+.** The supported floor moved from 3.9 to 3.14 to match the development environment. The code does not depend on bleeding-edge syntax, but only 3.14+ is tested and supported.

### New Features

**Comprehensive search engine.** The search expression parser was rebuilt as a dedicated, stdlib-only engine (`src/cquarry/search.py`) that ports Calibre's grammar and matching semantics. It now resolves field locations beyond tags and authors: `series`, `publisher`, `rating`, `formats`, `languages`, `pubdate`/`date`/`last_modified`, `identifiers`/`isbn`, `comments`, `cover`, `id`, `uuid`, and `#custom` columns, in addition to `tags`, `authors`, `all`, and `vl:`. It supports contains/`=`exact/`~`regex/`^`accent match kinds, numeric and date relational operators (`rating:>=4`, `pubdate:>2015`, `date:30daysago`), and `field:true`/`field:false` presence tests. Boolean grouping, implicit AND, quotes, and escapes follow Calibre's grammar, evaluated with its candidate-set semantics. The previous build only handled `tags:`, `author(s):`, and `vl:`; other prefixes silently matched nothing.

**`--search` prints to stdout.** With no `--output`, results stream to the terminal instead of forcing a file. `--format json|csv|ai` emits the matching books in that structured shape; otherwise a plain-text listing is produced. An empty query (`--search ''`) returns the whole library, matching Calibre.

**Deeper cover audit.** Cover dimension reading no longer stops at the first 1 KB, so a JPEG whose SOF marker sits behind a large EXIF/ICC block is measured correctly; PNG covers are now read too.

### Fixes

**Interactive TUI analytics no longer crashes.** Selecting any item under the ANALYTICS menu (Author statistics, Reading pace, Tag tree, Wing overlap) raised a `NameError` because those functions were never imported into `tui.py`. They now work.

**Half-star ratings are visibly distinct.** A 2.5 rating rendered identically to 2.0 (both `★★☆☆☆`); it now shows `★★½☆☆` using the universally available `½` glyph.

**Series "complete" is computed correctly.** Completeness now means "no missing integer volumes" rather than "book count equals the top index", so a series with novellas (0.5) or duplicate editions is no longer wrongly marked incomplete.

**Portability of the series rollup.** `get_all_series` was rewritten to aggregate in Python instead of using `GROUP_CONCAT(... ORDER BY ...)`, which required SQLite 3.44+.

**Normalized custom columns now load.** Single-valued text and enumeration custom columns (e.g. a "Status" / reading-state column) are stored by Calibre in a value table plus a `books_custom_column_N_link` table, exactly like multi-valued columns. The loader keyed off `is_multiple` and tried to read a `book` column straight from the value table, which errored and silently returned nothing. It now detects the link table, so `--show-custom` and `#column` searches work for every custom-column type.

### Documentation & Tests

**Honest parity claims.** The README and spec no longer claim "100% parity"; they document exactly which locations and operators are supported and the deliberate, dependency-bound deviations (stdlib `re` instead of the `regex` module, `unicodedata` folding instead of ICU, no GPM templates or saved-search references, and cquarry's anchored hierarchical `tags:` match).

**Companion scripts.** `scripts/compress_pdf.py` (Ghostscript-based PDF shrinking with verify-or-rollback; writes files and `metadata.db`) and `scripts/audit_epub_content.py` (read-only EPUB content auditor) are now versioned alongside the toolkit and fully documented, explicitly outside the read-only `cquarry` package contract.

**Portable test suite.** `tests/test_search.py` and `tests/test_helpers.py` cover the parser grammar (adapted from Calibre's own tests), the matcher against an in-memory provider, a full-stack integration test on a temporary SQLite fixture, and the rating/series/image helpers, all without needing a live Calibre library.

# 2.6.0 (2026-05-03)

---

### New Features

**Tag Dump (`--tags`).** A flat, alphabetized list of every tag in the library with its book count, written to stdout. Drop-in replacement for the noisy `calibredb list_categories -r tags` shell pipeline. Pipe it to a file with `cquarry --tags > tags.txt`. Also reachable as "Tag dump" under LISTS in the interactive TUI. Honors `--quiet` (suppresses header/footer, leaves the body intact for scripting). Distinct from `--analytics tags`, which renders the hierarchical tree.

---

# 2.5.0 (2026-04-21)

---

### New Features & Fixes

**Full Parity Search Engine.** Refactored the `--search` expression parser to achieve 100% parity with Calibre's native syntax.
- **Author Searching:** Added full support for `author:` and `authors:` prefix tokens.
- **Fallback Text Search:** Un-prefixed terms (e.g. `cquarry --search "author:Anne Rice"`) now correctly fall back to searching anywhere across book titles, authors, and tags. This accurately mimics Calibre's implicit boolean `AND` handling of unquoted spaces.
- **Complex Grouping:** Verified and documented support for nested boolean logic, parenthetical grouping, and negative lookaheads (e.g., `NOT(tags:Fic.Romance OR tags:Fic.Contemporary)` or `tags:"Fic.Fantasy.Grimdark" AND author:"Phil Tucker"`).
- **Test Suite.** Added an automated test suite (`tests/test_search.py`) mapped against Calibre's actual `SearchQueryParser` behavior to guarantee ongoing expression fidelity.

---

# 2.4.1 (2026-04-16)

---

### Completed Software & Bug Fixes

**Completed Software Status.** Phase 4 has been concluded, and CalibreQuarry is now considered feature-complete and stable. It has undergone rigorous end-to-end testing against real-world Calibre databases.

**Bug Fixes:**
- Fixed a `NameError` crash in `--audit` mode where the newly introduced `color` helper was not imported, preventing the final summary from printing when issues were found.

---

# 2.4.0 (2026-04-16)

---

### New Features

**Custom Column Support.** Added a `--show-custom "Column Name"` flag that extracts data from user-defined custom Calibre columns. The values are automatically appended to text catalogs and are natively included in JSON, CSV, and AI exports.
**Color CLI Output.** Introduced simple, lightweight ANSI color formatting for headers, warnings, and error highlights across CLI modes to improve readability when bypassing the interactive pager.

---

# 2.3.0 (2026-04-16)

---

### New Features

**Extended Audit Checks.** The `--audit` mode has been significantly expanded to include three new checks:
- **Duplicate Detection**: Identifies books with identical titles and primary authors across the library.
- **Cover Quality Audit**: Scans the actual JPEG cover files on disk (without external library dependencies) and flags covers with low resolution (below 500px on their longest edge).
- **Format Migration Report**: Flags books that are only available in deprecated legacy formats (MOBI, LIT, LRF, DJVU, PDB, AZW).

---

# 2.2.0 (2026-04-16)

---

### New Features

**Extended Analytics.** Added a new `--analytics` argument with four detailed reporting modes: `author` (per-author breakdowns of formats, ratings, and series), `pace` (books added per month/year trend), `tags` (hierarchical taxonomy tree visualization), and `overlap` (virtual library wing overlap analysis). These are also accessible via a new `ANALYTICS` section in the interactive TUI.

---

# 2.1.0 (2026-04-16)

---

### New Features

**Search Query Export.** You can now pass arbitrary Calibre search expressions directly to the CLI via `--search "query"` to export matching books. The results are written to a plain text file. This feature is also accessible via the interactive TUI under the `OUTPUT` menu.

**AI-Readable Export.** Added a new `ai` format to the `--export` option. This format outputs the library data as a highly token-efficient, flat text list designed specifically for LLM ingestion and recommendation prompts (e.g., `Title by Author [Tags] - Rating/5`).

---

# 2.0.1 (2026-04-12)

---

### New Features

**Top Authors and Top Tags in `--stats`.** The statistics output now includes a "Top authors" section (10 most prolific by book count) and a "Top tags" section (15 most-used tags), inserted between the ratings distribution and the tag taxonomy breakdown.

---

# 2.0.0 (2026-04-12)

---

### Major Overhaul: Package Restructure & TUI Upgrades

CalibreQuarry has been refactored from a single ~1450-line monolithic script (`cquarry.py`) into a proper Python package architecture, with TUI improvements modeled after the Lattice project.

**Layer-Based Package Design.** The codebase now lives in `src/cquarry/` and is split by logical functionality: `config.py`, `db.py`, `helpers.py`, `cli.py`, `tui.py`, and a `modes/` directory for individual feature operations (`catalog.py`, `stats.py`, `audit.py`, `display.py`, `export.py`). The monolithic script is gone.

**Modern Build System (Hatch).** CalibreQuarry now uses `pyproject.toml` managed by Hatch. Install via `pip install .` or `pipx install .` and the `cquarry` command is available globally. Also runnable via `python -m cquarry`.

**Persistent Database Configuration.** Both CLI and TUI now share a unified database resolution chain: explicit `--db` flag, saved config (`~/.config/cquarry/config.json`), default search paths, then an interactive prompt if running in a TTY. The path is saved on first successful resolution, eliminating the need to pass `--db` in future sessions. A "Change database path" option under the SETTINGS section in the TUI main menu allows updating the stored path.

**Calibre Lock Handling.** When `metadata.db` is locked by a running Calibre instance, CalibreQuarry now automatically copies the database (including WAL/SHM journal files) to a temporary snapshot and reads from that instead. A notice is printed to stderr, and the temp files are cleaned up on exit. Previously, a locked database would produce an unhandled `sqlite3.OperationalError`.

**Fully Immersive TUI.** All operations now run through a `_run_with_capture()` wrapper that intercepts stdout and stderr via `io.StringIO` buffers. Output is displayed within the scrollable curses pager rather than dropping the user back to raw terminal output. This matches the immersive TUI pattern established in Lattice v4.1.2.

**Styled Curses Pause.** The post-operation "Press Enter to continue" prompt now renders inside a styled Unicode box within the curses session (`_tui_pause`), instead of falling through to a raw `input()` call. Accepts Enter, q, or Esc to dismiss.

**Null Byte Sanitization.** The scrollable pager now strips null bytes from captured output before rendering, preventing `ValueError: embedded null character` crashes on corrupted data.

---

# 1.0.4 (2026-04-08)

---

### New Features

**Curses TUI.** Running the script with no arguments now launches a full-screen, arrow-key navigable terminal UI utilizing the `curses` library (matching the interface of `getMusic`). Non-TTY environments or systems without `curses` will gracefully fall back to a styled text-based box menu. The TUI features a custom scrollable pager that intercepts standard output, allowing you to comfortably read and navigate command outputs directly within the interface.

### Bug Fixes

**Implicit AND in VL expressions ignored subsequent tags.** Calibre's parser evaluates adjacent tags like `tags:Fic.Fantasy tags:Magic` as an implicit `AND`. The `_parse_and` method previously discarded tags after the first one unless the `AND` keyword was explicitly written out. It now correctly intersects all implicit constraints.

**Exact tag matching (`=`) was case-sensitive.** Calibre's tag matches are always case-insensitive. The exact match SQL query (`WHERE t.name = ?`) was missing `COLLATE NOCASE`, causing `tags:"=Fic.Fantasy"` to fail if capitalization varied.

**Duplicate author headers in `--primary-only` mode.** Generating a catalog with `--primary-only` caused highly fragmented author groups. The script relied solely on the SQL `ORDER BY b.author_sort` (which sorts by the *full* multi-author string). Books are now presorted in Python natively by their derived primary-only display key.

**Non-deterministic `GROUP_CONCAT` output.** The metadata fields built via `GROUP_CONCAT(DISTINCT ...)` (like `authors` and `tags`) returned unpredictably ordered results depending on SQLite's internal row execution. This occasionally resulted in the wrong primary author being selected. The SQL query has been rewritten to use correlated subqueries with explicit `ORDER BY` clauses for deterministic structure.

**Double `NOT` cascading crashes.** Expressions combining consecutive exclusions (e.g., `NOT NOT vl:Name`) failed because `_parse_not` routed directly to `_parse_atom` for the inner operand. This has been updated to recursively call `_parse_not` to handle complex nested negations gracefully.

**Fractional series indices ignored in recent display.** `show_recent` dropped series identifiers completely if the index contained a decimal (e.g., `1.5`) due to a missing fallback formatting block.

---

# 1.0.3 (2026-04-04)

---

### Bug Fixes

**`_read_value` crashed on unmatched quotes in VL expressions.**
`expr.index('"')` raised `ValueError` if a virtual library search expression
had an opening quote with no closing quote. A single malformed VL definition
took down the entire tool. Now consumes the rest of the string as the value.

**Series index `0.0` silently dropped.** `if idx and idx == int(idx)` treated
`0.0` as falsy: any book at series position zero lost its series display. Hit
in both `write_catalog` and `show_recent`. Changed to explicit `is not None`
checks.

**Division by zero in `show_stats`.** Empty library crashed on three separate
lines: format bar chart (`count * 40 // total`), rating bar chart
(`max(rating_counts.values())`), and unrated percentage
(`unrated * 100 / total`). All three guarded.

**`max_index` None dereference in `show_series`.**
`s['max_index'] == int(s['max_index'])` threw `TypeError` when `max_index` was
None. Same fix propagated into `detect_series_gaps`.

**`format_stars` produced garbage on corrupt ratings.** A DB value of 12 (6.0
stars) yielded a negative `empty` count. Python silently returns `""` for
`"☆" * -1`, so no crash, but the display was meaningless. Rating now clamped
to 0–5.

**CSV export blanked zero-valued fields.** `stars or ''` and
`series_index or ''` used the `or` pattern, which treats `0.0` as falsy.
Changed to explicit `is not None` checks.

**JSON export had leading whitespace in split fields.**
`b['authors'].split(',')` on `GROUP_CONCAT` output produced
`["Author1", " Author2"]`. All split fields now strip.

**Tokenizer keyword boundary missed underscores.** `isalnum()` doesn't match
`_`, so a hypothetical tag starting with `or_` or `not_` would misparse as a
boolean operator. Boundary check now includes underscore.

**`_prompt_str` displayed `[None]` in interactive prompts.** When called with
`default=None`, the user saw the literal text `[None]`. Now shows empty
brackets.

### Performance

**`get_all_books()` results cached.** The 8-JOIN metadata query was called once
per wing in `--all-wings` mode, 18 times against a 3,800-book library. Now
fires once and returns the cached list.

**`_get_all_book_ids()` cached for NOT operations.** The VL parser queried
`SELECT id FROM books` on every `NOT` clause. Multiple NOT expressions in a
single VL definition hammered the DB. Cached on first call.

**`count_books()` uses warm caches.** If the books or IDs cache is already
populated, returns `len()` instead of hitting SQLite.

**Parser built once in `main()`.** Was constructing `build_parser()` to parse
args, then building it again on the help-output fallthrough path. Stored the
reference.

### New Features

**`--version` flag.** Uses `action="version"` so argparse handles it during
`parse_args()`; works even when no database is present. Version also shown in
the interactive menu banner.

### Code Hygiene

**Unused imports removed.** `defaultdict` and `Path`: imported, never
referenced.

**f-string with no placeholders.** `f"
Languages:"` → `"
Languages:"`.

**`show_wings` caught bare `Exception`.** Narrowed to `ValueError`, which is
what `resolve_vl` actually raises.

**`quiet` parameter wired up everywhere.** `show_recent`, `show_series`, and
`show_stats` all accepted `quiet` but ignored it. Now suppresses headers and
decorative output when passed.

**`main()` catches `PermissionError`.** A read-only DB with wrong filesystem
permissions previously produced an unhandled traceback.

**`_match_tags` docstring corrected.** Said "containing" for the non-exact case
but the SQL does prefix match, not substring. Added a note that regex patterns
(`tags:~regex`) are unsupported.

**`prog="cquarry.py"` added to `ArgumentParser`.** Version and help output now
show the script name consistently regardless of invocation path.
