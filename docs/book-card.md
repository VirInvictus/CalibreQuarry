# Book card

`cquarry --show-card ID` shows one book the way you'd look at it when picking
something to read. It never changes the library and never uses the network.

```text
╔══════════════════════════════════════════════════════════════╗
║ The Long Way                                                 ║
║ Roads · Book 2                                               ║
║ Ann Author & Bo Writer                                       ║
║                                                              ║
║ ABOUT                                                        ║
║ A family drives north with a cookbook and no map.            ║
║                                                              ║
║ - Forty recipes                                              ║
║ - One reliable car                                           ║
╚══════════════════════════════════════════════════════════════╝
```

In a terminal, the description keeps its bold, italic, underlined and struck
text. Lists, headings, quotes and paragraphs keep their shape everywhere. The
card follows `--theme` and `NO_COLOR`, and it has no colors when you redirect it
or use `--output FILE`. Covers aren't shown yet.

For the full record with file paths, checks and annotations, use `--book ID`.

## Choose what it shows

The title, series, authors and description are always there. Everything else is
off until you ask for it, and a field without a value takes no space.

For one run, name the fields:

```bash
cquarry --show-card 1234 --card-fields publisher,tags,pages,#audience
cquarry --show-card 1234 --card-fields all
```

To keep a choice, add a `book_card` section to `~/.config/cquarry/config.json`,
next to `db_path`. This example has every setting at its default. Change
`false` to `true` for the fields you want, and leave out what you don't change.

```json
{
  "book_card": {
    "fields": {
      "publisher": false,
      "published": false,
      "tags": false,
      "rating": false,
      "languages": false,
      "pages": false,
      "formats": false,
      "size": false,
      "identifiers": false,
      "progress": false,
      "added": false,
      "id": false
    },
    "columns": [],
    "cover": "auto",
    "width": 78,
    "description_lines": 20
  }
}
```

- `columns` lists custom columns by lookup name, such as `["#audience", "#status"]`.
  A column that a library doesn't have is skipped with a note.
- `width` is the widest the card gets, from 24 to 200. In a narrower terminal
  the card shrinks to fit.
- `description_lines` is where a long description is cut. Add `--card-full` to
  read all of it.

A setting that can't be used stops the command with exit code 2 and a message
that names it. `--card-fields` replaces the configured fields and columns for
that run; `none` shows only the core card.

## The optional terminal cover

On a Kitty-graphics terminal (Ghostty and Kitty), `--show-card` can render the
book's actual local cover above the card. The `cover` setting is `auto` by
default: the cover renders when the terminal said yes -- vir-tui's gates
require the explicit `VIR_TUI_IMAGES=1` enable, an interactive stdout, and no
live curses session -- and stay text-only everywhere else. Set `"cover":
"off"` to never render. The image is placed once and left to the terminal
(it is a one-shot view; scrolling or clearing removes it). Covers travel as
PNG through vir-tui's Kitty backend; converting the library's JPEG cover is
done by an optional Pillow adapter -- without Pillow installed the card
quietly stays text-only. Covers are never fetched and the book is never
modified.
