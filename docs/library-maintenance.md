# Library maintenance

[Back to the README](../README.md) · [Search and reporting](search-and-reporting.md) · [CLI reference](cli-reference.md) · [Intake guide](companion-scripts.md)

Read reports first. Close Calibre before editing a library, and back up the library folder before changing book files. A backup of `metadata.db` alone doesn't include the EPUBs, covers, or other files.

```bash
db="$HOME/Calibre Library"
backup="$HOME/calibre-backups"
```

Use your own paths. The backup directory must be outside the library. Display the relevant flags and requirements with `cquarry --help write`, `cquarry --help set`, `cquarry --help run`, or `cquarry run --help VERB`.

## Edit one book or a whole set

Single-book flags such as `--set-title`, `--set-rating`, and `--add-tag` are edits, not previews. A title change updates its sort key and queues an OPF refresh. Removing a book is separate: `--remove-book` previews by default and requires `--confirm-remove` to do it. The interactive menu also has an edit menu and a guarded removal flow.

For a bulk edit, select the books, preview the changes, and inspect the book IDs before applying. This example adds a tag to two known books:

```bash
cquarry --db "$db" --ids 42,43 --batch-add-tag "Needs Review"
cquarry --db "$db" --ids 42,43 --batch-add-tag "Needs Review" --apply --backup-dir "$backup"
```

Other selectors include `--from-search`, `--from-untagged`, and `--from-manifest`. Bulk changes normally use one transaction. With `--commit-per-book`, successful books can commit even if another book fails. The report distinguishes applied, already-correct, and failed changes; use `--format json` to save or process the report. Bulk rating clears are restricted to books imported by an approved, sealed manifest. The protected reading-status fields aren't editable through these commands.

Custom-column, saved-search, and virtual-library changes also preview first. They require `--apply`, Calibre closed, and an external backup directory to write. Removing a custom column marks it for deletion; Calibre finishes the removal the next time it starts. Renaming a saved search or virtual library won't overwrite an existing name. A column label ending in `_index` is refused up front; Calibre reserves that suffix.

The same rails carry Calibre's hierarchical categories. `--hierarchy-add CATEGORY` and `--hierarchy-remove CATEGORY` list or drop a category such as `tags` or `#genre`, and `--hierarchy-separator CATEGORY SEP` sets its level separator from Calibre's own set (`.`, `/`, ` / `, `>`, ` > `, `|`, ` | `). The tag tree in `--analytics tags` follows the configured separator, and so does search.

```bash
cquarry --db "$db" --hierarchy-separator tags " / "
cquarry --db "$db" --hierarchy-separator tags " / " --apply --backup-dir "$backup"
```

## Work with book files and indexes

The following examples are inspection or preview commands. Read the help for that verb before applying it; Calibre tools and other prerequisites differ by operation.

```bash
cquarry run convert --db "$db" --search 'formats:PDF AND formats:#=1' --to EPUB
cquarry run cover --db "$db" --ids 42 --cover ./cover.jpg
cquarry run export --db "$db" --ids 42 --dest ./exported
cquarry run backfill --db "$db" --ids 42 --fields publisher,isbn
cquarry run data-files --db "$db" --book 42
cquarry run merge --db "$db" --keeper 42 --duplicate 43
cquarry run flush --db "$db"
cquarry run backup-metadata --db "$db"
cquarry run fts-index --db "$db" --fts-status
cquarry run trash --db "$db"
```

| When you want to… | What to know |
| --- | --- |
| Convert or polish books | `run convert` skips a book that already has the target format. `run polish` handles EPUB polishing. See their help for originals and backup options. |
| Set or remove covers | `run cover --cover FILE` sets the image on the selected books. Use `--remove-cover` to remove it. Applying needs Calibre closed and an out-of-library `--backup-dir`. |
| Export copies of book files | `run export --dest DIR` previews the copy. Add `--apply` with Calibre closed. You can supply a Calibre save `--template`. |
| Fill missing metadata | `run backfill --fields publisher,isbn` previews the selected fields. Applying fetches metadata and needs Calibre closed and an out-of-library `--backup-dir`. |
| Manage supplemental files | `run data-files --book ID` lists a book's `data/` files. Use `--add`, `--rename`, or `--remove` to preview changes. `--apply` changes the files with Calibre closed. Add `--auto-rename` to preserve an existing file when adding a conflicting path. `--get NAME --output FILE` immediately copies the file outside the library, with overwrite permitted by `--replace`. |
| Find missing covers | `run cover-source` previews candidates from embedded covers, PDF or DJVU renderings, or a covered sibling where applicable. Its offline preview helps you see where the candidates come from. |
| Merge duplicates | `run merge` previews moving unique formats to the keeper. An applied merge moves the duplicate to the library's trash; inspect it before expiring anything. |
| Sync changed metadata | `run flush` works on queued embedded metadata; `run backup-metadata` works on per-book `metadata.opf` sidecars. A plain run previews. `run backup-metadata --all` widens the selection beyond the queue. |
| Rebuild or clone | `run restore-database --target DIR` rebuilds from the OPFs; it can't recover items like saved searches, plugboards, or conversion overrides. Back up first; overwriting an existing database requires `--force`. `run clone --target DIR` copies the library schema and settings, not books. |
| Refresh the full-text index | `run fts-index` can queue Calibre's extractor. Use `--fts-status` to check the index, or `cquarry --fts-status` for CalibreQuarry's coverage report. |
| Manage trash | `run trash` lists entries by default. Use `--copy-to DIR` to preview an outside-library copy. `--ids` and `--formats` can narrow the selection. Add `--apply` to save the copies. |

## Use Calibre tools without the GUI

- `run customize --list-plugins` lists Calibre's installed plugins. For a local Calibre plugin ZIP, see `run --help customize`. CalibreQuarry plugins use the separate `cquarry plugin` commands instead.
- `run debug-tools` exposes a subset of Calibre's format tools, including EPUB explode/implode, comparison, and Kepub conversion. It doesn't expose arbitrary script execution.
- `run device --device-ls /` lists a supported USB mass-storage device. This interface isn't for MTP or wireless devices. Inspect the transfer flags and path before applying writes.
- `run catalog-epub` uses Calibre's catalog plugin. `run catalog-bibtex` writes a `.bib` catalog natively with optional metadata when available.
- `run news --list` lists recipes from the installed Calibre. Use `--recipe TITLE` to choose one; fetching needs `--apply`. Downloads aren't automatically imported.

With cquarry 2.19 or later, `run restore-database` reports disagreeing
entity links from the stored OPFs as restore findings. Each finding names
the first book carrying each value and which value recovery selects.

## Review downloads before importing

1. **Screen:** `cquarry run phase1 DIR --db "$db"` screens the downloads and writes a manifest. It checks for duplicates and file problems and suggests metadata from existing files or filenames. Suggestions aren't proof. Normally it leaves the ebook files alone; options such as `--stamp`, `--apply-lossy`, and `--quarantine` explicitly change that. Non-book content never has to enter the manifest: `--exclude-dir NAME` skips every directory of that name and `--exclude GLOB` skips matching file names, both repeatable, and the run lists what it left out unless `--quiet` is set. The values are directory names and file-name globs, never paths; an empty or path-shaped value is refused.
2. **Review and sign:** check the manifest and its per-file decisions. If you changed a decision, use `cquarry run approve --manifest FILE` to reconcile the approved set. Then use `cquarry run sign --manifest FILE`. If you edit it after signing, sign it again before importing.
3. **Import:** after closing Calibre, `cquarry run phase2 --manifest FILE --db "$db" --backup-dir "$backup" --no-download` imports approved files and preserves their reviewed stamps. The signed manifest authorizes the import. Phase 2 takes a database backup and imports as one batch. Without `--no-download`, books with a stamped ISBN can receive downloaded metadata after commit unless Calibre has opened or the signed manifest defers the file. Check the report for items that need manual attention.
4. **Curate:** use `cquarry run --help phase3` for the optional follow-up. Phase 3 can apply reviewed metadata answers with `--answer-file`; keep Calibre closed.

The [intake guide](companion-scripts.md) covers individual commands such as `screen`, `check pdf`, `reconcile`, and `validate`, the old-script migration map, and the optional tools needed for particular formats. For EPUB repairs outside this workflow, see [bindery-cli](https://github.com/VirInvictus/bindery-cli).


### Native library maintenance

- `cquarry run create-library --target DIR --apply` initializes a new or
  empty directory. `run clone` copies schema and preferences from a source
  library into an empty destination.
- `cquarry run restore-database --target DIR` previews recoverable books and
  OPF errors. Add `--apply` to rebuild from the sidecars. Replacing an
  existing database also needs `--force` and preserves the original as
  `metadata_pre_restore.db`.
- `cquarry run export --ids 1,2 --dest DIR --write-opf` previews files and
  checks collisions before any native copy. Add `--apply` to export. Use
  `--update-metadata` when Calibre should embed metadata inside the copies.
- `cquarry --book 1 --as-opf --output book.opf` exports an OPF.
  `cquarry --set-from-opf 2 book.opf` previews importing its metadata into
  book 2. Apply with Calibre closed and an out-of-library `--backup-dir`.
- `cquarry run fts-index --fts-status` reports the stored preference and
  progress. `--enable` and `--disable` change the preference. Use
  `--queue-reindex` and `--queue-clear` to edit the pending queue before
  Calibre extracts it. Queue edits back up the FTS sidecar and the catalogue.
- `cquarry run notes --set-note FIELD ITEM FILE` previews one entity-note
  write; `--apply` requires an out-of-library `--backup-dir` with Calibre
  closed, because the pass snapshots `.calnotes/` there. Removal is the
  separate `--remove-note FIELD ITEM` action; an empty set document is
  refused. `run annotations` (import/remove/reindex) takes the same rails;
  its import payload is a `calibre_annotation_collection` v1 file or a raw
  annotation array, and `--reindex` rebuilds the annotation search indexes
  (library-wide unless `--ids` scopes it; on cquarry releases before 2.17
  the rebuild is always library-wide and `--ids` limits only the reported
  count). The [search-and-reporting guide](search-and-reporting.md) covers
  the read side.
