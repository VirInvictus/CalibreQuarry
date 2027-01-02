<p align="center">
  <img src="https://raw.githubusercontent.com/VirInvictus/CalibreQuarry/main/logo.svg" alt="" width="120">
</p>

# CalibreQuarry

CalibreQuarry is a command-line tool and interactive terminal app for managing your [Calibre](https://calibre-ebook.com/) ebook library. Reuse your virtual libraries and saved searches, find passages in Calibre's full-text index, and run read-only audits for duplicates, missing covers, and missing files. Export catalogs and highlights, or use JSON and CSV output in your own scripts. Preview bulk metadata edits, merge duplicate books, and screen EPUB and PDF downloads before import. Rebuild the catalog from per-book metadata backups or keep earlier versions of book files. Optional plugins add tools such as ISBN checks and metadata cleanup to both the CLI and the menu, and you can write your own.

Basic searches and reports read the library database directly and work without Calibre running.

[Install](#install) · [Get started](#get-started) · [Scripting](#use-it-from-a-script) · [Search](#search-and-export) · [Make changes](#make-changes) · [More help](#more-help) · [Project overview](https://virinvictus.github.io/codex/calibrequarry/) · [Tool chooser](https://virinvictus.github.io/calibre-tools/)

## Install

CalibreQuarry requires **Python 3.14 or newer**. The package is `calibrequarry`; the command it installs is `cquarry`.

```bash
uv tool install --python 3.14 calibrequarry
```

Or run `python -m pip install calibrequarry` inside a Python 3.14+ virtual environment.

The examples use a Unix-style shell. CalibreQuarry needs an existing Calibre library, but basic reports and metadata search don't need Calibre running or its command-line tools installed. Operations such as conversion and some intake checks need external tools: `cquarry run config --check-tools` shows which ones work here.

## Get started

Replace the path below with your library folder or its `metadata.db` file.

```bash
db="$HOME/Calibre Library"
cquarry --db "$db" --stats
cquarry --db "$db" --health
cquarry --db "$db" --search 'date:30daysago' --sort-by=-timestamp --limit 20
```

None of these commands change your library. `--stats` includes a total book count. `--health` summarizes problems and Calibre's filesystem checks. For a detailed report, run `cquarry --db "$db" --audit --output audit.csv`.

Run `cquarry` with no arguments to open the interactive menu. Its Display menu includes Virtual Libraries, Facets, Categories, and Data Files, and the Edit Book menu covers the single-book writes including author and title sort keys. Under Workflows, Intake Batches takes a folder of downloads through review, import and curation, and Plugins previews and runs installed plugins. If the CLI picks the wrong library, pass `--db` on the command you run.

<details>
<summary>See a sample statistics report</summary>

<img src="https://raw.githubusercontent.com/VirInvictus/CalibreQuarry/main/docs/screenshots/stats.png" alt="Terminal report showing tags, series, publishers, languages, and recent additions">

</details>

## Use it from a script

Ask for JSON, name the fields you want, and set a limit:

```bash
cquarry --db "$db" --search '' --sort-by=-timestamp --limit 20 --fields id,title,authors --format json
cquarry --db "$db" --search 'tags:Fic.Fantasy' --count
cquarry --help json
```

`cquarry --help json` describes every flag, read mode and `run` command, so a program can check what's supported without opening a library. The [automation quickstart](https://github.com/VirInvictus/CalibreQuarry/blob/main/docs/automation.md) covers paging, sorting, empty results, exit codes, which commands write, and how to give a program only some of your books.

## Search and export

Wrap the whole query in single quotes and use double quotes inside it for values with spaces.

```bash
cquarry --db "$db" --search 'rating:false'
cquarry --db "$db" --search 'author:"Ursula K. Le Guin" AND rating:>=4'
cquarry --db "$db" --search 'rating:false' --format json --output unrated.json
cquarry --db "$db" --export --format csv --output library.csv
```

Sort with `--sort-by`, and put `-` in front of a field for descending order:

```bash
cquarry --db "$db" --search '' --sort-by=author_sort,-pubdate --limit 20
cquarry --db "$db" --search 'series:true' --sort-by=series --limit 20
```

| I want to… | Use |
| --- | --- |
| See one book at a glance | `--show-card ID` |
| Find gaps in series | `--series` |
| See what a group of books has in common | `--search QUERY --summarize` |
| Grade your EPUB files with Bindery | `--epub-quality` |
| List virtual libraries or make a catalog for each | `--list-all-vls` or `--all-wings --outdir ./catalogs` |
| Inspect, compare, or check coverage of virtual libraries | `--vl-info "Wing Name"`, `--vl-compare A B`, or `--vl-report` |
| Run a saved search | `--search 'search:"Search Name"'` |
| Limit a report to part of the library | `--restrict 'vl:"Wing Name"'` on a supported read command |
| Search the text inside books | `--fts QUERY` over Calibre's index. Use `--fmt FORMAT` to narrow the formats or `--snippets` to include excerpts. |
| Browse metadata values and counts | `--facets` or `--categories` |
| Export highlights and notes | `--export-annotations --format md --output highlights.md` |
| Search highlights by their text | `--search-annotations QUERY --snippets` |
| See recorded relationships between books | `--relations` |
| Read the notes Calibre attaches to authors and tags | `--notes`, then `--notes-show FIELD ITEM_ID`; the [annotations and notes walkthrough](https://github.com/VirInvictus/CalibreQuarry/blob/main/docs/search-and-reporting.md#annotations-and-entity-notes) covers ids, exports, and edits |

A couple of search details worth knowing: `tags:Fic.Fantasy` matches that tag and its dotted children; `tags:=Fic.Fantasy` matches only that tag. For a custom column, use its lookup name, for example `#reading_status:=Read`. That exact match excludes `Reading` and `To Read`. Calibre's template searches aren't evaluated here.

## Make changes

- **Single-book edits can write immediately.** Don't use `--set-title`, `--set-authors`, or similar flags to preview an edit. Close Calibre first and keep a backup of your library.
- **For bulk or schema changes**, review the dry run before adding `--apply`. Adding `--preview` to the dry run executes it against an isolated snapshot and shows exactly what would change: old/new values per book, cascaded ids, and the file moves queued behind the scenes. Nothing is written. Applying those changes requires Calibre closed and a database backup directory outside the library. A backup of `metadata.db` isn't a backup of your book files.
- **To give many books their own values**, export them with `run edit --export plan.json`, edit the file, and preview or apply it with `run edit --plan plan.json`. See [Edit many books from a file](https://github.com/VirInvictus/CalibreQuarry/blob/main/docs/library-maintenance.md#edit-many-books-from-a-file).
- **For conversion, file operations, and imports**, check the specific command's help. The acquisition workflow uses a reviewed, signed manifest for import rather than an `--apply` switch. Use `run approve` to rebuild the approved set from reviewed verdicts before signing. Review changed source files in a fresh manifest. Keep the import receipt beside the manifest for curation, and supply an out-of-library backup directory to phase 2 and phase 3. See `cquarry --help run` for the sequence and the [intake guide](https://github.com/VirInvictus/CalibreQuarry/blob/main/docs/companion-scripts.md) for setup and file checks.
- **To add a few book files without that review**, use [`run add`](https://github.com/VirInvictus/CalibreQuarry/blob/main/docs/library-maintenance.md#add-books-directly).
- **To rename a tag or build a value from other fields** on some of your books, use `--batch-rename-tag OLD NEW`, `--batch-set-template FIELD TEMPLATE`, or `--batch-set-column-template LABEL TEMPLATE` for a custom column, with the same preview.
- **To merge two copies of a book**, use `run merge`. Highlights, bookmarks and extra files come along. Add `--merge-missing` to keep the tags, identifiers and other details that only the duplicate has.
- **To keep old versions of your files**, use [`run versions`](https://github.com/VirInvictus/CalibreQuarry/blob/main/docs/library-maintenance.md#keep-versions-of-a-books-files). `--preservation-store FILE` on `run phase2`, `run flush` and `run recover` records each change with checksums.
- **To manage book files**, use `run data-files` for supplemental files. Use `run trash` to inspect entries, copy them out with `--copy-to`, restore with `--restore`, or delete with `--delete`. Conversion and polishing support `--save-original` and `--restore-original`.

## Intake tools

Run `cquarry stage plan ~/Downloads --workspace ~/intake --output plan.json`
to see which downloads are ready, and `cquarry stage apply plan.json` to copy
them into a dated folder. Unfinished files are held back, and a receipt maps
each copy to its original.

Run `cquarry stamp intake DIR` to preview title and author stamps from
incoming EPUBs and PDFs, plus a single valid ISBN edition from each EPUB's
package metadata. Use `--apply --backup-dir DIR` to stamp the previewed files.

Use `cquarry stamp evidence FILE --out REPORT.json` to collect metadata and
ISBN evidence before stamping. The report pairs printed ISBN labels with
their values so you can distinguish ebook and print evidence. It checks
the end of an EPUB or PDF when
the front yields no ISBN. The [intake guide](https://github.com/VirInvictus/CalibreQuarry/blob/main/docs/companion-scripts.md)
covers the full set of checks and stamp commands.

## Plugins and related tools

Optional [cquarry-plugins](https://github.com/VirInvictus/cquarry-plugins) adds tools for ISBN checks, duplicates, and metadata cleanup. Use `cquarry --help plugin` to get started, or read [the plugin guide](https://github.com/VirInvictus/CalibreQuarry/blob/main/docs/plugins.md). The plugin commands are `add`, `list`, `install`, `remove`, `update`, `verify`, and `run`. [bindery-cli](https://github.com/VirInvictus/bindery-cli) handles EPUB repair. If you're writing Python code against a Calibre library, use the separate [cquarry library](https://github.com/VirInvictus/cquarry).

## Engineering reference

CalibreQuarry separates library inspection from explicit mutation, with database access provided by [cquarry](https://github.com/VirInvictus/cquarry).

- [Specification](https://github.com/VirInvictus/CalibreQuarry/blob/main/spec.md) and [programmer contracts](https://github.com/VirInvictus/CalibreQuarry/blob/main/docs/programmer-contracts.md) document current behavior and compatibility. [Earlier contract notes](https://github.com/VirInvictus/CalibreQuarry/blob/main/docs/contract-notes.md) record the release history.
- [CLI reference](https://github.com/VirInvictus/CalibreQuarry/blob/main/docs/cli-reference.md) and [maintenance guide](https://github.com/VirInvictus/CalibreQuarry/blob/main/docs/library-maintenance.md): operational interfaces.
- [Regression tests](https://github.com/VirInvictus/CalibreQuarry/tree/main/tests) cover search, reporting, schema writes, and command behavior. Run `./run_tests.sh` with the package dependencies installed. Pass a database path, or set `CQUARRY_SMOKE_DB`, to add a few read-only CLI smoke checks. The suite runs without a Calibre library configured.

## Interactive book picker

Use `cquarry --pick` to filter and mark books interactively and send the
selected IDs to another command, which reads them with `--ids -` or `--book -`.
Tab marks a book, Enter confirms, and Esc cancels. Add
`--restrict 'tags:Unread'` to scope the list, `--pick-field path` to emit one
absolute format path per book, or `--template` to choose what each line says.
The mouse works too: click a row or its `[ ]` box, and click the hints at the
bottom.

```sh
cquarry --pick | cquarry --book -
cquarry --pick --template '{authors}: {title} ({pubyear})'
cquarry --from-pick --batch-add-tag "Read next" --preview
```

`--from-pick` opens the same screen to choose the books for a batch edit.

## Tab completion

`cquarry run completion` prints a script for your shell. Save it where the shell looks for completions, then open a new terminal:

```bash
# bash
mkdir -p ~/.local/share/bash-completion/completions
cquarry run completion bash > ~/.local/share/bash-completion/completions/cquarry
# fish
cquarry run completion fish > ~/.config/fish/completions/cquarry.fish
# zsh: a folder that is in your fpath
cquarry run completion zsh > ~/.zfunc/_cquarry
```

It completes commands, flags and fixed values. Run it again after an update to pick up new flags. For bash you also need the `bash-completion` package.

## More help

```bash
cquarry --help
cquarry --help read
cquarry --help examples
cquarry run --help phase2
```

- [Automation quickstart](https://github.com/VirInvictus/CalibreQuarry/blob/main/docs/automation.md): JSON output, paging, exit codes, and what each kind of command writes.
- [Search and reporting](https://github.com/VirInvictus/CalibreQuarry/blob/main/docs/search-and-reporting.md): query syntax, catalogs, exports, and sample output.
- [Book card](https://github.com/VirInvictus/CalibreQuarry/blob/main/docs/book-card.md): `--show-card` and its settings.
- [Library maintenance](https://github.com/VirInvictus/CalibreQuarry/blob/main/docs/library-maintenance.md): edits, backups, conversion, and reviewed imports.
- [CLI reference](https://github.com/VirInvictus/CalibreQuarry/blob/main/docs/cli-reference.md) and [intake guide](https://github.com/VirInvictus/CalibreQuarry/blob/main/docs/companion-scripts.md)
- [Release notes](https://github.com/VirInvictus/CalibreQuarry/blob/main/patchnotes.md) and [issue tracker](https://github.com/VirInvictus/CalibreQuarry/issues)

If a database is locked, CalibreQuarry can try a read-only snapshot for reports. If the read still fails, close Calibre and retry. If full-text search has no index to read, enable indexing in Calibre first.

## Support

If CalibreQuarry is useful to you and you'd like to chip in:

- liberapay · [liberapay.com/bdkl](https://liberapay.com/bdkl/)
- bitcoin
  ```
  bc1qkge6zr45tzqfwfmvma2ylumt6mg7wlwmhr05yv
  ```
