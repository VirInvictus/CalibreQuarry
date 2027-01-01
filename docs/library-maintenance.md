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

Other selectors include `--from-search`, `--from-untagged`, and `--from-manifest`. `--from-pick` opens the book picker, and `--ids -` reads the IDs from a pipe. Bulk changes normally use one transaction. With `--commit-per-book`, successful books can commit even if another book fails. The report distinguishes applied, already-correct, and failed changes; use `--format json` to save or process the report. Bulk rating clears are restricted to books imported by an approved, sealed manifest. The protected reading-status fields aren't editable through these commands.

To rename a tag on some books only, use `--batch-rename-tag`. Books that don't have the old tag aren't changed. `--rename-entity tags OLD NEW` renames it in the whole library.

As in Calibre, a comma in the new tag makes several tags: `--rename-entity tags Fiction "Modern Art, New"` gives `Modern Art` and `New`. For authors the separator is `&`. Add `--entity-literal` to keep one name, for example for the author `Simon & Schuster`.

```bash
cquarry --db "$db" --from-search 'vl:"Sci-Fi Wing"' --batch-rename-tag Scifi "Science Fiction" --preview
```

To fill a field from each book's other fields, use `--batch-set-template` or, for a custom column, `--batch-set-column-template`:

```bash
cquarry --db "$db" --from-search 'series:true' --batch-set-template title '{series} {series_index}: {title}' --preview
cquarry --db "$db" --from-search 'pubdate:true' --batch-set-column-template '#decade' '{pubyear:.3}0s' --preview
```

The names in braces are those of [`--template`](automation.md#print-your-own-line-for-each-book). A book without a value for one of them is left as it is, and its ID is listed. With `--batch-set-template`, the FIELD in front is one of `title`, `authors`, `series`, `series_index`, `publisher`, `pubdate`, `languages` or `tags`; the braces name what the template may read. `--batch-set-column-template` writes a custom column instead.

To decide book by book, add `--select` to `--apply`. It shows what would change in each book and asks, and only then writes the books you kept:

```bash
cquarry --db "$db" --from-search 'tags:=Scifi' --batch-rename-tag Scifi "Science Fiction" --apply --backup-dir "$backup" --select
```

Answer `y` or `n` for each book, `a` to accept the rest, or `q` to write nothing. Books that wouldn't change aren't asked about. Calibre keeps one spelling of each tag, author, series and publisher, so a book you leave out can still change when the edit re-spells a name it shares. In that case nothing is written, and the message names the book.

Custom-column, saved-search, and virtual-library changes also preview first. They require `--apply`, Calibre closed, and an external backup directory to write. Removing a custom column marks it for deletion; Calibre finishes the removal the next time it starts. Renaming a saved search or virtual library won't overwrite an existing name. A column label ending in `_index` is refused up front; Calibre reserves that suffix.

The same rails carry Calibre's hierarchical categories. `--hierarchy-add CATEGORY` and `--hierarchy-remove CATEGORY` list or drop a category such as `tags` or `#genre`, and `--hierarchy-separator CATEGORY SEP` sets its level separator from Calibre's own set (`.`, `/`, ` / `, `>`, ` > `, `|`, ` | `). The tag tree in `--analytics tags` follows the configured separator, and so does search.

```bash
cquarry --db "$db" --hierarchy-separator tags " / "
cquarry --db "$db" --hierarchy-separator tags " / " --apply --backup-dir "$backup"
```

## Edit books in your editor

`cquarry run edit` opens the chosen books in `$VISUAL` or `$EDITOR`. Choose them with `--ids`, `--search` or `--from-pick`:

```bash
cquarry run edit --db "$db" --from-pick --fields title,tags --apply --backup-dir "$backup"
```

If the saved text has a mistake, the error is shown and you can open the same text again. Without `--apply` it only shows the changes.

## Edit many books from a file

A bulk edit gives every selected book the same change. To give each book its own values, export the books as a plan, edit the file, and apply it. No terminal or editor is needed.

```bash
cquarry run edit --db "$db" --search 'tags:=Cooking' --fields tags --export plan.json
cquarry run edit --db "$db" --plan plan.json
cquarry run edit --db "$db" --plan plan.json --apply --backup-dir "$backup" --expect PLAN_ID
```

Change the values under `books` between the first two commands, and leave `original` alone. The second command shows every change without writing anything. It ends with the plan id to pass to `--expect`, so that only what you reviewed can run. Use `-` in place of the file name for a pipe.

The fields are `title`, `authors`, `publisher`, `pubdate`, `series`, `series_index`, `tags` and `languages`. A list you give replaces the whole list. If you change `series` in a plan without `series_index`, the book keeps its number. A field you leave out of a book stays as it is, but every exported book must still be in the file.

All of the plan is written, or none of it. It is refused when:

- a book is missing, added or listed twice
- a field isn't in the plan, or a value is invalid, such as a tag with a comma
- any exported value has changed in the library since the export

Calibre keeps one spelling of each tag, author, series and publisher. If a plan changes `food` to `Food`, other books with that tag change too, and the preview lists them. Changing a title or author also moves the book's folder, as it does in Calibre. The preview needs Calibre closed.

For tags alone you can skip the export. Write `{"42": ["Food", "Baking"], "43": ["Travel"]}` and name the same books with `--ids` or `--search`. A file like this doesn't record the old values, so `--apply` requires `--expect`.

With `--format json`, a refusal is `{"status": "error", "error": {"code": ..., "message": ..., "books": [...]}}`. The codes are `usage`, `no_library`, `unreadable`, `invalid_json`, `invalid_plan`, `unknown_field`, `invalid_value`, `duplicate_ids`, `missing_ids`, `extra_ids`, `stale`, `plan_id_mismatch`, `refused` (Calibre is open, or the backup folder isn't usable) and `write_failed`.

## Virtual libraries

A virtual library is a saved view. Deleting one never removes a book.

```bash
cquarry --db "$db" --vl-edit "Sci-Fi Wing" 'tags:"=Fic.SciFi"'
cquarry --db "$db" --vl-rename "Sci-Fi Wing" "Space"
cquarry --db "$db" --vl-delete "Old View" "Older View"
cquarry --db "$db" --vl-hide "Needs Review"
cquarry --db "$db" --vl-order "Space" "Fantasy Wing"
cquarry --db "$db" --vl-startup "Space"
```

Each command prints what would change: the definitions, how many books each view gains or loses, and the sidebar settings. Add `--apply --backup-dir "$backup"` to write it.

- `--vl-rename` also updates the other definitions and saved searches that use the old name. Calibre's own rename leaves them pointing at the old one.
- `--vl-delete` refuses while a definition or saved search still uses the view. Change that first, or delete both in one command.
- `--vl-add` creates a view, and `--vl-edit` changes one that exists.
- `--vl-unhide`, `--vl-startup-clear` and `--vl-layout-reset` undo the sidebar settings.
- To be sure the change you reviewed is the one that runs, pass the dry run's plan id: `--vl-expect PLAN_ID`. The command then refuses if the plan would differ.

To move definitions between libraries, or to edit many at once, use a file:

```bash
cquarry --db "$db" --vl-export --output views.json
cquarry --db "$other" --vl-import views.json
```

`--vl-import` stops if a name exists with a different expression. `--vl-conflict keep` leaves the existing one and `--vl-conflict overwrite` takes the file's. Views the file doesn't mention stay, unless you choose `--vl-mode replace`. The file may also hold `"rename": {"Old": "New"}` and `"delete": ["Name"]`; with those, `definitions` is optional. The whole file applies in one transaction or not at all, and every definition in the library has to be valid afterwards.

## Add books directly

`cquarry run add` imports book files without the review that
[an intake batch](#review-downloads-before-importing) gives them. Use it for
files you already trust.

```bash
cquarry run add --db "$db" ./book.epub --tags "To Read"
cquarry run add --db "$db" ./book.epub --tags "To Read" --apply --backup-dir "$backup"
cquarry run add --db "$db" --empty --title "Example" --authors "First Writer;Second Writer"
```

- Without `--apply` it only shows the books it would add. The files are copied,
  so your originals stay where they are.
- Title, authors and other details come from the file. If it has no usable title
  or author, the import fails. Give `--title` and `--authors` for that file, one
  file at a time. They are never guessed from the file name.
- `--tags`, `--series`, `--languages` and `--cover` apply to every file in the
  command. `--tags` replaces the tags in the file.
- By default every file becomes a new book. For books you already have,
  `--automerge ignore` skips the file, `overwrite` replaces the format, and
  `add_missing` adds only the formats the book lacks. A file that is identical
  to one in the library is refused.
- If one file fails, none are imported.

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
cquarry run recover --db "$db"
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
| Check for a cover on the wrong book | `run cover-duplicates` lists books that have exactly the same cover image. Look at each `needs-eyes` group: volumes of one series can share a cover on purpose. To replace a wrong one, remove it with `run cover --remove-cover`, then use `run cover-source`. It only reads. Add `--ids` after adding covers to see only the groups those books are in. |
| Merge duplicates | `run merge` previews moving unique formats, extra files, highlights and bookmarks to the keeper. Highlights and bookmarks only fit the exact file they were made in, so the merge is refused when the keeper has a different one. Make the book with the highlights the keeper instead, or pass `--drop-uncarried` to lose them. It is always refused when another book uses the duplicate's folder, which only happens in a damaged library. If one of those records is extra, `--remove-book ID --confirm-remove` removes it and leaves the files. Last-read positions are never copied. Add `--merge-missing` to also copy the publisher, date, series, languages, comments and cover the keeper lacks, and to add the duplicate's tags and identifiers. The preview lists what is copied, where the two books differ, and what stays behind: ratings and custom columns are never copied. An applied merge moves the duplicate to the library's trash; inspect it before expiring anything. |
| Sync changed metadata | `run flush` updates the metadata inside the files of queued books. It works on copies and replaces a file only when its content is unchanged. Originals and a receipt stay in `--backup-dir`, so allow space for them; `run backup-metadata` works on per-book `metadata.opf` sidecars. A plain run previews. `run backup-metadata --all` widens the selection beyond the queue. |
| Finish an interrupted write | If cquarry reports that an earlier write was interrupted, `run recover` lists it. `--apply` with `--backup-dir` puts the earlier file back, or finishes the file work if the database had already saved the change. If a record still needs a decision, check the file it names, then retire it with `--acknowledge TX`. |
| Rebuild or clone | `run restore-database --target DIR` rebuilds from the OPFs; it can't recover items like saved searches, plugboards, or conversion overrides. Back up first; overwriting an existing database requires `--force`. `run clone --target DIR` copies the library schema and settings, not books. |
| Refresh the full-text index | `run fts-index` can queue Calibre's extractor. Use `--fts-status` to check the index, or `cquarry --fts-status` for CalibreQuarry's coverage report. |
| Manage trash | `run trash` lists entries by default. Use `--copy-to DIR` to preview an outside-library copy. `--ids` and `--formats` can narrow the selection. Add `--apply` to save the copies. |

## Maintain the database

- `cquarry run maintain` checks the database and shows how much space it can
  free. Add `--integrity-check` for a full check. `--apply` compacts the
  database and its full-text index, with Calibre closed and an out-of-library
  `--backup-dir`.
- `cquarry run refresh-sizes` lists the formats whose stored size differs from
  the file on disk, as after another program edited it. `--apply` with
  `--backup-dir` corrects the stored sizes.
- `cquarry run create-library --target DIR --apply` initializes a new or
  empty directory. `run clone` copies schema and preferences from a source
  library into an empty destination.
- `cquarry run restore-database --target DIR` previews recoverable books and
  OPF errors. Add `--apply` to rebuild from the sidecars. Replacing an
  existing database also needs `--force` and preserves the original as
  `metadata_pre_restore.db`. If stored OPFs disagree about an entity's link,
  the report names the first book with each value and the one recovery picks.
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
  (library-wide unless `--ids` scopes it). The [search-and-reporting guide](search-and-reporting.md) covers
  the read side.

## Keep versions of a book's files

`run versions` keeps checked copies of a book's files in a folder you choose, outside the library. Your library is only read, so Calibre can stay open.

```bash
versions="$HOME/book-versions"
cquarry run versions --versions-root "$versions" --init
cquarry run versions --db "$db" --versions-root "$versions" --acquire 42
cquarry run versions --db "$db" --versions-root "$versions" --history 42
cquarry run versions --versions-root "$versions" --verify
cquarry run versions --versions-root "$versions" --restore VERSION --into ./restored
```

`--verify` reads every copy again and exits 1 if one is damaged. `--retention` shows what is stored twice and never deletes anything. `--restore` writes to an empty folder; putting the file back in Calibre is up to you.

## Record what changed

`run phase2`, `run flush` and `run recover` take `--preservation-store FILE`. Each adds a line of JSON to that file for every book it imported, changed or repaired, with the file's checksums; `run flush` and `run recover` write these receipts only on `--apply`, never in the dry run. Use a new file, or one made this way before; any other file is refused.

## Use Calibre tools without the GUI

- `run customize --list-plugins` lists Calibre's installed plugins. For a local Calibre plugin ZIP, see `run --help customize`. CalibreQuarry plugins use the separate `cquarry plugin` commands instead.
- `run debug-tools` exposes a subset of Calibre's format tools, including EPUB explode/implode, comparison, and Kepub conversion. It doesn't expose arbitrary script execution.
- `run device --device-ls /` lists a supported USB mass-storage device. This interface isn't for MTP or wireless devices. Inspect the transfer flags and path before applying writes.
- `run catalog-epub` uses Calibre's catalog plugin. `run catalog-bibtex` writes a `.bib` catalog natively with optional metadata when available.
- `run news --list` lists recipes from the installed Calibre. Use `--recipe TITLE` to choose one; fetching needs `--apply`. Downloads aren't automatically imported.

## Review downloads before importing

If your downloads are spread over several folders, or some may be unfinished,
[stage them first](companion-scripts.md#stage-download-folders). Phase 1 then
takes `--staged RECEIPT` instead of `DIR` and works on checked copies.

1. **Screen:** `cquarry run phase1 DIR --db "$db"` screens the downloads and writes a manifest. It checks for duplicates and file problems and suggests metadata from existing files or filenames. Suggestions aren't proof. An ISBN printed in an EPUB or PDF is noted for your review but never filled in, because it can belong to another edition. Normally it leaves the ebook files alone; options such as `--stamp`, `--apply-lossy`, and `--quarantine` explicitly change that. Non-book content never has to enter the manifest: `--exclude-dir NAME` skips every directory of that name and `--exclude GLOB` skips matching file names, both repeatable, and the run lists what it left out unless `--quiet` is set. The values are directory names and file-name globs, never paths; an empty or path-shaped value is refused.
2. **Review and sign:** check the manifest and its per-file decisions. If you changed a decision, use `cquarry run approve --manifest FILE` to reconcile the approved set. Then use `cquarry run sign --manifest FILE`. If you edit it after signing, sign it again before importing. `cquarry run verify-seal --manifest FILE` checks the signature without changing anything.
3. **Import:** `cquarry run phase2 --manifest FILE --db "$db" --backup-dir "$backup" --no-download` checks the entire approved set against the reviewed paths and hashes before import. If an input has changed, run phase 1 again and review the new manifest. Bindery (1.36.1 or later) receives copies of the reviewed files for approved repairs, and each repaired copy must match the one phase 1 reviewed. If you upgraded Bindery in between and it repairs a book differently, run phase 1 again. Keep the resulting `FILE.receipt.json` alongside the manifest. Omit `--no-download` to allow eligible books to receive ISBN metadata after import.
4. **Curate:** `cquarry run phase3 --manifest FILE --db "$db" --backup-dir "$backup" --answer-file ANSWERS.json` checks the receipt and takes a database backup and copies of the scoped formats and covers before making changes. Keep Calibre closed through the run. Review the receipt history and validator output if a stage stops partway through.

If reconcile finishes its file work but phase 3 can't accept the evidence, the error prints a `run phase3 --recover-reconcile DB_BACKUP` command. It checks the library against the backup that reconcile took, reads every file back, and adds the missing stage to the receipt. Nothing else is written. Run phase 3 again afterwards to finish validation; books that already have tags are skipped.

### See where a batch stands

```bash
cquarry run status --db "$db"                    # every batch in the library
cquarry run status --manifest FILE               # one batch, stage by stage
cquarry run status --manifest FILE --book 12     # one book at every stage
```

The report ends with the next command to run and any decision it needs from
you. It only reads, so you can run it at any time, including after a crash.
Before phase 1, use `--staged RECEIPT` instead of `--manifest`.

| State | Meaning |
| --- | --- |
| `complete` | Finished, and still true for the files and library as they are now. |
| `accepted` | Finished with a known leftover: a missing ISBN you decided on, a format that can't hold every field, or errors that are only in other books. |
| `deferred` | You put a field off. It doesn't hold up the batch. |
| `skipped` | Left out on purpose, such as a refused duplicate. |
| `pending` | Not run yet, or something changed since it ran. |
| `failed` | Needs fixing. The detail says what. |
| `unknown` | The result can't be told, for example because a tool wasn't available. |

If phase 3 stops partway or you correct something afterwards, continue with
`cquarry run phase3 --manifest FILE --db "$db" --backup-dir "$backup" --resume`.
It leaves the curation alone and runs Bindery and reconcile only for books whose
last result no longer holds. The validator always runs.

For a script or a second reviewer, add `--format json --output review.json`. The
export includes the checksums of the manifest and receipts it was made from.

### Work through a batch in the menu

Run `cquarry` and choose **Intake Batches** under Workflows. It lists the
library's batches; to start a new one, open a folder of books or a staging
receipt. A batch offers only the steps that are possible now:

- **Status** and **Books** show what `run status` knows, and each file's checks.
- **Review the files** puts open questions first. Accept imports a file as it
  is, reject leaves it out, and a file you skip stays open. You see your choices
  before they are saved, and the manifest has to be signed again.
- **Sign the manifest** and **Import the books** list exactly what they cover.
- **Decide the metadata** fills in a [curation plan](#curate-a-batch-from-a-plan)
  field by field. The plan file is saved after every choice, so you can stop and
  open it again later, or finish it in an editor. **Preview and apply** shows
  every change first.
- **Run the remaining stages** and **Archive the original downloads** finish the
  batch.

Every step runs a `cquarry` command and shows it. Steps that write ask for a
yes, and Enter alone means no. The menu doesn't write metadata into downloaded
files or change an imported book's review; use the commands for that.

### Curate a batch from a plan

A plan lets you review and decide everything about a batch before phase 3
writes any of it.

```bash
cquarry run phase3 --manifest FILE --db "$db" --export-plan plan.json
# edit plan.json
cquarry run phase3 --manifest FILE --db "$db" --plan plan.json
cquarry run phase3 --manifest FILE --db "$db" --plan plan.json \
  --apply --expect PLAN_ID --backup-dir "$backup"
```

`original` in the file holds each book's current values. Leave it alone and
fill in `books`:

```json
"12": {
  "title": "Example",
  "decisions": {
    "series": {"action": "set", "value": "Example Cycle"},
    "series_index": {"action": "set", "value": 2},
    "identifiers": {
      "action": "set",
      "value": {"isbn": "9780306406157"},
      "note": "copyright page"
    },
    "publisher": {"action": "clear"},
    "#audience": {"action": "defer", "note": "ask the owner"}
  },
  "rest": "keep"
}
```

`rest` settles every field you didn't list. It is `keep` when you've checked
the current values, or `defer` when you haven't. A book with undecided fields
is refused.

- `set` replaces the whole value, so list all the tags or identifiers you want.
  `clear` empties a field; titles, authors and series numbers can't be cleared.
- A cover needs an absolute path and a checksum:
  `{"path": "/covers/12.jpg", "sha256": "..."}`. The preview and the write
  both check the file.
- A custom series takes `{"name": "Example", "index": 1}`. A rating takes stars
  from 0.5 to 5.
- If a book has no identifiers and you `keep` it that way, add a `note` such as
  `"none printed"`. Without one, `run status` still lists the book as undecided.
- Reading-status and read-date columns aren't in the export and are refused.

The preview lists each change and ends with a plan id. `--apply` needs that id
and refuses if the library, the plan or a cover changed since. All changes
commit together or not at all, and then Bindery, reconcile and validation run
as usual. The receipt keeps each decision, and the next export repeats the
deferred ones.

With `--format json`, a refusal has the same shape as
[`run edit`](#edit-many-books-from-a-file) and adds the codes `wrong_batch`,
`undecided`, `forbidden_field`, `cover_mismatch`, `cascade` and `evidence`.

### Migrating an existing acquisition

A version 1 manifest stays readable. For an import that has yet to run, make
a version 2 manifest in phase 1, review the sources and decisions, and sign
that manifest. For an import that already committed, keep its signed legacy
manifest and review the source-to-book association independently. Pass the
reviewed JSON via `run phase3 --reviewed-associations FILE` alongside the
legacy manifest and backup path. Use each exact approved source path as a
key in `books`. Include every stored format and any registered cover as
`@cover`. Read the library UUID and book UUID using the Calibre database
reader, and use `sha256sum` and the file sizes to confirm the stored bytes.

```json
{
  "schema": "acquisition-association/1",
  "library": {"uuid": "<Calibre library UUID>", "path": "/library/metadata.db"},
  "books": {
    "/incoming/example.epub": {
      "book_id": 123,
      "uuid": "<Calibre book UUID>",
      "artifacts": {"EPUB": {"sha256": "<64 lowercase hex digits>", "size": 123456}}
    }
  }
}
```

For an interrupted phase-2 import, keep the receipt and any import journal.
Re-run the same signed manifest against the same library. The command
recovers committed IDs only after matching the library, book UUIDs, and
installed bytes. If a file changes after the last recorded phase-3 digest,
resolve that discrepancy against the backups before further curation.

The [intake guide](companion-scripts.md) covers individual commands such as `screen`, `check pdf`, `check pdf-pair`, `reconcile`, and `validate`, the old-script migration map, and the optional tools needed for particular formats. For EPUB repairs outside this workflow, see [bindery-cli](https://github.com/VirInvictus/bindery-cli).
