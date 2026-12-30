# CalibreQuarry CLI reference

Run `cquarry --help` for the overview below. Add a topic for the relevant flags
and examples: `cquarry --help read|write|set|run|plugin|intake|examples|all|json|operations`.
For an individual operation, use `cquarry run --help VERB`, for example
`cquarry run --help phase2`. The `json` topic describes the CLI for scripts.
Its `plugin.verb_details` map lists each plugin command's flags.
Its `read_modes` map lists what each read mode accepts; the
[automation quickstart](automation.md) explains the fields.

## Command overview

This is what `cquarry --help` prints. `cquarry --help all` prints every flag.

```
cquarry - Calibre library toolkit: catalog, stats, audit, export,
the acquisition run pathway, and headless Calibre verbs.

usage: cquarry [--db DB] [--restrict SEARCH] MODE [mode flags]
       cquarry run VERB [verb flags]

modes (pick exactly one):
  --catalog                 Build a text catalog
  --all-wings               Generate catalogs for all virtual libraries
  --all-saved-searches      Generate a catalog per saved search (the --all-wings analog;
                            files land in --outdir, one per search, scoped by --restrict
                            when given)
  --stats                   Show library statistics
  --epub-quality            Report each scoped book's EPUB technical quality (Bindery's
                            grade, dimensions, recommendations), worst first; requires
                            the optional bindery CLI, caches reports by content digest
                            outside the book tree, and never writes
  --relations               Project cquarry's opt-in bibliographic relationship
                            catalogue (the .calrelations sidecar): store identity, the
                            bounded graph, and per-book dossiers with --relations-book.
                            Read-only; reviewed relationships are written by cquarry's
                            own verbs, never here
  --analytics {author,pace,tags,genres,overlap,reading}
      Extended analytics and visualizations (reading: status funnel and finish dates
      from #reading_status/#date_read; read-only)
  --audit                   Report issues (untagged, unrated, series gaps, conversion
                            overrides)
  --pick                    Filter and select books interactively, then print one result
                            per line
  --health                  One-shot health digest: the audit's finding counts in a
                            short form (composes with --restrict and --format json;
                            always exit 0 unless --fail-on-findings)
  --recent [RECENT]         Show N most recent books by added timestamp (default: 20;
                            --format json emits the slim rows)
  --series                  List all series with completeness and gap detection
  --export                  Export library to JSON, CSV, or AI format
  --search QUERY            Show/export books matching a Calibre search expression
                            (prints to stdout unless --output is given; empty query =
                            whole library). Supports custom grouped-search terms
                            (GroupName:query), annotations: full-text, --sort-
                            by/--desc/--limit/--offset, --fields, --count, and --ids-
                            only modifiers
  --facets [QUERY]          Show per-field facet counts over QUERY (or the whole
                            library; composes with --restrict, --facet-fields, and
                            --format json|csv)
  --categories              List tag-browser categories with book counts and average
                            ratings (composes with --restrict, --category-sort, and
                            --format json|csv); skip empty search_expression values
                            because an empty query matches the whole scope
  --fts QUERY               Full-text content search over Calibre's full-text-search.db
                            sidecar (what the books' text actually says, not metadata).
                            Case- and accent-folded; composes with --restrict, --fmt,
                            and --snippets; --fts-evidence reports whether the answer
                            can be trusted. Prints an index-staleness summary after the
                            matches unless --quiet
  --fts-status              Report FTS index staleness only: never-indexed formats,
                            indexed-empty documents, stale entries queued for re-index,
                            and extraction errors
  --wings/--list-all-vls    List every virtual library with its book count
  --vl-info NAME            Inspect one virtual library: definition, what it refers to
                            and what refers to it, its books, and recent additions
  --vl-report NAME ...      Coverage, exclusive books and overlaps for these virtual
                            libraries (all of them without a name)
  --vl-compare A B          Compare two virtual libraries: books in both, only in A,
                            only in B
  --vl-export               Write every definition and the sidebar layout as JSON for
                            --vl-import
  --tags                    Dump every tag with its book count
  --notes [FIELD]           List entity notes from .calnotes/notes.db (colname, item,
                            display name, timestamps); give a FIELD to list only that
                            field's notes; orphaned notes show with no name. Library-
                            shape: --restrict refuses it
  --notes-show FIELD ITEM_ID
      Print one note's document (the engine's plain-text export); --as-html emits the
      engine's HTML export, with calres:// attachments inlined as data URLs
  --notes-search QUERY      Case- and accent-folded scan over the notes' searchable text
                            (--field scopes to one field, --snippets attaches context).
                            Library-shape: --restrict refuses it
  --identifierless          List books with no identifiers (id and title; the curation
                            queue for Calibre-Companion style lookups)
  --trash                   List the library's .caltrash entries (what run merge moved
                            aside): category, book id, age, files; library-shape, so
                            --restrict does not scope it
  --show-card BOOK_ID       Show one book as a card: title, series, authors and the
                            formatted description. More fields come from the book_card
                            section of the configuration file or --card-fields; --book
                            has the full record
  --book [BOOK_ID[,BOOK_ID...]]
      Show the full record for one book or a comma-separated list (- reads the ids from
      standard input): identifiers, format files, cover, comments, custom columns,
      annotations, reading progress. --format json emits the machine-readable dossier.
      With --untagged, give no ids to select every untagged book (also a standalone
      mode)
  --entities KIND           List an entity class with book counts
                            (authors/series/publishers include sort and link columns)
  --reading-progress        Show per-device reading positions with progress bars, newest
                            first
  --columns                 List custom columns: type, editability, enum values
  --info                    Library dossier: identity, wings + expressions, saved
                            searches, @Name user categories, grouped search terms,
                            feeds, sync queues
  --exportlt                Export to LibraryThing CSV format (can be used alone or with
                            --search)
  --export-annotations      Dump e-reader highlights/bookmarks/notes as JSON, Markdown,
                            or plain text (filterable with --id, --user, --kind,
                            --style, --sort-by-cfi)
  --search-annotations QUERY
      Ranked FTS5 search over the library's annotation index (raw FTS5 MATCH syntax;
      best first). Filter with --id, --user, --kind, --user-type; --snippets attaches
      context; --no-stemming searches exact word forms; composes with --restrict and
      --search
  --format-stats            Show per-format book counts and total bytes

scoping:
  --db DB                   Path to Calibre metadata.db, or the library directory
                            containing it (auto-detected if omitted)
  --restrict SEARCH         Scope every read mode to books matching this search
                            expression (or `vl:Name` for a virtual library): stats,
                            audit, analytics, exports, catalogs, and the rest compute
                            over the restricted set only. Refused with write verbs, the
                            run verbs, --relations, --vl-export, --show-card, the
                            --notes family, and --book/--id
  --wing WING               Catalog a virtual library wing (other read modes use
                            --restrict)

also:
  write verbs   --set-title, --add-tag, ... per-book edits            (see: --help write)
  set writes    --from-search/--ids + --batch-* edits          (see: --help set)
  run VERB      the acquisition pathway + headless calibre verbs   (see: --help run)
  intake       audit, check, screen, stage, reconcile, validate, stamp   (see: --help intake)
  cquarry (no arguments)        the interactive TUI

exit codes: 0 clean, 1 findings (mode-dependent) or a failed apply/live-Calibre refusal, 2 usage.

deep dives:
  cquarry --help read|write|set|run|plugin|intake|examples|all|json|operations
  cquarry --version
  cquarry run --help VERB        e.g. run --help phase2

example:
  cquarry --catalog --wing "The Tabletop" --show-tags --db ~/Calibre/metadata.db
```
