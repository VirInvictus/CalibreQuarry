"""Intake batches in the menu (#381).

A screen over the acquisition commands. The state comes from ``run status``,
review choices go into the manifest, curation decisions into a curation plan,
and every stage runs as the ``cquarry`` command that the screen shows. Nothing
here imports, signs or curates by itself.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path

from cquarry.db import CalibreDB
from cquarry.helpers import normalize_author_display
from cquarry.search import ParseException
from vir_tui import (
    CancelledError,
    Decision,
    DiffView,
    Document,
    ListItem,
    Paragraph,
    ReviewItem,
    Span,
    ask,
    ask_yn,
    notify,
    prompt_out,
    prompt_path,
    review_queue,
    tui_page,
)

from cquarry_cli import acquisition, manifest
from cquarry_cli.modes.common import series_index_value
from cquarry_cli.output import OutputRefusedError, open_output
from cquarry_cli.run_phases import curation, review
from cquarry_cli.run_phases.status import batch_status, list_batches
from cquarry_cli.tui_common import (
    ask_backup_dir,
    authorize,
    choose,
    menu,
    run_command,
    shorten,
)

_TROUBLE = (*acquisition.EVIDENCE_ERRORS, OutputRefusedError)
_OPEN = ("failed", "unknown", "pending")
_RECEIPT = "receipt.json"


def _document(lines) -> Document:
    """Wrapped text for the review screen's detail pane."""
    return Document(
        [
            ListItem("-", 0, [Span(line[2:])])
            if line.startswith("- ")
            else Paragraph([Span(line)])
            for line in lines
        ]
    )


# --- choosing a batch ----------------------------------------------------------------


def browse(db: CalibreDB, db_path: str) -> None:
    """List this library's batches, newest first, and open one."""
    last = 0
    while True:
        rows = list(reversed(list_batches(db_path)))
        labels = []
        for row in rows:
            stop = (row.get("next") or {}).get("stage")
            note = f" ({stop})" if stop else ""
            labels.append(f"{row['state']}{note}: {Path(row['manifest']).stem}")
        labels.append("Open a file or folder")
        hint = "A file is a batch manifest or a staging receipt; a folder holds books"
        pick = choose("Intake Batches", labels, last, hint)
        if pick is None:
            return
        last = pick
        try:
            if pick < len(rows):
                _session(db_path, manifest_path=rows[pick]["manifest"])
            else:
                _open_path(db_path)
        except CancelledError:
            continue


def _open_path(db_path: str) -> None:
    path = Path(prompt_path("Manifest, receipt or folder of books"))
    if path.is_dir() and (path / _RECEIPT).is_file():
        path = path / _RECEIPT
    if path.is_dir():
        if made := _phase1(db_path, [str(path)], f"the files in {path}"):
            _session(db_path, manifest_path=made)
        return
    try:
        with path.open(encoding="utf-8") as stream:
            schema = json.load(stream).get("schema")
    except (OSError, ValueError, AttributeError) as exc:
        notify(f"Can't read {path}: {exc}")
        return
    if str(schema).startswith("acquisition-manifest/"):
        _session(db_path, manifest_path=str(path))
    else:
        _session(db_path, staged=str(path))


def _phase1(db_path: str, where: list[str], what: str) -> str | None:
    """Run phase 1 and return the manifest it wrote."""
    argv = ["--db", db_path, "run", "phase1", *where]
    if not authorize(
        "Check the files",
        [
            f"Phase 1 checks {what} and writes a new manifest in the library's",
            f"{manifest.MANIFESTS_DIRNAME} folder. It changes no book, and it can",
            "take a few minutes.",
        ],
        "Run phase 1?",
    ):
        return None
    folder = Path(manifest.manifests_dir(os.path.dirname(db_path)))
    before = set(folder.glob("*.json"))
    run_command("Phase 1", argv)
    made = sorted(set(folder.glob("*.json")) - before)
    return str(made[0]) if made else None


# --- one batch -----------------------------------------------------------------------


class _Batch:
    def __init__(self, db_path, manifest_path, staged):
        self.db_path = db_path
        self.manifest = manifest_path
        self.staged = staged
        self.found: dict = {}
        self.stale = True

    def refresh(self) -> None:
        self.stale = False
        self.found = batch_status(self.manifest, self.db_path, staged=self.staged)

    def stage(self, name: str) -> dict:
        return next((s for s in self.found["stages"] if s["stage"] == name), {})

    def title(self) -> str:
        path = Path(self.manifest or self.staged)
        name = path.stem if self.manifest else path.parent.name
        return f"{name}: {self.found['state']}"

    def hint(self) -> str:
        step = self.found["next"]
        if step is None:
            return "Nothing left to do"
        return f"Next: {step['stage']}, {self.stage(step['stage'])['summary']}"

    def where(self) -> list[str]:
        if self.manifest is None:
            return ["--staged", self.staged]
        return ["--manifest", self.manifest]

    def actions(self) -> list[tuple]:
        # Reading a status hashes the batch's files, so looking doesn't redo it.
        if self.stale:
            self.refresh()
        rows = self._possible()
        return rows[:2] + [(label, self._changing(run)) for label, run in rows[2:]]

    def _changing(self, run):
        def action():
            self.stale = True
            run()

        return action

    def _possible(self) -> list[tuple]:
        rows = [("Status", self.show), ("Books", self.books)]
        if self.manifest is None:
            if self.stage("intake")["state"] == "complete":
                rows.append(("Check the files (phase 1)", self.vet))
            return rows
        if not acquisition.receipt_path(self.manifest).exists():
            blocked = self.stage("vetting")["state"] in ("failed", "pending")
            approval = self.stage("approval")
            rows.append(("Review the files", self.review))
            changed = any("approval" in b["stages"] for b in self.found["books"])
            if approval["state"] != "complete" and not blocked and not changed:
                rows.append(("Sign the manifest", self.sign))
            if approval["state"] == "complete" and not blocked:
                rows.append(("Import the books (phase 2)", self.import_books))
            return rows
        if self.stage("import")["state"] == "complete":
            curated = self.stage("curation")
            rows.append(("Decide the metadata", self.curate))
            left = [
                self.stage(name)["state"]
                for name in ("bindery", "reconcile", "validation")
            ]
            settled = curated["state"] not in _OPEN or "resume" in (
                curated.get("next") or ""
            )
            if settled and any(state in _OPEN for state in left):
                rows.append(("Run the remaining stages (phase 3)", self.resume))
            if self.stage("archive").get("next"):
                rows.append(("Archive the original downloads", self.archive))
        return rows

    # --- looking -----------------------------------------------------------------

    def show(self) -> None:
        run_command("Status", ["--db", self.db_path, "run", "status", *self.where()])

    def books(self) -> None:
        last = 0
        while True:
            rows = self.found["books"]
            labels = [
                f"{row['state']}: {row.get('title') or os.path.basename(row['file'])}"
                for row in rows
            ]
            if (pick := choose("Books in this batch", labels, last)) is None:
                return
            last = pick
            self.book(rows[pick])

    def book(self, found: dict) -> None:
        lines = []
        if self.manifest is None:
            lines = [found["file"]]
        else:
            man, _digest = review.load(self.manifest)
            row = manifest.file_by_path(man, found["file"])
            with CalibreDB(self.db_path) as db:
                lines = review.describe(man, row, db)
                if found.get("book_id"):
                    lines += ["", *precedents(db, found["book_id"])]
        lines += ["", "Stages"]
        lines += [
            f"- {name}: {stage['state']}, {stage['summary']}"
            for name, stage in found["stages"].items()
        ]
        tui_page("Book", "\n".join(lines))

    # --- before the import ---------------------------------------------------------

    def vet(self) -> None:
        if made := _phase1(self.db_path, self.where(), "this staged batch"):
            self.manifest, self.staged = made, None

    def review(self) -> None:
        """Accept or leave out files; only the changed choices are written."""
        man, digest = review.load(self.manifest)
        questions = review.open_questions(man)
        items = []
        with CalibreDB(self.db_path) as db:
            for row in man["files"]:
                path = row["path"]
                lines = review.describe(man, row, db)
                lines += ["", "Accept: import this file as it is."]
                if reason := review.why_not(row, verify=False):
                    lines[-1] = f"Accept: not possible, {reason}."
                lines.append("Reject: leave it out of the import.")
                state = review.VERDICTS[row["verdict"]]
                if path in questions:
                    kinds = [review.KINDS[d["kind"]] for d in questions[path]]
                    state = "DECIDE: " + ("; ".join(kinds) or "undecided")
                elif advice := [
                    text
                    for key, text in (
                        ("related_works", "check the edition"),
                        ("volume_siblings", "part of a set"),
                    )
                    if key in row["checks"]
                ]:
                    state += f"; {', '.join(advice)}"
                items.append(
                    ReviewItem(path, f"[{state}] {review.title(row)}", _document(lines))
                )
        lost = [d for path in questions for d in questions[path]]
        if stray := [d for d in lost if not manifest.file_by_path(man, d.get("file"))]:
            notify(
                f"{len(stray)} decision(s) name no file in this manifest. Correct "
                f"them in {self.manifest}."
            )
        results = review_queue(
            "Review the files",
            items,
            sort_key=lambda item: item.id not in questions,
        )
        names = {Decision.ACCEPT: "accept", Decision.REJECT: "reject"}
        choices = {
            r.id: names[r.decision] for r in results or () if r.decision in names
        }
        if not choices:
            notify("Nothing was changed.")
            return
        try:
            new, lines = review.settle(man, choices)
        except ValueError as exc:
            notify(f"{exc}. Nothing was changed.")
            return
        if not lines:
            notify("Those choices are what the manifest already says.")
            return
        if authorize(
            "Your choices", ["This changes the manifest:", "", *lines], "Save them?"
        ):
            review.save(self.manifest, new, digest)
        else:
            notify("Nothing was changed.")

    def sign(self) -> None:
        man, digest = review.load(self.manifest)
        facts = ["Signing approves importing these files:", ""]
        for path in manifest.approved_from_verdicts(man):
            row = manifest.file_by_path(man, path)
            facts.append(f"- {review.title(row)}")
            facts.append(
                f"    from {row['provenance'] or 'an unknown source'}: {os.path.basename(path)}"
            )
            for repair in row["lossy"]["repairs"]:
                state = "applied" if repair.get("applied") else "to apply"
                facts.append(f"    repair {state}: {repair.get('summary')}")
        if problems := self.stage("approval").get("problems"):
            facts += ["", "It was signed before, and then changed:"]
            facts += [f"- {problem}" for problem in problems]
        if not authorize("Sign the manifest", facts, "Sign it?"):
            notify("Not signed.")
            return
        if acquisition.content(self.manifest)["sha256"] != digest:
            notify("The manifest changed while you were reading it. Not signed.")
            return
        run_command("Sign", ["run", "sign", "--manifest", self.manifest])

    def import_books(self) -> None:
        man, _digest = review.load(self.manifest)
        download = ask_yn("Also download metadata by ISBN? (y/N)")
        backups = ask_backup_dir()
        facts = [
            f"{len(man['approved_for_import'])} book(s) will be added to",
            f"{self.db_path}",
            "",
            *(
                f"- {review.title(manifest.file_by_path(man, path))}"
                for path in man["approved_for_import"]
            ),
            "",
            f"The database is backed up to {backups} first. Calibre must be closed.",
        ]
        if not authorize("Import the books", facts, "Import them?"):
            notify("Nothing was imported.")
            return
        argv = ["--db", self.db_path, "run", "phase2", *self.where()]
        argv += [] if download else ["--no-download"]
        run_command("Import", [*argv, "--backup-dir", backups])

    # --- after the import ------------------------------------------------------------

    def curate(self) -> None:
        _curate(self.db_path, self.manifest)

    def resume(self) -> None:
        backups = ask_backup_dir()
        facts = [
            "Phase 3 repairs the EPUB files with Bindery, writes the library's",
            "metadata into this batch's book files, and checks the result.",
            "It skips what is already done and changes no metadata in the library.",
            "",
            *(
                f"- {name}: {self.stage(name)['state']}, {self.stage(name)['summary']}"
                for name in ("bindery", "reconcile", "validation")
            ),
            "",
            f"Originals are kept in {backups}. Calibre must be closed.",
        ]
        if not authorize("Remaining stages", facts, "Run them?"):
            notify("Nothing was changed.")
            return
        argv = ["--db", self.db_path, "run", "phase3", *self.where(), "--resume"]
        run_command("Phase 3", [*argv, "--backup-dir", backups])

    def archive(self) -> None:
        receipt = self.found["evidence"]["intake_receipt"]["path"]
        argv = ["stage", "archive", receipt, *self.where()]
        code, text = run_command("Archive: preview", argv)
        if code:
            return
        if authorize("Archive the originals", [text], "Move these files?"):
            run_command("Archive", [*argv, "--apply"])
        else:
            notify("Nothing was moved.")


def _session(db_path, *, manifest_path=None, staged=None) -> None:
    batch = _Batch(db_path, manifest_path, staged)
    try:
        batch.refresh()
        menu(batch.title, batch.actions, batch.hint)
    except _TROUBLE as exc:
        notify(f"This batch can't be used: {exc}")


# --- curation --------------------------------------------------------------------------


def precedents(db: CalibreDB, book_id: int, limit: int = 5) -> list[str]:
    """How other books by the same author are filed, as an example."""
    book = db.get_book(book_id)
    if book is None or not book["authors"]:
        return []
    author = normalize_author_display([book["authors"][0]])
    quoted = author.replace("\\", "\\\\").replace('"', '\\"')
    lines = []
    try:
        others = db.search(f'authors:"={quoted}"') - {book_id}
    except ParseException:
        return []
    for other in sorted(others)[-limit:]:
        row = db.get_book(other)
        place = ""
        if row["series"]:
            place = f" [{row['series']} {series_index_value(row['series_index']):g}]"
        tags = ", ".join(row["tags"] or ()) or "no tags"
        lines.append(f"- {row['title']}{place}: {tags}")
    return [f"Also by {author}", *lines] if lines else []


def to_text(name: str, kind: str | None, value) -> str:
    """A field's value the way ``from_text`` reads it back."""
    if value is None or value in ("", [], {}):
        return ""
    if name == "authors":
        return " & ".join(value)
    if isinstance(value, list):
        return ", ".join(value)
    if name == "identifiers":
        return ", ".join(f"{key}:{text}" for key, text in sorted(value.items()))
    if name == "cover":
        return value.get("path") or f"{value.get('size', 0)} bytes"
    if kind == "series":
        index = value.get("index")
        return value["name"] + (f" [{index:g}]" if index is not None else "")
    if isinstance(value, bool):
        return "yes" if value else "no"
    return str(value)


def from_text(name: str, kind: str | None, text: str):
    """What the user typed, as a curation plan stores it."""
    text = text.strip()
    if not text:
        raise ValueError("it is empty; choose Clear instead")
    if name == "authors":
        return [part.strip() for part in text.split("&") if part.strip()]
    if name in ("tags", "languages") or kind == "list":
        return [part.strip() for part in text.split(",") if part.strip()]
    if name == "identifiers":
        found = {}
        for part in text.split(","):
            key, colon, value = part.strip().partition(":")
            if not colon or not key.strip() or not value.strip():
                raise ValueError("write identifiers as isbn:978..., doi:10...")
            found[key.strip().lower()] = value.strip()
        return found
    if name == "cover":
        path = Path(text).expanduser().absolute()
        try:
            data = path.read_bytes()
        except OSError as exc:
            raise ValueError(f"the image can't be read: {exc}") from None
        return {"path": str(path), "sha256": hashlib.sha256(data).hexdigest()}
    if kind == "bool":
        if text.lower() not in ("yes", "no", "y", "n", "true", "false"):
            raise ValueError("answer yes or no")
        return text.lower() in ("yes", "y", "true")
    if kind == "series":
        head, bracket, tail = text.rpartition(" [")
        if not bracket or not tail.endswith("]"):
            raise ValueError("write it as Series Name [2]")
        return {"name": head.strip(), "index": _number(tail[:-1])}
    if kind == "int":
        return int(text)
    if name == "series_index" or kind in ("float", "rating"):
        return _number(text)
    return text


def _number(text: str) -> float | int:
    value = float(text)
    if not math.isfinite(value):
        raise ValueError(f"{text} is not a number")
    return int(value) if value.is_integer() else value


def planned(values: dict, decisions: dict) -> dict:
    """One book's values with its ``set`` and ``clear`` decisions."""
    new = dict(values)
    for name, decision in decisions.items():
        if decision["action"] == "set":
            new[name] = decision["value"]
        elif decision["action"] == "clear":
            new[name] = None
    return new


class _Plan:
    """A curation plan file being filled in; every choice is saved at once."""

    def __init__(self, path: str, db_path: str, manifest_path: str) -> None:
        self.path = path
        self.db_path = db_path
        self.manifest = manifest_path
        with open(path, encoding="utf-8") as stream:
            self.data = json.load(stream)
        if (
            not isinstance(self.data, dict)
            or self.data.get("schema") != curation.SCHEMA
        ):
            raise ValueError(f"{path} is not a curation plan")

    def save(self) -> None:
        with open_output(self.path, self.db_path) as (stream, _path):
            json.dump(self.data, stream, indent=2, ensure_ascii=False)
            stream.write("\n")

    def values(self, key: str) -> dict:
        return self.data["original"][key]["values"]

    def summary(self, key: str) -> str:
        book = self.data["books"][key]
        counts = [
            f"{number} {word}"
            for action, word in (
                ("set", "set"),
                ("clear", "cleared"),
                ("keep", "kept"),
                ("defer", "put off"),
            )
            if (
                number := sum(d["action"] == action for d in book["decisions"].values())
            )
        ]
        if left := self.left(key):
            counts.append(f"{left} UNDECIDED")
        elif book["rest"]:
            counts.append("rest kept" if book["rest"] == "keep" else "rest put off")
        return ", ".join(counts)

    def left(self, key: str) -> int:
        """How many of a book's fields still need a decision."""
        book = self.data["books"][key]
        if book["rest"]:
            return 0
        return len(self.values(key).keys() - book["decisions"].keys())

    def text(self, key: str, values: dict) -> str:
        columns = self.data["columns"]
        return "\n".join(
            f"{name}: {to_text(name, columns.get(name), value)}"
            for name, value in values.items()
        )

    def actions(self) -> list[tuple]:
        def book(key):
            return lambda: menu(
                lambda: self.values(key)["title"],
                lambda: self.fields(key),
                lambda: self.summary(key),
            )

        rows = [
            ("Go through every book", self.walk),
            ("Preview and apply", self.finish),
        ]
        return rows + [
            (
                ("OPEN: " if self.left(key) else "done: ") + self.values(key)["title"],
                book(key),
            )
            for key in self.data["books"]
        ]

    # --- choosing ----------------------------------------------------------------------

    def walk(self) -> None:
        """Settle whole books: what has no decision of its own is kept or put
        off."""
        items = []
        with CalibreDB(self.db_path) as db:
            for key, book in self.data["books"].items():
                values = self.values(key)
                columns = self.data["columns"]
                lines = [values["title"], self.summary(key), ""]
                lines += [
                    f"- {name}: {to_text(name, columns.get(name), value) or '(empty)'}"
                    for name, value in values.items()
                ]
                lines += ["", *precedents(db, int(key))]
                lines += ["", "Accept: keep every field you haven't decided."]
                lines += ["Defer: put those fields off.", "Reject: undo both."]
                new = planned(values, book["decisions"])
                items.append(
                    ReviewItem(
                        key,
                        f"[{self.summary(key) or 'open'}] {values['title']}",
                        _document(lines),
                        DiffView(
                            self.text(key, values), self.text(key, new), "metadata"
                        ),
                    )
                )
        rest = {
            Decision.ACCEPT: "keep",
            Decision.DEFER: "defer",
            Decision.REJECT: None,
        }
        results = review_queue("Metadata", items)
        chosen = [r for r in results or () if r.decision in rest]
        if not chosen:
            notify("Nothing was changed.")
            return
        for found in chosen:
            self.data["books"][found.id]["rest"] = rest[found.decision]
        self.save()

    def fields(self, key: str) -> list[tuple]:
        book, values = self.data["books"][key], self.values(key)

        def settle(rest):
            def action():
                book["rest"] = rest
                self.save()

            return action

        rows = [
            ("Keep everything else", settle("keep")),
            ("Put off everything else", settle("defer")),
        ]
        for name, old in values.items():
            decision = book["decisions"].get(name) or {"action": book["rest"]}
            action = decision["action"]
            state = {None: "?", "defer": "put off"}.get(action, action)
            shown = {"set": decision.get("value"), "clear": None}.get(action, old)
            text = to_text(name, self.data["columns"].get(name), shown)
            rows.append(
                (
                    f"{name} [{state}] {text}",
                    lambda name=name: self.field(key, name),
                )
            )
        return rows

    def field(self, key: str, name: str) -> None:
        decisions, kind = (
            self.data["books"][key]["decisions"],
            self.data["columns"].get(name),
        )
        actions = [("Set a new value", "set"), ("Keep it", "keep")]
        if name not in curation._REQUIRED:
            actions.append(("Clear it", "clear"))
        actions += [("Put it off", "defer"), ("No decision", None)]
        now = to_text(name, kind, self.values(key)[name])
        actions.append(("Show the whole value", "show"))
        hint = f"Now: {shorten(now, 60) or 'empty'}"
        pick = choose(name, [label for label, _ in actions], hint=hint)
        if pick is None:
            return
        action = actions[pick][1]
        if action == "show":
            tui_page(name, now or "(empty)")
            return
        if action is None:
            decisions.pop(name, None)
            self.save()
            return
        decision: dict = {"action": action}
        if action == "set":
            earlier = decisions.get(name, {})
            text = to_text(name, kind, earlier["value"]) if "value" in earlier else now
            while "value" not in decision:
                text = ask(f"New {name}", "" if name == "cover" else text)
                try:
                    decision["value"] = from_text(name, kind, text)
                except ValueError as exc:
                    notify(f"That can't be used: {exc}")
        if note := ask("Why? (optional)", ""):
            decision["note"] = note
        decisions[name] = decision
        self.save()

    # --- applying ----------------------------------------------------------------------

    def finish(self) -> None:
        argv = ["--db", self.db_path, "run", "phase3", "--manifest", self.manifest]
        argv += ["--plan", self.path]
        try:
            plan_id = curation.check_plan(
                self.manifest, self.db_path, self.path
            ).plan_id
        except curation.PlanError as exc:
            notify(
                f"The plan isn't ready: {exc}.\n\nIf it has to be exported again, go "
                "back and give a new file name."
            )
            return
        code, _text = run_command("Preview", [*argv, "--expect", plan_id])
        if code:
            return
        backups = ask_backup_dir()
        facts = [
            f"This applies plan {plan_id}, the preview you just read, and then runs",
            "Bindery, reconcile and the validator on this batch.",
            "",
            f"The database is backed up to {backups} first. Calibre must be closed.",
        ]
        if not authorize("Apply the plan", facts, "Apply it?"):
            notify("Nothing was written. The plan file keeps your decisions.")
            return
        argv += ["--apply", "--expect", plan_id, "--backup-dir", backups]
        run_command("Apply", argv)
        receipt = acquisition.load_receipt(acquisition.receipt_path(self.manifest))
        if any(entry.get("plan_id") == plan_id for entry in receipt["history"]):
            raise _Done


class _Done(Exception):
    """The plan is applied, so there is nothing left to edit in it."""


def _curate(db_path: str, manifest_path: str) -> None:
    receipt = acquisition.load_receipt(acquisition.receipt_path(manifest_path))
    used = sum("plan_id" in entry for entry in receipt["history"])
    # A plan that was applied can't be used again, so offer the next name.
    number = f"-{used + 1}" if used else ""
    default = f"{Path(manifest_path).stem}-plan{number}.json"
    path = os.path.abspath(
        prompt_out("Plan file (an existing one is continued)", default)
    )
    if not os.path.exists(path):
        argv = ["--db", db_path, "run", "phase3", "--manifest", manifest_path]
        run_command("Export the plan", [*argv, "--export-plan", path])
        if not os.path.exists(path):
            return
    try:
        plan = _Plan(path, db_path, manifest_path)
        menu(
            lambda: Path(path).name,
            plan.actions,
            lambda: "OPEN books still need decisions. Every choice is saved",
        )
    except (KeyError, TypeError, AttributeError) as exc:
        notify(f"{path} is damaged ({exc!r}). Export a new plan under another name.")
    except _Done:
        pass
