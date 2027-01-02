# Plugins

Plugins add tools to `cquarry`. Install them on the command line, then run them
there or from **Plugins** in the interactive menu.

```bash
cquarry plugin add https://github.com/VirInvictus/cquarry-plugins --no-install
cquarry plugin install quality_check
cquarry plugin list
```

## Manage plugins on the command line

| Command | What it does |
| --- | --- |
| `cquarry plugin add URL` | Registers a Git repository or a local folder and installs its plugins. `--plugin NAME` picks one of several, and `--no-install` only registers. |
| `cquarry plugin install NAME` | Installs a plugin from a registered source. |
| `cquarry plugin list` | Shows sources, versions, approvals and anything that blocks a plugin. |
| `cquarry plugin update NAME` | Fetches the plugin's source and updates it. `--all` updates every source. |
| `cquarry plugin verify NAME` | Runs the plugin's own checks on a scratch library. `--spec FILE` adds yours, as `{"probes": ["VERB ARGS"]}`. |
| `cquarry plugin remove NAME` | Uninstalls a plugin. `--source URL` forgets a source and all its plugins. |
| `cquarry plugin run NAME VERB` | Runs one of its commands. Without a verb it lists them. |

`add`, `update` and `add --force` use the network when the source is a Git URL.
A plugin that can change your library is verified and needs your approval before
it is installed, and again after any change to its files. An update that fails a
check leaves the installed version in place.

Give `remove` and `update` either a name or `--source` or `--all`, not both.
Options for `plugin run` itself go before the plugin's name, and everything after
the name belongs to the plugin:

```bash
db="$HOME/Calibre Library"
backup="$HOME/calibre-backups"
cquarry plugin run --library "$db" quality_check --help
cquarry plugin run --library "$db" --apply --backup-dir "$backup" NAME VERB
```

A run is a preview unless you add `--apply`, which needs Calibre closed and a
backup folder outside the library. Use `--library` or `cquarry --db`, not both.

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

## Write a plugin

A plugin is a folder with a `cquarry-plugin.toml` manifest and a Python module.
The smallest working one is
[`tests/example_echo`](../tests/example_echo/README.md): copy it and change the
names. A repository can hold one plugin at its root or several, each in its own
folder. Ship the Python source for the entry point and any relative
imports. The host compiles that source and ignores Python bytecode caches.

| Key | Meaning |
| --- | --- |
| `schema` | Always `1`. |
| `name` | The same as the folder's name. |
| `version` | Three numbers, such as `0.1.0`. |
| `api_version` | The plugin API it was written for. This host supports 1 through 4. |
| `license`, `description` | Text; both are required. |
| `capabilities` | One or more of `read`, `write` and `network`. |
| `entry` | `module:function`. The function returns the plugin's verbs. |
| `[requires]` | The oldest `cquarry` and `calibrequarry` it works with, each as `">=X.Y.Z"`. |
| `[upstream]` | Where the code comes from. The table is required. |
| `[verify]` | Optional. `probes` lists commands that `plugin verify` runs on a scratch library. |

The [specification](../spec.md#6-the-plugin-system-3940) covers the functions a
plugin can call and the version that added each one.

## Describe a plugin's verbs

This part is for plugin authors too. Add a `[verbs.NAME]` table to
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
