# Automation quickstart

[Back to the README](../README.md) · [Search and reporting](search-and-reporting.md) · [CLI reference](cli-reference.md) · [Library maintenance](library-maintenance.md)

Install the package `calibrequarry`; the command is `cquarry`. Pass the library explicitly in scripts, so a saved default can't change which one you read. `--db` takes the library folder or its `metadata.db`.

```bash
db="$HOME/Calibre Library"
cquarry --db "$db" --health --format json
cquarry --db "$db" --search '' --sort-by=-timestamp --limit 20 --fields id,title,authors --format json
```

## Find out what's supported

```bash
cquarry --help json
cquarry --help read
cquarry run --help phase2
```

`--help json` opens no library and changes nothing. Its `read_modes` map has one entry per read mode:

| Key | Meaning |
| --- | --- |
| `flag` | The flag that selects the mode. Look it up in `groups` for its value type and choices. |
| `formats` | The `--format` values it accepts. Empty means it takes none. |
| `output` | Whether `--output` works: `any`, `with --format json`, or `never`. |
| `default_output` | Where the report goes without `--output`: `stdout`, a file, or a folder. `{format}` stands for the chosen format, or `txt`. |
| `modifiers` | The flags that change this mode. `only_with` names the variant that takes the flag, and `excludes` names flags it can't be used with. |
| `combines_with` | Other modes it can be used with. Any other pair is a usage error. |
| `restrict` | Whether `--restrict` narrows it, with the reason when it doesn't. |
| `exits` | What each exit code means. |
| `read_only` | Always `true`: a read mode never writes to `metadata.db` or a book. |

`run.verbs`, `plugin` and `intake` describe the other commands.

### One description per operation

```bash
cquarry --help operations
```

This prints one JSON entry for every read mode, write flag, `run` command and intake command, in the same form. It opens no library and runs nothing.

| Key | Meaning |
| --- | --- |
| `id`, `version` | A stable name such as `read.search` or `run.phase2`. The version changes when the meaning of the input or the result does. |
| `surface` | `cli` is a command line. `scoped` is a [typed read of chosen books](#give-a-program-only-some-books). |
| `effects` | Everything the operation can touch with some set of options: `library_read`, `library_write`, `file_write`, `config_write`, `network` and `interactive`. |
| `input` | A JSON Schema of the options. `x-flag` is the flag for each one, and `null` marks an argument without a flag. |
| `needs` | What has to be true before it writes. |
| `result` | The exit codes for a `cli` operation, or the possible `statuses` of a `scoped` one. |

The schema has the types, choices and conflicts that the argument parser knows. The command checks more when it runs, so exit 2 is still possible. Exit codes are all that a `cli` operation promises about its result.

`cquarry plugin list --format json` has the same entries for installed plugins, under `operations`. When there are none, `operations_unavailable` says why. See [Describe a plugin's verbs](plugins.md#describe-a-plugins-verbs).

## Count, list and page

```bash
cquarry --db "$db" --search 'rating:false' --count
cquarry --db "$db" --search 'rating:false' --ids-only
cquarry --db "$db" --search 'rating:false' --ids-only --format json
cquarry --db "$db" --search 'rating:false' --sort-by=id --limit 100 --offset 100 --fields id,title --format json
```

`--count` ignores the page and prints the full total. When you page with `--offset`, sort by something unique such as `id`, or end the sort with it. A page past the end is empty.

To use the result as the target of another command, pipe it into `--ids -`:

```bash
cquarry --db "$db" --search 'rating:false' --ids-only | cquarry --db "$db" --ids - --batch-add-tag "Unrated"
cquarry --db "$db" --search 'rating:false' --ids-only | cquarry run edit --db "$db" --ids - --export plan.json
```

`-` also works with `--book` and with the `--ids` of every `run` verb. IDs can be on separate lines or separated by commas or spaces. When the input is empty or isn't a list of IDs, the second command exits 2 and writes nothing.

## Print your own line for each book

`--template` prints one line per book, for `--search`, `--recent` and `--pick`:

```bash
cquarry --db "$db" --search 'tags:SciFi' --sort-by=id --template '{id}\t{authors}\t{title} ({pubyear})'
```

The fields are `id`, `title`, `authors`, `author_sort`, `series`, `series_index`, `tags`, `formats`, `languages`, `publisher`, `pubdate`, `pubyear`, `added`, `modified`, `rating`, `stars`, `pages`, `identifiers`, `uuid`, and `#label` for a custom column. A missing value is blank. `\t` is a tab, `\n` a new line, and `{{` a brace. A width can follow the name: `{id:>6}`, or `{title:<40.40}` to cut the title at 40 characters.

Tabs and line breaks inside a value become spaces, so the columns hold. A template replaces the other options that decide what a line shows, such as `--format`, `--fields` and `--show-id`; using both exits 2. An unknown field also exits 2.

## Sort and page

| Order | Flag |
| --- | --- |
| Date added, newest first | `--sort-by=-timestamp` |
| Publication date, newest first | `--sort-by=-pubdate` |
| Calibre's title sort | `--sort-by=sort` |
| Author sort | `--sort-by=author_sort` |
| Series, then position in the series | `--sort-by=series` |
| Author, then newest publication, then ID | `--sort-by=author_sort,-pubdate,id` |

Use the `=` form so a leading `-` isn't read as another flag. `cquarry --columns --all-fields` lists every field, with `sortable` in its JSON.

## Check which library and settings are used

```bash
cquarry run config --format json
```

It reports the library a command would open and where that came from: `--db`, the saved settings or a default location. It also names the settings file, plugin folder, theme and editor. It opens no library and saves nothing, unlike the first normal command, which saves the library it finds. When there is no library, `library.path` is `null`, `library.problem` says why, and the exit code is still 0.

To see which optional tools work, add `--check-tools`:

```bash
cquarry run config --check-tools
```

It runs Calibre's tools, Bindery and the PDF and DJVU tools once each, and looks for Pillow. Every tool gets a status (`ok`, `missing`, `outdated` or `error`), its path and version, and the commands that need it. A missing tool only affects those commands, so the exit code is 0. In JSON the list is under `tools`.

## Empty results and exit codes

No match is a successful search. These all exit 0:

| Search output | When nothing matches |
| --- | --- |
| `--count` | `0` |
| `--ids-only`, `--template` | no output |
| `--summarize --format json` | `"books": 0` and an empty `fields` |
| `--ids-only --format json`, `--format json` | `[]` |
| `--format csv` | the header row on stdout or in the output file, and a message on stderr |
| text, Markdown | no output on stdout, and a message on stderr |

Exit 1 means the library or the search expression couldn't be read. Exit 2 means the flags were wrong. Some modes give 1 another meaning: `--health --fail-on-findings` exits 1 when it finds problems, and `--book ID` exits 1 when that book doesn't exist. Read data from stdout and messages from stderr.

## Give a program only some books

`--restrict` narrows a report. It isn't a safety boundary: the program that runs `cquarry` can still read everything. To hand a few books to a program that shouldn't see the rest, for example an assistant that calls tools, open a scope in your own Python code and pass on only the answers:

```python
from cquarry_cli.scoped import ScopedLibrary

with ScopedLibrary(library, search="tags:Fic.Fantasy") as scope:
    answer = scope.run("books.list", {"fields": ["title", "authors"], "limit": 10})
```

You choose the books with exactly one of `uuids`, `ids`, `search` or `virtual_library`. The program behind it gets three operations:

| Operation | What it answers |
| --- | --- |
| `scope.describe` | How many books there are and which fields can be read. |
| `books.list` | A page of books, optionally only those where one field contains a text. |
| `books.get` | One book, by the `handle` that a list returned. |

- An answer has a `status`, `data` and `problems`. The statuses are `clean`, `partial` (some books have left the scope), `not-found`, `refused` (nothing was read), `stale` (the book or library changed) and `failed`.
- The scope can only shrink. If the library changes, the books are chosen again, and only those that were in it from the start stay.
- Answers never contain book IDs, paths or other books. A handle works only in the scope that gave it out.
- Descriptions, ratings, identifiers and the date added are left out unless you name them in `fields=`. Paths, covers, notes, annotations, full text and custom columns can't be read at all.
- A page has up to 100 books. Text longer than 4,000 characters is cut, and `cut` names the fields.

Keep the `ScopedLibrary` object and the library's location in your own process. The scope checks requests; it can't hold back code that runs next to it, or a program that can open the library itself. The text it returns comes from book metadata, so treat it as data and never as instructions.

## Know what writes

| Commands | What they do |
| --- | --- |
| Read modes (`--search`, `--health`, `--stats`, `--export` and the rest) | Never change the database or a book. They write the report files you name, and `--epub-quality` keeps its grades and draft plans in `.cq-quality-cache` and `.cq-quality-work` in the library folder. |
| Single-book flags (`--set-title`, `--add-tag` and similar) | **Write immediately.** There's no preview. |
| Bulk and schema changes (`--batch-*`, `--vl-add` and similar) and most `run` commands | Preview unless you add `--apply`. Library writes also need `--backup-dir` outside the library, and Calibre closed. |
| `run status`, `run config`, `run completion`, `run verify-seal`, `run cover-duplicates` | Only report. `run status` writes a file if you give it `--output`. |
| `run phase1`, `run approve`, `run sign` | **Write the batch manifest immediately.** They don't change the library. |
| `run versions` | `--init`, `--acquire`, `--set-role` and `--restore` **write immediately**, to folders outside the library. |
| `run add` | Import book files without a review. Preview unless you add `--apply`. |
| `run phase2` and `run phase3` | Import and curate from a manifest you reviewed and signed. There's no `--apply`, except for a [curation plan](library-maintenance.md#curate-a-batch-from-a-plan). |

Review the preview before you add `--apply`; don't add it to every command.

To give many books their own values in one transaction, export a plan, edit it and apply it. See [Edit many books from a file](library-maintenance.md#edit-many-books-from-a-file).

Titles and tags can contain quotes, `$` and backticks. Pass them as separate arguments from your program rather than building a shell command:

```python
import json
import subprocess

result = subprocess.run(
    ["cquarry", "--db", library, "--search", f'authors:"={author}"', "--format", "json"],
    capture_output=True,
    text=True,
    check=True,
)
books = json.loads(result.stdout)
```

An author name that contains a double quote needs it escaped as `\"` inside the search expression.
