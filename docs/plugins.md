# Plugins

Plugins add tools to `cquarry`. Install them on the command line, then run them
there or from **Plugins** in the interactive menu.

```bash
cquarry plugin add https://github.com/VirInvictus/cquarry-plugins --no-install
cquarry plugin install quality_check
cquarry plugin list
```

## Run a plugin from the menu

Choose **Plugins** under Workflows. Each row shows what the plugin may do and
whether it can run:

| State | Meaning |
| --- | --- |
| `ready` | It only reads the library, or uses the network, and needs no approval. |
| `approved` | You approved this exact version for changing libraries. |
| `needs approval` | Its files changed since then. Choose **Check and approve this version**. |
| `blocked` | It needs a newer CalibreQuarry or cquarry. Details says which. |
| `unreadable` | Its files are missing or damaged. |

Every run is a preview. If the plugin can change the library, you can then
apply that same command: the menu asks for a backup folder outside the library
and a yes. Calibre must be closed. You can also save the preview to a file.

A plugin that describes its verbs gets a form with checked values, where you can
choose books by hand, by search or by virtual library. For other plugins the
menu shows the verb's help and you type the options as on the command line.

Plugins are Python programs that run with your permissions. The approval records
which files you trusted, but doesn't fence the plugin in.

## Describe a plugin's verbs

This part is for plugin authors. Add a `[verbs.NAME]` table to
`cquarry-plugin.toml` for each verb the plugin registers:

```toml
[verbs.retag]
summary = "Replace a tag"
effects = ["library_read", "library_write"]
scope = "required"

[verbs.retag.input]
required = ["new"]

[verbs.retag.input.properties.ids]
type = "array"
items = { type = "integer" }
separator = ","
selects = "ids"

[verbs.retag.input.properties.search]
type = "string"
selects = "search"

[verbs.retag.input.properties.new]
type = "string"
description = "The new tag"

[verbs.retag.input.properties.limit]
type = "integer"
minimum = 1
default = 100
flag = "--max-books"
```

- `effects` lists everything the verb can do: `library_read`, `library_write`,
  `network`, `file_write` and `config_write`. The first three also need the
  capability `read`, `write` or `network`.
- `scope` says whether the verb works on chosen books: `none`, `optional` (all
  books unless some are chosen) or `required`. An option with `selects = "ids"`
  or `selects = "search"` receives the choice.
- An option's `type` is `string`, `integer`, `number`, `boolean` or `array`.
  `enum`, `minimum` and `maximum` limit its values.
- `default` is what the plugin does when the option is left out. The host shows
  it and doesn't pass it on.
- The host passes `--name=value`, with `_` in the name written as `-`. `flag`
  gives another name. A `boolean` is passed as a bare flag when it is on. An
  `array` repeats the flag, or joins its values with `separator`.

If you declare one verb, declare them all: the menu then lists only those. The
host reads the tables without loading the plugin, and refuses a manifest with an
unknown key. CalibreQuarry before 5.12.0 ignores them.
