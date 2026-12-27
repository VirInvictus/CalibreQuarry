"""Installed plugins in the menu (#382).

It finds, checks and runs what ``cquarry plugin`` runs, as the same commands.
A plugin that isn't approved in its present form is never loaded from here.
"""

from __future__ import annotations

import shlex

from cquarry.db import CalibreDB
from vir_tui import (
    CancelledError,
    ask,
    confirm,
    notify,
    prompt_out,
    session_screen,
    tui_page,
)

from cquarry_cli.output import open_output
from cquarry_cli.picker import pick_books
from cquarry_cli.plugins import verbs as plugin_verbs
from cquarry_cli.plugins.gates import PluginContext
from cquarry_cli.plugins.harness import load_plugin, payload_hash, verify
from cquarry_cli.plugins.schema import Verb
from cquarry_cli.plugins.store import StoreError
from cquarry_cli.tui_common import (
    ask_backup_dir,
    authorize,
    choose,
    menu,
    run_command,
)

_NONE = (
    "No plugins are installed.\n\n"
    "Add a source and install from it on the command line:\n\n"
    "  cquarry plugin add https://github.com/VirInvictus/cquarry-plugins\n"
    "  cquarry plugin install NAME"
)


def _label(row) -> str:
    if row.manifest is None:
        return f"{row.name}: {row.state}"
    return f"{row.name} {row.manifest.version}: {row.state}"


def _vl(name: str) -> str:
    quoted = name.replace("\\", "\\\\").replace('"', '\\"')
    return f'vl:"{quoted}"'


def browse(_db: CalibreDB, db_path: str) -> None:
    last = 0
    while True:
        try:
            rows = plugin_verbs.installed_plugins()
        except StoreError as exc:
            notify(f"The plugin registry can't be read: {exc}")
            return
        if not rows:
            notify(_NONE)
            return
        pick = choose("Plugins", [_label(row) for row in rows], last)
        if pick is None:
            return
        last = pick
        if rows[pick].error is not None:
            notify(f"{rows[pick].name} can't be read: {rows[pick].error}")
            continue
        try:
            plugin = _Plugin(rows[pick].name, db_path)
            menu(plugin.title, plugin.actions, plugin.hint)
        except CancelledError:
            continue


class _Plugin:
    def __init__(self, name: str, db_path: str) -> None:
        self.name = name
        self.db_path = db_path
        self.row = None
        self.loaded: tuple[str, list[str] | None] = ("", None)

    def title(self) -> str:
        return _label(self.row)

    def hint(self) -> str:
        return self.row.floor_error or self.row.manifest.description

    def actions(self) -> list[tuple]:
        self.row = next(
            (r for r in plugin_verbs.installed_plugins() if r.name == self.name), None
        )
        if self.row is None or self.row.error is not None:
            raise CancelledError
        rows = [("Details", self.details)]
        if self.row.floor_error is not None:
            return rows
        if self.row.re_gated:
            return [*rows, ("Check and approve this version", self.approve)]
        for name in self.verbs():
            if verb := self.row.manifest.verbs.get(name):
                rows.append((name, self._form(verb)))
            else:
                rows.append((name, lambda name=name: self.free(name)))
        return rows

    def verbs(self) -> list[str]:
        """The declared verbs, or the ones the approved code registers."""
        manifest = self.row.manifest
        if manifest.verbs:
            return list(manifest.verbs)
        if self.loaded[0] != self.row.payload:
            names = None
            try:
                with PluginContext(
                    plugin_name=manifest.name,
                    capabilities=manifest.capabilities,
                    db_path=self.db_path,
                ) as context:
                    names = sorted(load_plugin(manifest, context)[2])
            except Exception as exc:  # a plugin's own code can raise anything
                notify(f"{self.name} can't be loaded: {exc!r}")
            self.loaded = (self.row.payload, names)
        return self.loaded[1] or []

    def details(self) -> None:
        manifest = self.row.manifest
        needs = {
            "read": "reads the library",
            "write": "can change the library, after a preview and your approval",
            "network": "can use the network",
        }
        lines = [
            f"{manifest.name} {manifest.version} ({manifest.license})",
            manifest.description,
            "",
            *(f"- {needs[name]}" for name in manifest.capabilities),
            "",
            f"State: {self.row.state}",
            f"Files: {manifest.dir}",
            f"From: {self.row.entry.get('source')}",
            f"Payload: {self.row.payload}",
            f"Needs: cquarry {manifest.requires_cquarry}, "
            f"CalibreQuarry {manifest.requires_calibrequarry}",
        ]
        if self.row.floor_error:
            lines += ["", self.row.floor_error]
        if self.row.approval:
            when = self.row.approval.get("approved_at") or "an unknown time"
            version = self.row.approval.get("version")
            lines.append(f"Approved: version {version}, {when}")
        tui_page("Plugin", "\n".join(lines))

    def approve(self) -> None:
        """The checks of ``plugin verify``, then an approval of exactly the
        files that were checked."""
        manifest = self.row.manifest
        if not authorize(
            "Check the plugin",
            [
                f"This runs the code of {self.name} {manifest.version}, from",
                f"{manifest.dir}, on a scratch library.",
                "It then asks whether to approve it.",
            ],
            "Load and test it?",
        ):
            return
        report, checked, digest = verify(manifest.dir)
        tui_page("Check", report.text(f"verify: {self.name}"))
        if not report.ok or checked is None:
            return
        if not authorize(
            "Approve the plugin",
            [
                f"{checked.name} {checked.version}, payload {digest}",
                "",
                "Once approved, it can change your library when you apply a preview.",
                "Any change to its files needs a new approval.",
            ],
            "Approve it?",
        ):
            notify("Not approved.")
        elif payload_hash(manifest.dir) != digest:
            notify("The plugin's files changed during the check. Not approved.")
        else:
            plugin_verbs.record_approval(checked, digest)
            notify(f"Approved {checked.name} {checked.version}.")

    # --- running ---------------------------------------------------------------------

    def allowed(self, networks: bool) -> bool:
        if not networks:
            return True
        notify(f"{self.name} may use the network.")
        return confirm("Run it?")

    def run(self, tail: list[str], *, writes: bool) -> None:
        """Preview, then offer to save the output or to apply the change."""
        head = ["--db", self.db_path, "plugin", "run"]
        code, text = run_command(f"{self.name}: preview", [*head, self.name, *tail])

        def save():
            path = prompt_out("Save to", f"{self.name}-{tail[0]}.txt")
            with open_output(path, self.db_path) as (stream, written):
                print(text, file=stream)
            notify(f"Saved to {written}.")

        def apply():
            backups = ask_backup_dir()
            line = ["--apply", "--backup-dir", backups, self.name, *tail]
            facts = [
                f"$ {shlex.join(['cquarry', *head, *line])}",
                "",
                "This runs the command you previewed and changes the library.",
                f"The database is backed up to {backups} first.",
                "Calibre must be closed.",
            ]
            if not authorize("Apply the change", facts, "Apply it?"):
                notify("Nothing was changed.")
                return
            if payload_hash(self.row.manifest.dir) != self.row.payload:
                notify("The plugin's files changed since the preview. Not applied.")
                return
            run_command(f"{self.name}: applied", [*head, *line])
            raise _Ran

        rows = [("Save this output to a file", save)] if text else []
        if writes and code == 0:
            rows.append(("Apply this change to the library", apply))
        if rows:
            try:
                menu(lambda: f"{self.name} {tail[0]}: what now?", lambda: rows)
            except _Ran:
                pass

    def free(self, name: str) -> None:
        """A verb without a declaration: show its own help, then pass on the
        options as they are typed. No shell is involved."""
        manifest = self.row.manifest
        # Asked before the help: a verb that ignores --help runs instead.
        if not self.allowed(manifest.networks):
            return
        run_command(
            f"{self.name} {name}: help",
            ["--db", self.db_path, "plugin", "run", self.name, name, "--help"],
        )
        while True:
            try:
                tail = shlex.split(ask(f"Options for {name}", ""))
                break
            except ValueError as exc:
                notify(f"That can't be used: {exc}")
        self.run([name, *tail], writes=manifest.writes)

    def _form(self, verb: Verb):
        def action():
            values: dict = {}
            menu(
                lambda: f"{self.name} {verb.name}",
                lambda: self.options(verb, values),
                lambda: verb.summary,
            )

        return action

    def options(self, verb: Verb, values: dict) -> list[tuple]:
        def start():
            if problems := verb.problems(values):
                notify("\n".join(problems))
                return
            if self.allowed(verb.networks):
                self.run(verb.argv(values), writes=verb.writes)

        rows = [("Run a preview" if verb.writes else "Run", start)]
        if selectors := verb.selectors():
            chosen = next((n for n in selectors.values() if n in values), None)
            shown = (
                f"{chosen} {values[chosen]}"
                if chosen
                else "not chosen yet"
                if verb.scope == "required"
                else "the whole library"
            )
            rows.append(
                (f"Books: {shown}", lambda: self.scope(verb, selectors, values))
            )
        for name, option in verb.options.items():
            if "selects" in option:
                continue
            shown = values.get(name, option.get("default", "not set"))
            must = " (required)" if name in verb.required else ""
            rows.append(
                (
                    f"{name}{must}: {shown}",
                    lambda name=name: self.option(verb, name, values),
                )
            )
        return rows

    def scope(self, verb: Verb, selectors: dict, values: dict) -> None:
        ways = [("The whole library", "all")] if verb.scope == "optional" else []
        if "ids" in selectors:
            ways.append(("Choose books", "ids"))
        if "search" in selectors:
            ways += [("A search", "search"), ("A virtual library", "vl")]
        pick = choose("Which books?", [label for label, _way in ways])
        if pick is None:
            return
        way = ways[pick][1]
        with CalibreDB(self.db_path) as db:
            if way == "ids":
                value = self.pick(db)
            elif way == "search":
                value = ask("Calibre search", "").strip()
            elif way == "vl":
                names = sorted(db.get_virtual_libraries())
                found = choose("Virtual library", names)
                if not names:
                    notify("This library has no virtual libraries.")
                value = None if found is None else _vl(names[found])
            else:
                value = None
        if way != "all" and not value:
            return
        for name in selectors.values():
            values.pop(name, None)
        if way != "all":
            values[selectors["ids" if way == "ids" else "search"]] = value

    def pick(self, db: CalibreDB) -> list[int]:
        if (screen := session_screen()) is not None:
            return [book["id"] for book in pick_books(screen, db, multiple=True)]
        text = ask("Book IDs, separated by commas", "")
        try:
            ids = [int(part) for part in text.split(",") if part.strip()]
        except ValueError:
            notify(f"Not a list of numbers: {text}")
            return []
        if missing := [n for n in ids if db.get_book(n) is None]:
            notify(f"No book with ID {', '.join(map(str, missing))}.")
            return []
        return ids

    def option(self, verb: Verb, name: str, values: dict) -> None:
        option = verb.options[name]
        kind = option["type"]
        if kind == "boolean":
            values[name] = not values.get(name, option.get("default", False))
            return
        if "enum" in option and kind != "array":
            rows = ["(not set)", *map(str, option["enum"])]
            hint = option.get("description", "")
            if (pick := choose(name, rows, hint=hint)) is not None:
                values.pop(name, None)
                if pick:
                    values[name] = option["enum"][pick - 1]
            return
        while True:
            text = ask(f"{name} (blank for none)", "").strip()
            if not text:
                values.pop(name, None)
                return
            value = _parse(option, text)
            why = verb.problems({name: value})
            if not (mine := [p for p in why if p.startswith(f"{name} ")]):
                values[name] = value
                return
            notify(mine[0])


def _parse(option: dict, text: str):
    """Typed text as the option's type; text that doesn't fit stays text, and
    the schema check then refuses it."""
    kind = option["type"]
    if kind == "array":
        item = {"type": option.get("items", {}).get("type", "string")}
        parts = [part.strip() for part in text.split(",") if part.strip()]
        return [_parse(item, part) for part in parts]
    try:
        return {"integer": int, "number": float}.get(kind, str)(text)
    except ValueError:
        return text


class _Ran(Exception):
    """The change was applied; the preview it came from is used up."""
