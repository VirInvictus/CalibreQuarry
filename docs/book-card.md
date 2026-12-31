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
or use `--output FILE`. It can also
show [the book's cover](#show-the-cover).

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

## Show the cover

In Kitty and Ghostty, the card shows the book's cover to the right of the text.
There is nothing to install or turn on:

```bash
cquarry --show-card 1234
```

The terminal has to be wide enough for the card and the cover side by side, 106
columns with the default settings. In a narrower one you get the card without
the cover; make the card narrower with `width` to fit both.

In other terminals, and inside tmux, screen, Zellij or SSH, you get the text
alone and one line on stderr that says why. If your setup does pass Kitty
graphics through, ask for the cover:

```bash
VIR_TUI_IMAGES=1 cquarry --show-card 1234
```

The cover is part of the text, so it scrolls with the card. Files written with
`--output` and piped output never contain one.

To turn covers off, set `"cover": "off"`, or `VIR_TUI_IMAGES=0` for every program
that uses it. Do that in a Kitty older than 0.28, which shows stray characters
instead. The default, `auto`, shows a cover when it can. The cover comes from your library, never from the network, and the book
isn't changed.
