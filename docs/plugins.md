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

What you declare is binding:

- A verb gets only the capabilities its `effects` need, even if the plugin has
  more. A verb you left out can only read.
- `cquarry plugin verify` fails if the manifest and the plugin's code don't have
  the same verbs.

### Describe what a verb returns

Two more keys make a verb usable as a typed operation:

```toml
[verbs.retag]
version = 2

[verbs.retag.output]
type = "object"
required = ["changed"]

[verbs.retag.output.properties.changed]
type = "integer"
```

`output` is a JSON Schema of the JSON the verb prints. It can use `type`, `enum`,
`minimum`, `maximum`, `minLength`, `maxLength`, `items`, `minItems`, `maxItems`,
`uniqueItems`, `properties`, `required`, `additionalProperties`, `not`, `allOf`,
`oneOf`, `title`, `description` and `default`. Other keywords, `$ref` included,
are refused. Raise `version` when the options or the output change their meaning;
it is 1 if you leave it out.

`cquarry plugin list --format json` then lists the verb under `operations`, with
its input, output, effects and the checksum of the files it describes. A plugin
that isn't approved, has changed, needs another host, or doesn't describe its
output isn't listed; `operations_unavailable` gives the reason. The list is a
description: it doesn't run anything or give permission to.

CalibreQuarry 5.12 refuses manifests with `version` or `output`, so ask for
`calibrequarry = ">=5.13.0"` in `[requires]` when you use them.
