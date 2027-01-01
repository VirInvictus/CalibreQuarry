# Search and reporting

[Back to the README](../README.md) · [CLI reference](cli-reference.md) · [Automation quickstart](automation.md) · [Library maintenance](library-maintenance.md)

Examples use a Unix-style shell. Point `db` at your own Calibre library before running them:

```bash
db="$HOME/Calibre Library"
cquarry --db "$db" --stats
```

`--db` accepts the directory or its `metadata.db`. If omitted, CalibreQuarry checks its saved path and conventional locations, then prompts for a path if running interactively. An explicit `--db` is for that invocation; it doesn't change your saved default. Run `cquarry` for the interactive menu. In the terminal pager, use `/` to find text and `n` or `N` to move between matches. If curses is unavailable, the app can fall back to a plain-text menu.

## Search syntax

Single-quote the whole expression so your shell doesn't interpret operators. Use double quotes inside it for values containing spaces. Substitute the tag, author, or saved search from your own library.

| To find… | Expression |
| --- | --- |
| Unrated books | `rating:false` |
| Books rated at least four stars by an author | `author:"Ursula K. Le Guin" AND rating:>=4` |
| Books under a tag and its dotted descendants | `tags:Fic.Fantasy` |
| Only that exact tag | `tags:=Fic.Fantasy` |
| Books with no cover | `cover:false` |
| Books with PDF as their only format | `formats:PDF AND formats:#=1` |
| Books with more than two formats | `formats:#>2` |
| Books without an ISBN or without any identifiers | `NOT identifiers:isbn:true` or `identifiers:#=0` |
| Books added in the past 30 days | `date:30daysago` |
| Books published after 2015 | `pubdate:>2015` |
| A virtual library or a saved search | `vl:"Sci-Fi Wing"` or `search:"Needs Filtering"` |

Use `AND`, `OR`, `NOT`, and parentheses to combine terms. Spaces between terms imply `AND`. An empty **read** query, `--search ''`, returns the whole library. A blank `--from-search` for a bulk edit is rejected.

Normal text matching is case- and accent-insensitive. `=` means exact; `~` means regular expression. Virtual library names and saved searches are resolved from the library's own definitions. Unknown names and recursive references are reported rather than silently treated as literal text. Query behavior is close to Calibre's but not identical: dotted tags match from the beginning of the tag, regular expressions use Python's `re`, and Calibre template searches (`@...:`) aren't evaluated. Saved-search references are supported.

### Custom columns

`--search` uses the lookup name shown in Calibre's **Add your own columns** settings, prefixed with `#`. `--show-custom` accepts a display name or lookup name, and repeats: each flag adds a column, so one search can project several. Use `cquarry --db "$db" --columns` to see what your library calls each column. Add `--all-fields` to list the built-in fields too, with what each one works with.

```bash
cquarry --db "$db" --search '#reading_status:=Read'
cquarry --db "$db" --search '#reading_status:"=To Read"'
cquarry --db "$db" --catalog --show-custom "Status"
cquarry --db "$db" --search 'tags:SciFi' --format json --show-custom "#source" --show-custom "#audience"
```

Without `=`, `#reading_status:Read` can also match `Reading` and `To Read`.

## Catalogs, audits, and reading reports

```bash
cquarry --db "$db" --wings
cquarry --db "$db" --catalog --wing "Sci-Fi Wing" --show-tags --output scifi.txt
cquarry --db "$db" --all-wings --outdir ./catalogs
cquarry --db "$db" --all-saved-searches --outdir ./saved-search-catalogs
cquarry --db "$db" --catalog --show-id --primary-only
cquarry --db "$db" --recent 10
cquarry --db "$db" --series
cquarry --db "$db" --audit --output audit.csv
cquarry --db "$db" --stats --restrict 'vl:"Sci-Fi Wing"'
cquarry --db "$db" --analytics pace --pace-granularity year
cquarry --db "$db" --analytics genres --genre-depth 2
cquarry --db "$db" --analytics reading
```

- Catalogs group titles by author. Add `--show-id` for Calibre book IDs (it prefixes `--recent` listings too), `--show-tags` to see tags instead of ratings, `--show-author-details` for author sort names and links, or `--plugin-data goodreads_id` for recorded plugin values. `--primary-only` lists each book under its first author.
- Start with `--health` for counts. `--audit` writes the detailed CSV, including missing or low-resolution covers, unrated or untagged books, duplicate groups, series gaps, and discrepancies between the catalog and files on disk. Its catalogue-integrity rows name books whose catalogued path was blanked or whose format rows the reader cannot resolve. `--health --fail-on-findings` is an opt-in exit status for scripted checks.
- To choose duplicate rules, use `cquarry --db "$db" --audit --duplicate-key isbn --duplicate-key fuzzy_title_author --output audit.csv`. The other choices are `title_author` and `format_hash`. Each selected rule reports its own groups and a suggested canonical book ID. `format_hash` reads candidate format files, so it can take longer than metadata-only rules.
- `--restrict` scopes supported reports. For example, scope a stats report to a virtual library or an audit to a dotted tag. It isn't a write selector, and the trash listing stays library-wide.

### Reading the results

A catalog is useful for browsing or feeding other tools; the book IDs it prints refer to this library. The stats report groups formats, ratings, authors, and tags. The series report lists titles by series position and flags gaps. A gap is a prompt to check the series, not proof that a book is missing from your collection.

For detail on a known book, try `--book 42`; it can show identifiers, format files, comments, custom fields, annotations, and recorded reading progress. Other useful starting points are `--info` for a library overview, `--tags` for tag counts, and `--identifierless` for books with no identifiers.

### Filesystem checks

`--health` includes Calibre's twelve filesystem checks, which JSON lists under
`filesystem_checks`. Use `cquarry --health --ignore-names '*.tmp'` to skip
matching names, and repeat the flag for more patterns. A restriction narrows
checks tied to a catalogued book, while global checks still cover the whole
library.

## Virtual libraries

```bash
cquarry --db "$db" --list-all-vls --vl-expressions
cquarry --db "$db" --vl-info "Sci-Fi Wing" --vl-summary
cquarry --db "$db" --vl-report --vl-exclude "Everything Unread"
cquarry --db "$db" --vl-report "Sci-Fi Wing" "Fantasy Wing" --vl-group "Sci-Fi Wing" "Fantasy Wing"
cquarry --db "$db" --vl-compare "Sci-Fi Wing" "Fantasy Wing" --format json
```

- `--list-all-vls` (also `--wings`) marks hidden and startup libraries. A library with 0 books has a valid definition that matches nothing. A broken definition shows its error instead of a count.
- `--vl-info` shows the definition, what it refers to, and what refers to it. It ends with the `--restrict` search that scopes any other report to that library, such as `--stats`, `--facets`, `--health`, `--export` or `--fts`.
- `--vl-report` counts the books in none, exactly one, and several of the libraries you name, or of all of them. Belonging to several is normal, not an error. Leave out views that cut across the others with `--vl-exclude`.
- `--vl-group` lists the books in exactly the libraries you name and in no other selected one. Without a name it lists the books in none.
- Shares are of the books in scope: the whole library, or what `--restrict` allows. The pair list gives each overlap as a share of the first library, of the second, and of both together.
- If a selected definition is broken, the report exits 1. It still counts the valid ones, calls its coverage "at least", and leaves out the counts it can't know.
- `--book ID` also lists the virtual libraries that hold a book.

The TUI's Virtual Libraries screen opens one library to browse, search and report on. Its name and book count stay in every title until you clear the scope. To change definitions, see [Virtual libraries](library-maintenance.md#virtual-libraries).

## Quality of your EPUBs

`--epub-quality` grades EPUB files with [Bindery](https://github.com/VirInvictus/bindery-cli), worst first. It needs the `bindery` command, version 1.43.0 or newer, and changes nothing in the library.

```bash
cquarry --db "$db" --epub-quality --restrict 'tags:Cooking'
cquarry --db "$db" --epub-quality --epub-quality-status graded --epub-quality-limit 20 --epub-quality-details
cquarry --db "$db" --epub-quality --epub-quality-csv quality.csv
cquarry --db "$db" --epub-quality --id 42 --epub-quality-refresh
```

- A book that couldn't be graded says so, with the reason. It never counts as good.
- Grades are kept in `.cq-quality-cache` in the library folder and reused while the file stays the same. After you update Bindery, grades from the older version are marked and counted. Add `--epub-quality-refresh` to grade those books again.
- With `--quiet`, only the book rows print, and `--epub-quality-plan` prints only the path of the plan.
- `--epub-quality-limit` and `--epub-quality-offset` page the list. The CSV always holds every row that `--epub-quality-status` lets through.
- A book marked as a suspected monolith may have all its chapters in one file. `--epub-quality-plan ID` drafts a split for you to review and prints the Bindery commands to run. It doesn't split anything itself. The verb now refuses Bindery older than 1.47.7 (splits before that can lose links between the new files or break their markup) and names the upgrade. The handoff shows how many boundaries it drafted and how many headings were left out, and a document with no boundaries says so plainly instead of printing review steps.

## Relationships between books

`cquarry --db "$db" --relations` shows the relationship catalogue that programs using the [cquarry library](https://github.com/VirInvictus/cquarry) can keep, such as which books are editions of one work. `--relations-book ID` shows one book's entries. Most libraries have no catalogue, and the report then says it is absent.

## Full-text search and exports

```bash
cquarry --db "$db" --fts "the spice must flow"
cquarry --db "$db" --fts-status
cquarry --db "$db" --search 'tags:Fic.Fantasy' --format ai --output fantasy.txt
cquarry --db "$db" --search '' --sort-by=-rating,+id
cquarry --db "$db" --export --format csv --output library.csv
cquarry --db "$db" --search 'date:>=2026-01-01' --exportlt
cquarry --db "$db" --export-annotations --id 42 --format md --output notes.md
```

`--sort-by` accepts comma-separated fields. Prefix a field with `+` for
ascending or `-` for descending. The example lists highest-rated books
first, with ties ordered by ascending book ID. Use `--sort-by=...` when
the first field starts with `-`. The `--desc` flag applies to unprefixed
fields. Common fields are `timestamp` (date added), `pubdate`, `sort` (Calibre's
title sort), `author_sort`, `series` and `rating`. The
[automation quickstart](automation.md#sort-and-page) has an example of each.

`--fields` narrows a search to named fields. Add `comments` to read a
book's stored comments: JSON and CSV carry the HTML as stored, and the
default text listing carries one line of plain text. A drafting agent
calibrating against reference rewrites can run
`cquarry --db "$db" --search 'id:42' --format json --fields id,title,comments`.

Before you edit a group of books, `--summarize` shows what they have in common:

```bash
cquarry --db "$db" --search 'series:"=Hainish Cycle"' --summarize --show-custom '#audience'
```

```text
=== Summary for 'series:"=Hainish Cycle"' (8 books) ===

authors    Ursula K. Le Guin
publisher  [various] (3 distinct) Ace (4), Harper (2), Gollancz (1) [missing: 1/8]
pubdate    [various] (8 distinct) 1966-01-01 to 2000-09-01
has_cover  yes
```

A shared value is printed as it is. Otherwise you see how many different values
there are and how many books have each, or the range for dates and numbers. Add
`--format json` for a script.

To lay out each line yourself, use `--template`, for example
`--template '{title} by {authors}, {pages} pages'`. The
[automation quickstart](automation.md#print-your-own-line-for-each-book) lists
the fields.

`--fts` searches book text rather than metadata. It needs the full-text index built by Calibre. Add `--fmt EPUB` to search one format and `--snippets` to see excerpts. `--fts-status` shows missing or stale entries, extraction errors, whether indexing is turned on, and how far extraction has got. An empty result doesn't rule out unindexed formats.

To know whether an empty result can be trusted, add `--fts-evidence`. It
checks that every indexed file in scope is unchanged since its text was
extracted, and answers `found`, `no_matches` or `inconclusive`, with a status
for each format. It reads whole files, so it refuses more than 500 books. Narrow
the search with `--restrict`, or raise the limit with `--fts-max-books N`:

```bash
cquarry --db "$db" --fts "the spice must flow" --fts-evidence --restrict 'vl:"SciFi"'
```

Whole-library export offers JSON, CSV, and compact `ai` text. Search also offers Markdown. Use `--exportlt` for LibraryThing CSVs rather than a generic CSV export. Annotation export accepts JSON, Markdown, or plain text; use `--id` to limit it to one book. Formats vary by command; check `cquarry --help read` before scripting against an output format.

Use `--output search_results.md` to save a Markdown search report. Without
`--output`, Markdown goes to stdout. Empty search, untagged, and annotation
JSON exports write `[]` to the selected destination.

### Annotations and entity notes

Annotations are the highlights, bookmarks, and notes that e-reader devices
sync into a book. Search them by their text, scope them, and export them:

```bash
cquarry --db "$db" --search-annotations "spice" --snippets
cquarry --db "$db" --search-annotations "spice" --restrict 'tags:Fic.Fantasy'
cquarry --db "$db" --export-annotations --id 42 --format md --output highlights.md
cquarry --db "$db" --export-annotations --id 42 --collection --output book-42.json
```

`--search-annotations` ranks matches best-first over Calibre's annotation
index, so a library Calibre has never indexed has nothing to search. The
collection form writes the `calibre_annotation_collection` v1 envelope that
`cquarry run annotations --import-book 42 --import-format EPUB --import-file
book-42.json` takes back in: the write previews by default, and `--apply`
requires an out-of-library `--backup-dir` with Calibre closed.

Entity notes are a different thing: short documents Calibre attaches to an
author, publisher, tag, or custom-column item, stored in the library's
`.calnotes/notes.db`. List them, read one, and search them:

```bash
cquarry --db "$db" --notes
cquarry --db "$db" --notes-show tags 3
cquarry --db "$db" --notes-show tags 3 --as-html
cquarry --db "$db" --notes-search "narrative" --snippets
```

`--as-html` writes the engine's HTML export: the stored document with its
embedded image references (`calres://...`) inlined as self-contained data
URLs, so the output opens standalone. To point `--notes-show` at the right
item, read the entity's numeric id from the categories listing:
`cquarry --db "$db" --categories --format json` carries an `id` and a `name`
for every author, tag, publisher, and series. Set or remove a note with
`cquarry run notes --set-note FIELD ITEM FILE` and `--remove-note FIELD
ITEM`; both preview by default, and `--apply` demands the same
`--backup-dir` rail as every write verb (Calibre closed).

## View reports in the menu

Run `cquarry` for the menu. It has most of the reports on this page, including
Facets, Categories, Data Files, Library Health and Trash. The book card,
`--epub-quality`, `--relations`, `--summarize` and `--template` are only on the
command line.

Leave the output path blank in Catalog, Search & Export, Content Search, or
Annotations to read the result in the pager. Enter a path to save the report.
Book Detail and Edit Book use the book picker in a curses session. In the text
menu, they prompt for an ID and check it before opening the book. Edit Book can
replace or remove a cover image with the same backup and closed-Calibre checks
as `run cover`.

## When a report doesn't work

- **Wrong library:** `cquarry run config` shows which library is used and why. Give the exact path with `--db`. On a terminal you can also change the library from the interactive menu.
- **Empty virtual library or saved search:** check its spelling and capitalization and quote names that contain spaces. `--wings` lists the virtual libraries CalibreQuarry can see.
- **Database locked:** read commands open the database read-only and can attempt a temporary SQLite snapshot when the library is locked. If that also fails, close Calibre and retry.
- **Unreadable terminal symbols:** use a terminal font with Unicode glyphs. Set `NO_COLOR=1` to disable ANSI colors. For plain automation output, choose an output format supported by the command.

## Sample output

These examples show the shape of the reports, and some are shortened. Column widths, labels, and counts depend on your library and terminal.

### Catalog (`--catalog`)

```
Calibre Library Export: 2026-03-27 19:38 [The Tabletop]
========================================================

[Avery Alder]
-------------
  * The Quiet Year [PDF]

[Emmy Allen]
------------
  * The Gardens of Ynn [PDF]
  * The Stygian Library [PDF]

[Aaron Allston]
---------------
  * Dungeons and Dragons Rules Cyclopedia [PDF] [★★★★☆ 4.0/5]
```

### Statistics (`--stats`)

```
=== Library Statistics (3853 books) ===

Total books: 3853

Formats:
  EPUB    2571  ██████████████████████████
  PDF     1208  ████████████
  DJVU      65
  MOBI       8
  AZW3       3

Ratings:
  ★★★   (3.0)     81  █
  ★★★★  (4.0)   2031  ████████████████████████████████████████
  ★★★★★ (5.0)    135  ██
  Unrated:        1579  (41.0%)

[...]

Tag taxonomy (392 tags):
  NonFic: 276 tags
  Fic: 98 tags
  Gaming: 17 tags

[...]
```

The parts left out here list the top authors, tags, series and publishers, the
languages, the number of missing covers and the newest books.

### Series (`--series`)

```
  A Song of Ice and Fire: 5 of 5 (complete)
  Asian Saga: Chronological Order: 4 of 6 (incomplete)  ⚠ missing: 2, 3
  Aubrey-Maturin: 20 of 20 (complete)
  Discworld: 41 of 41 (complete)
  Parker: 10 of 18 (incomplete)  ⚠ missing: 8, 9, 10, 11, 12, 13, 14, 15
```
