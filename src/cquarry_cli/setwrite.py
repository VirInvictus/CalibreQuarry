"""Set-oriented write verbs: one target set, many ``--batch-*`` verbs.

Phase 16 (roadmap): the read side is batch-shaped; this is the write
side's counterpart. Exactly one target source per invocation (--ids,
--from-search, --from-untagged, --from-manifest, --from-pick) feeds any number of
id-less ``--batch-*`` verbs, each applied to every targeted book. Dry-run
by default: nothing opens ``WritableCalibreDB`` without ``--apply``.

``--apply`` demands a closed Calibre (anchored ``pgrep ^calibre`` guard)
and a mandatory ``--backup-dir`` outside the library directory, then runs
as ONE ``cquarry.batch()`` transaction: any per-(book, verb) failure rolls
the whole pass back and nothing is written (``--commit-per-book`` is the
documented non-default escape hatch for very large sets). Already-so rows
make a corrected re-run cheap.

Safety rails mechanically encoded here:

- ``--batch-clear-rating`` is accepted ONLY with ``--from-manifest``: the
  library NON-NEGOTIABLES ban bulk rating edits, and the manifest proves
  which ids that run imported. Every other source is refused (exit 2).
- The column verbs refuse ``#reading_status``, ``status``, and
  ``date_read`` by label, belt-and-braces on the absolute ban.
- Deletion has no set form: ``--remove-book`` stays per-book, explicit,
  and recoverable.

Reporting: per-verb applied/already-so/failed counts plus the per-id
failure list on stderr; ``--format json`` emits
``{target, ids, verbs, results[{id, verb, status, detail}],
committed, dry_run}`` for an AI caller. Exit 0 committed/dry-run, 1 failures or
lock, 2 usage. ``--quiet`` suppresses the stdout report; failures and
the exit codes still speak.

``--preview`` upgrades the dry run: the same action closures run
against cquarry's isolated in-memory snapshot (preview.py) and the
report gains the structured old/new ChangePlan: per-book field diffs,
set added/removed, cascaded ids, and the engine's deferred file
operations. Calibre must be closed (the engine refuses an
uncheckpointed WAL anyway) and no backup is taken because nothing is
written. Exit 0 when every previewed row would apply clean, 1 when any
row failed or is unsupported (or a guard refused), 2 usage. In JSON the
``results`` rows carry the snapshot statuses and a ``preview`` key
carries the plan; without the flag the dry-run output is unchanged.

``--select`` asks about each book the edit changes before ``--apply``
saves anything (setreview.py), and only the approved books are written.

This module is write-path code (imports writeops and cquarry.write);
read modes never import it.
"""

import json
import math
import re
import sys
from datetime import datetime
from pathlib import Path

from cquarry_cli import guards, setreview, writeops
from cquarry_cli.dests import BATCH_BOOL_DESTS, BATCH_VALUE_DESTS, SET_MODE_SOURCES
from cquarry_cli.modes.template import BookTemplate, TemplateError
from cquarry_cli.preview import (
    preview_pass,
    preview_summary_counts as preview_summary_counts,
    render_plan_lines,
    run_action,
)
from cquarry_cli.targets import parse_ids, pick_targets

# Set mode's target sources and verb dests come from dests.py, the one
# shared source for every parallel dest list (restrict's refusal gate
# counts the same tuples; a new verb lands once, not three times).
_SOURCES = SET_MODE_SOURCES


class _UsageError(Exception):
    """Set-mode argument problem: printed by dispatch_set_write, exit 2."""


class _RollbackNeeded(Exception):
    """Raised inside the batch when any row failed, so nothing commits."""


def _parse_id_list(raw: str, what: str) -> list[int]:
    if raw.strip() == "-" and what == "--ids":
        try:
            return parse_ids(raw)
        except ValueError as e:
            raise _UsageError(str(e)) from None
    ids: list[int] = []
    for token in raw.replace(",", " ").split():
        try:
            ids.append(int(token))
        except ValueError:
            raise _UsageError(f"{what}: ids must be integers, got {token!r}") from None
    if not ids:
        raise _UsageError(f"{what}: no ids found")
    # A target set is a set: duplicates would just double-run each verb
    # (second pass already-so), so collapse them, preserving order.
    return list(dict.fromkeys(ids))


def _resolve_targets(args, db) -> tuple[list[int], str]:
    """Resolve the target set READ-ONLY; returns (ids, verbatim target)."""
    if args.set_ids is not None:
        ids = _parse_id_list(args.set_ids, "--ids")
        target = f"--ids {args.set_ids}"
    elif args.from_search is not None:
        try:
            ids = sorted(db.search(args.from_search))
        except Exception as e:
            raise _UsageError(f"--from-search could not be resolved: {e}") from None
        target = f"--from-search {args.from_search}"
    elif args.from_untagged:
        from cquarry.integrity import find_untagged

        ids = sorted(find_untagged(db))
        target = "--from-untagged"
    elif args.from_pick:
        try:
            ids = pick_targets(db)
        except ValueError as e:
            raise _UsageError(str(e)) from None
        target = "--from-pick"
    else:
        path = Path(args.from_manifest).expanduser()
        try:
            text = path.read_text()
        except OSError as e:
            raise _UsageError(f"--from-manifest unreadable: {e}") from None
        ids = _parse_id_list(text, f"manifest {path}")
        target = f"--from-manifest {args.from_manifest}"

    # Hand-supplied ids are validated against the library before anything
    # opens writable; search/untagged results exist by construction.
    if args.set_ids is not None or args.from_manifest is not None:
        known = db.all_ids()
        unknown = [i for i in ids if i not in known]
        if unknown:
            raise _UsageError(
                "unknown book id(s): "
                + ", ".join(str(i) for i in unknown)
                + "; nothing will be written"
            )
    return ids, target


def _reject_empty(value, flag: str) -> None:
    """Refuse empty-string flag values instead of trusting truthiness.

    The sweep found both failure shapes: `--batch-set-title ""` vanished
    (the truthiness gates treated it as absent) while `--batch-set-column
    audience ""` was collected and cquarry treats '' as a clear, wiping
    the column on every targeted book with rc 0. Clearing has its own
    explicit --batch-clear-* verbs."""
    values = value if isinstance(value, (list, tuple)) else [value]
    if any(isinstance(v, str) and not v.strip() for v in values):
        raise _UsageError(
            f"{flag}: an empty value is refused; use the explicit "
            "--batch-clear-* verbs to clear."
        )


def _check_iso_date(value: str | None, flag: str) -> None:
    """The engine's own date parse, at the door: a date it would refuse at
    apply must not pass the dry run."""
    if value is None:
        return
    try:
        datetime.fromisoformat(value.strip())
    except ValueError:
        raise _UsageError(f"{flag}: {value!r} is not an ISO date.") from None


def _check_forbidden_label(label: str, flag: str) -> None:
    if writeops.is_forbidden_column(label):
        raise _UsageError(
            f"{flag}: #{label.lstrip('#')} is banned for set writes "
            "(library NON-NEGOTIABLES: reading_status, status, and date_read "
            "are never written by tools)."
        )


def _split_authors(value: str) -> list[str]:
    # {authors} joins names with "&"; --batch-set-authors splits on ";".
    return [name.strip() for name in re.split("[&;]", value) if name.strip()]


def _split_list(value: str) -> list[str]:
    return [item.strip() for item in value.split(",") if item.strip()]


def _index(value: str) -> float:
    try:
        index = float(value)
    except ValueError:
        index = math.nan
    if not math.isfinite(index):
        raise ValueError(f"series index must be a number, got {value!r}")
    return index


#: What --batch-set-template can set, and how the text becomes the action.
_TEMPLATE_FIELDS = {
    "title": writeops.action_set_title,
    "authors": lambda bid, v, **kw: writeops.action_set_authors(
        bid, _split_authors(v), **kw
    ),
    "series": writeops.action_set_series,
    "series_index": lambda bid, v, **kw: writeops.action_set_series_index(
        bid, _index(v), **kw
    ),
    "publisher": writeops.action_set_publisher,
    "pubdate": writeops.action_set_pubdate,
    "languages": writeops.action_set_languages,
    "tags": lambda bid, v, **kw: writeops.action_set_tags(bid, _split_list(v), **kw),
}


class _FromTemplate:
    """One template verb. Values are read once, before anything is written."""

    def __init__(self, flag: str, name: str, template: str, build):
        try:
            self._template = BookTemplate(template)
        except TemplateError as e:
            raise _UsageError(f"{flag} {name}: {e}.") from None
        self._flag, self._name, self._build = flag, name, build
        self._values: dict[int, str] = {}
        self.lacking: list[int] = []
        self.label = f"set {name} from {template!r}"

    def bind(self, db, ids: list[int]) -> None:
        try:
            self._template.bind(db)
        except TemplateError as e:
            raise _UsageError(f"{self._flag} {self._name}: {e}.") from None
        for book in db.list_books(ids=ids, sort="id"):
            if self._template.missing(book):
                self.lacking.append(book["id"])
                continue
            value = " ".join(self._template.render(book).split())
            # A separator-only rendering splits to nothing (#534), and
            # the authors/tags actions would take that as a clear.
            if self._name in ("authors", "tags") and not (
                _split_authors(value) if self._name == "authors" else _split_list(value)
            ):
                raise _UsageError(
                    f"{self._flag} {self._name}: the template rendered "
                    f"{value!r} for book {book['id']}, which splits to no "
                    "names; tighten the template"
                )
            self._values[book["id"]] = value

    def __call__(self, book_id: int):
        def _do(wdb):
            if book_id not in self._values:
                return 0, "already-so"
            return self._build(book_id, self._values[book_id], quiet=True)(wdb)

        return _do


class _RenameTag:
    """One --batch-rename-tag. NEW takes the spelling the library already
    has: tags ignore case, so another spelling would change every book that
    carries it, chosen or not."""

    lacking = ()

    def __init__(self, old: str, new: str):
        self._old, self._new = old.strip(), new.strip()
        if self._old.casefold() == self._new.casefold():
            raise _UsageError(
                f"--batch-rename-tag: {old!r} and {new!r} are the same tag. "
                "Letter case belongs to the tag, not to a book; change it "
                "everywhere with --rename-entity."
            )
        self.label = f"rename tag {self._old!r} to {self._new!r}"

    def bind(self, db, ids: list[int]) -> None:
        for name in db.get_all_tags():
            if name.casefold() == self._new.casefold():
                self._new = name
        # The label carries the canonical spelling too (#534): before
        # bind() the dry run, preview and apply all showed the user's
        # spelling, and after a case-only match the reports lied about
        # what the write does.
        self.label = f"rename tag {self._old!r} to {self._new!r}"

    def __call__(self, book_id: int):
        return writeops.action_rename_tag(book_id, self._old, self._new, quiet=True)


def _collect_verbs(args) -> list[tuple[str, str, object]]:
    """One (verb, label, make) per flag occurrence; make(book_id) returns
    the writeops action closure for one book, quiet because the run
    reports in aggregate."""
    specs: list[tuple[str, str, object]] = []

    # Every value-bearing flag at once: an empty string is a refused
    # argument, never a silent no-op or an accidental clear.
    for flag, value in (
        ("--batch-add-tag", args.batch_add_tag),
        ("--batch-remove-tag", args.batch_remove_tag),
        ("--batch-set-title", args.batch_set_title),
        ("--batch-set-authors", args.batch_set_authors),
        ("--batch-set-pubdate", args.batch_set_pubdate),
        ("--batch-set-publisher", args.batch_set_publisher),
        ("--batch-set-languages", args.batch_set_languages),
        ("--batch-set-series", args.batch_set_series),
        ("--batch-set-cover", args.batch_set_cover),
        ("--batch-remove-format", args.batch_remove_format),
        ("--batch-set-series-index", args.batch_set_series_index),
        ("--batch-set-tags", args.batch_set_tags),
        ("--batch-set-timestamp", args.batch_set_timestamp),
        ("--batch-clear-column", getattr(args, "batch_clear_column", None)),
        ("--batch-clear-identifier", getattr(args, "batch_clear_identifier", None)),
    ):
        _reject_empty(value, flag)
    for flag, pairs in (
        ("--batch-set-column", args.batch_set_column),
        ("--batch-add-column-value", args.batch_add_column_value),
        ("--batch-set-identifier", args.batch_set_identifier),
        ("--batch-rename-tag", args.batch_rename_tag),
        ("--batch-set-template", args.batch_set_template),
        ("--batch-set-column-template", args.batch_set_column_template),
    ):
        for pair in pairs or ():
            _reject_empty(pair, flag)
    for flag, labels in (
        ("--batch-set-column", [p[0] for p in args.batch_set_column or ()]),
        ("--batch-add-column-value", [p[0] for p in args.batch_add_column_value or ()]),
        ("--batch-clear-column", args.batch_clear_column or ()),
        (
            "--batch-set-column-template",
            [p[0] for p in args.batch_set_column_template or ()],
        ),
    ):
        # a bare "#" names no column after the prefix strips off
        if any(not label.strip().lstrip("#").strip() for label in labels):
            raise _UsageError(f"{flag}: the column label is blank.")
    for flag, value in (
        ("--batch-set-pubdate", args.batch_set_pubdate),
        ("--batch-set-timestamp", args.batch_set_timestamp),
    ):
        _check_iso_date(value, flag)

    if args.batch_add_tag:
        for tag in args.batch_add_tag:
            specs.append(
                (
                    "add-tag",
                    f"add tag {tag!r}",
                    lambda bid, t=tag: writeops.action_add_tag(bid, [t], quiet=True),
                )
            )
    if args.batch_remove_tag:
        for tag in args.batch_remove_tag:
            specs.append(
                (
                    "remove-tag",
                    f"remove tag {tag!r}",
                    lambda bid, t=tag: writeops.action_remove_tag(bid, [t], quiet=True),
                )
            )
    for old, new in args.batch_rename_tag or ():
        rename = _RenameTag(old, new)
        specs.append(("rename-tag", rename.label, rename))
    if args.batch_clear_tags:
        specs.append(
            (
                "clear-tags",
                "clear tags",
                lambda bid: writeops.action_clear_tags(bid, quiet=True),
            )
        )
    if args.batch_clear_rating:
        specs.append(
            (
                "clear-rating",
                "clear rating",
                lambda bid: writeops.action_clear_rating(bid, quiet=True),
            )
        )
    for label, value in args.batch_set_column or ():
        _check_forbidden_label(label, "--batch-set-column")
        specs.append(
            (
                "set-column",
                f"set #{label.lstrip('#')} = {value!r}",
                lambda bid, lbl=label, val=value: writeops.action_set_column(
                    bid, lbl, val, quiet=True
                ),
            )
        )
    for field, template in args.batch_set_template or ():
        name = field.strip().casefold()
        if name not in _TEMPLATE_FIELDS:
            raise _UsageError(
                f"--batch-set-template can't set {field!r}; use one of "
                + ", ".join(_TEMPLATE_FIELDS)
                + ". --batch-set-column-template sets a custom column."
            )
        made = _FromTemplate(
            "--batch-set-template", name, template, _TEMPLATE_FIELDS[name]
        )
        specs.append(("set-template", made.label, made))
    for label, template in args.batch_set_column_template or ():
        _check_forbidden_label(label, "--batch-set-column-template")
        made = _FromTemplate(
            "--batch-set-column-template",
            f"#{label.strip().lstrip('#')}",
            template,
            lambda bid, value, lbl=label, **kw: writeops.action_set_column(
                bid, lbl, value, **kw
            ),
        )
        specs.append(("set-column-template", made.label, made))
    for label in args.batch_clear_column or ():
        _check_forbidden_label(label, "--batch-clear-column")
        specs.append(
            (
                "clear-column",
                f"clear #{label.lstrip('#')}",
                lambda bid, lbl=label: writeops.action_clear_column(
                    bid, lbl, quiet=True
                ),
            )
        )
    if args.batch_add_column_value:
        for label, value in args.batch_add_column_value:
            _check_forbidden_label(label, "--batch-add-column-value")
            specs.append(
                (
                    "add-column-value",
                    f"add #{label.lstrip('#')} value {value!r}",
                    lambda bid, lbl=label, val=value: writeops.action_add_column_value(
                        bid, lbl, val, quiet=True
                    ),
                )
            )
    if args.batch_set_title:
        specs.append(
            (
                "set-title",
                f"set title {args.batch_set_title!r}",
                lambda bid, t=args.batch_set_title: writeops.action_set_title(
                    bid, t, quiet=True
                ),
            )
        )
    if args.batch_set_authors:
        names = writeops.parse_author_names(
            args.batch_set_authors, "--batch-set-authors"
        )
        specs.append(
            (
                "set-authors",
                f"set authors to {' & '.join(names)}",
                lambda bid, n=names: writeops.action_set_authors(bid, n, quiet=True),
            )
        )
    if args.batch_set_pubdate:
        specs.append(
            (
                "set-pubdate",
                f"set pubdate {args.batch_set_pubdate!r}",
                lambda bid, v=args.batch_set_pubdate: writeops.action_set_pubdate(
                    bid, v, quiet=True
                ),
            )
        )
    if args.batch_clear_pubdate:
        specs.append(
            (
                "clear-pubdate",
                "clear pubdate",
                lambda bid: writeops.action_set_pubdate(bid, None, quiet=True),
            )
        )
    if args.batch_set_publisher:
        specs.append(
            (
                "set-publisher",
                f"set publisher {args.batch_set_publisher!r}",
                lambda bid, v=args.batch_set_publisher: writeops.action_set_publisher(
                    bid, v, quiet=True
                ),
            )
        )
    if args.batch_clear_publisher:
        specs.append(
            (
                "clear-publisher",
                "clear publisher",
                lambda bid: writeops.action_clear_publisher(bid, quiet=True),
            )
        )
    if args.batch_set_languages:
        specs.append(
            (
                "set-languages",
                f"set languages {args.batch_set_languages}",
                lambda bid, v=args.batch_set_languages: writeops.action_set_languages(
                    bid, v, quiet=True
                ),
            )
        )
    if args.batch_clear_languages:
        specs.append(
            (
                "clear-languages",
                "clear languages",
                lambda bid: writeops.action_clear_languages(bid, quiet=True),
            )
        )
    if args.batch_set_series:
        index = getattr(args, "series_index", None)
        specs.append(
            (
                "set-series",
                f"set series {args.batch_set_series!r}",
                lambda bid, n=args.batch_set_series, i=index: (
                    writeops.action_set_series(bid, n, i, quiet=True)
                ),
            )
        )
    if args.batch_clear_series:
        specs.append(
            (
                "clear-series",
                "clear series",
                lambda bid: writeops.action_clear_series(bid, quiet=True),
            )
        )
    if args.batch_set_series_index:
        try:
            index = float(args.batch_set_series_index)
        except ValueError:
            raise writeops._ArgError(
                f"--batch-set-series-index: index must be a number, got "
                f"{args.batch_set_series_index!r}"
            ) from None
        if not math.isfinite(index):
            # The engine refuses a non-finite index after write preflight
            # (#275); the door refuses it here, where it is still usage.
            raise writeops._ArgError(
                f"--batch-set-series-index: index must be a finite number, "
                f"got {args.batch_set_series_index!r}"
            ) from None
        specs.append(
            (
                "set-series-index",
                f"set series index {index:g}",
                lambda bid, i=index: writeops.action_set_series_index(
                    bid, i, quiet=True
                ),
            )
        )
    if args.batch_set_custom_series_index:
        label, raw_index = args.batch_set_custom_series_index
        # #318: the value-bearing flags' empty-string refusal covers the
        # pair form too; ''/"#" labels and a blank index passed dry-run
        # here and died only at preview/apply.
        _reject_empty(
            args.batch_set_custom_series_index, "--batch-set-custom-series-index"
        )
        # Normalized once and used everywhere (#534): "   #" reached the
        # blank check as a live label because lstrip only takes '#', and
        # the unstripped spelling then rode into the write.
        label = label.strip().lstrip("#").strip()
        if not label:
            # a bare "#" names no column after the prefix strips off
            raise writeops._ArgError(
                "--batch-set-custom-series-index: the column label is blank."
            )
        _check_forbidden_label(label, "--batch-set-custom-series-index")
        try:
            index = float(raw_index)
        except ValueError:
            raise writeops._ArgError(
                f"--batch-set-custom-series-index: index must be a number, "
                f"got {raw_index!r}"
            ) from None
        if not math.isfinite(index):
            raise writeops._ArgError(
                f"--batch-set-custom-series-index: index must be a finite "
                f"number, got {raw_index!r}"
            ) from None
        specs.append(
            (
                "set-custom-series-index",
                f"set #{label} index {index:g}",
                lambda bid, lbl=label, i=index: writeops.action_set_custom_series_index(
                    bid, lbl, i, quiet=True
                ),
            )
        )
    if args.batch_set_tags:
        tags = writeops._split_flag_list(args.batch_set_tags, "--batch-set-tags")
        specs.append(
            (
                "set-tags",
                f"set tags to {', '.join(tags)}",
                lambda bid, t=tags: writeops.action_set_tags(bid, t, quiet=True),
            )
        )
    if args.batch_set_timestamp:
        specs.append(
            (
                "set-timestamp",
                f"set timestamp {args.batch_set_timestamp!r}",
                lambda bid, v=args.batch_set_timestamp: writeops.action_set_timestamp(
                    bid, v, quiet=True
                ),
            )
        )
    for id_type, value in args.batch_set_identifier or ():
        specs.append(
            (
                "set-identifier",
                f"set identifier {id_type}={value!r}",
                lambda bid, t=id_type, v=value: writeops.action_set_identifier(
                    bid, t, v, quiet=True
                ),
            )
        )
    for id_type in args.batch_clear_identifier or ():
        specs.append(
            (
                "clear-identifier",
                f"clear identifier {id_type!r}",
                lambda bid, t=id_type: writeops.action_clear_identifier(
                    bid, t, quiet=True
                ),
            )
        )
    if args.batch_set_cover:
        has_cover = writeops.parse_cover_state(args.batch_set_cover)
        specs.append(
            (
                "set-cover",
                f"set cover flag to {has_cover}",
                lambda bid, h=has_cover: writeops.action_set_cover(bid, h, quiet=True),
            )
        )
    if args.batch_remove_format:
        specs.append(
            (
                "remove-format",
                f"remove format {args.batch_remove_format.upper()}",
                lambda bid, f=args.batch_remove_format: writeops.action_remove_format(
                    bid, f, quiet=True
                ),
            )
        )
    return specs


def _has_verbs(args) -> bool:
    # Value-bearing flags count by PRESENCE: an empty string is a real
    # argument whose refusal must reach the user, never a missing verb.
    # The store_true --batch-clear-* flags count by truthiness, since
    # their False default would read as present. The tuples live in
    # dests.py beside the lists they must stay disjoint from.
    return any(
        getattr(args, name, None) is not None for name in BATCH_VALUE_DESTS
    ) or any(getattr(args, name, False) for name in BATCH_BOOL_DESTS)


def _has_source(args, name: str) -> bool:
    value = getattr(args, name, None)
    return value is not None and value is not False


def _validate(args) -> None:
    """Usage-level validation; every refusal here is exit 2, nothing opened."""
    sources = [s for s in _SOURCES if _has_source(args, s)]
    if args.set_ids is not None and not args.set_ids.strip():
        raise _UsageError("--ids: no ids found")
    if args.from_manifest is not None and not args.from_manifest.strip():
        raise _UsageError("--from-manifest needs a non-empty path.")
    if len(sources) > 1:
        names = ", ".join(f"--{s.replace('_', '-')}" for s in sources)
        raise _UsageError(f"exactly one target source is allowed (got {names}).")
    if getattr(args, "from_search", None) is not None and not args.from_search.strip():
        # #99: the source truthiness gate reads a whitespace-only
        # expression as present, and the search engine strips it into an
        # all-books read -- so a blank filter authorized a whole-library
        # write. The refusal must precede backup or mutation; read
        # mode's empty-query contract is untouched.
        raise _UsageError(
            "--from-search: a blank expression is refused in set mode; "
            "an intentional whole-library write needs a meaningful selector."
        )
    if sources and not _has_verbs(args):
        raise _UsageError("a target source needs at least one --batch-* verb.")
    if not sources and _has_verbs(args):
        raise _UsageError(
            "--batch-* verbs need a target source: --ids, --from-search, "
            "--from-untagged, --from-manifest, or --from-pick."
        )
    singles = [
        d for d in writeops.SINGLE_BOOK_DESTS if getattr(args, d, None) is not None
    ]
    if singles and (sources or _has_verbs(args)):
        raise _UsageError(
            "single-book write verbs cannot be combined with set mode "
            f"(--{singles[0].replace('_', '-')}); run them separately."
        )
    if args.batch_clear_rating and args.from_manifest is None:
        raise _UsageError(
            "--batch-clear-rating is only legal with --from-manifest: the "
            "library NON-NEGOTIABLES ban bulk rating edits, and the manifest "
            "proves which ids that run imported."
        )
    if getattr(args, "series_index", None) is not None and not args.batch_set_series:
        raise _UsageError(
            "--series-index is only valid together with --batch-set-series in set mode."
        )
    if args.format not in (None, "json"):
        raise _UsageError("set writes support --format json only.")
    if args.commit_per_book and not args.apply:
        raise _UsageError("--commit-per-book is only meaningful with --apply.")
    if getattr(args, "preview", False) and args.apply:
        raise _UsageError(
            "--preview upgrades the dry run; it cannot combine with --apply."
        )
    if args.select:
        if not args.apply:
            raise _UsageError(
                "--select chooses what --apply writes; use --preview to look first."
            )
        if not (sys.stdin.isatty() and sys.stderr.isatty()):
            raise _UsageError("--select asks about each book, so it needs a terminal.")


def _run_one(results, wdb, book_id: int, label: str, make) -> None:
    try:
        _rc, status = make(book_id)(wdb)
        results.append(
            {
                "id": book_id,
                "verb": label,
                "status": status or "applied",
                "detail": None,
            }
        )
    except Exception as e:
        # Recorded and the loop continues; any failed row rolls the whole
        # batch back at the end, so a half-applied pass can never commit.
        results.append(
            {"id": book_id, "verb": label, "status": "failed", "detail": str(e)}
        )


def _counts(results, label: str) -> dict[str, int]:
    rows = [r for r in results if r["verb"] == label]
    counts = preview_summary_counts(rows)
    return {
        "applied": counts["applied"],
        "already": counts["already"],
        "failed": counts["failed"],
        # #318: a --commit-per-book rollback un-applies a book's verbs;
        # the per-verb totals say so instead of losing them between
        # applied and failed.
        "rolled_back": sum(1 for r in rows if r["status"] == "rolled_back"),
    }


def _report_text(
    args, target: str, specs, results, committed, backup: Path | None, book_count: int
) -> None:
    failures = [r for r in results if r["status"] == "failed"]
    if failures:
        # The module docstring's promise: quiet suppresses decoration,
        # never failure detail.
        print("Failures:", file=sys.stderr)
        for r in failures:
            print(f"  book {r['id']}, {r['verb']}: {r['detail']}", file=sys.stderr)
    if args.quiet:
        return
    print(f"Target: {target}")
    if backup is not None:
        print(f"Backed up metadata.db to {backup}")
    for _name, label, _make in specs:
        c = _counts(results, label)
        rolled = f", {c['rolled_back']} rolled back" if c["rolled_back"] else ""
        print(
            f"{label}: {c['applied']} applied, {c['already']} already-so, "
            f"{c['failed']} failed{rolled}"
        )
    applied = sum(1 for r in results if r["status"] == "applied")
    already = sum(1 for r in results if r["status"] == "already-so")
    if committed:
        if args.commit_per_book:
            head = f"Committed per book ({book_count} transactions)"
        else:
            head = "Committed as one transaction"
        print(
            f"{head}: {applied} applied, {already} already-so, {len(failures)} failed."
        )
    elif args.commit_per_book:
        rb = sorted({r["id"] for r in results if not r.get("book_committed", True)})
        kept = book_count - len(rb)
        print(
            f"Rolled back {len(rb)} of {book_count} book(s); "
            f"{kept} committed per book ({len(failures)} failure(s))."
        )
    else:
        print(
            f"Nothing was written: the whole pass rolled back "
            f"({len(failures)} failure(s))."
        )


def _report_json(
    target: str,
    verbs: list[str],
    results,
    committed: bool,
    dry_run: bool,
    ids: list[int],
    preview: dict | None = None,
    left_out: list[int] | None = None,
) -> None:
    payload = {
        "target": target,
        "ids": ids,
        "verbs": verbs,
        "results": results,
        "committed": committed,
        "dry_run": dry_run,
    }
    if preview is not None:
        payload["preview"] = preview
    if left_out is not None:
        payload["left_out"] = left_out
    print(json.dumps(payload))


def _preview_rows(handle, ids, specs) -> list[dict]:
    return [
        {"id": book_id, **run_action(handle, label, make(book_id))}
        for book_id in ids
        for _name, label, make in specs
    ]


def _dispatch_preview(args, db_path: str, target: str, specs, verbs, ids) -> int:
    """The ``--preview`` dry run: the same action closures against an
    isolated engine snapshot (preview.py), the structured ChangePlan in
    the report, nothing written. Exit 0 clean, 1 failed/unsupported row
    or a refusal, 2 usage (refusals up the call chain)."""

    def work(handle):
        return _preview_rows(handle, ids, specs)

    rc, rows, payload = preview_pass(db_path, work if ids else None)
    if rc:
        # The refusal's reason is already on stderr; no report pretends
        # the pass ran.
        return rc
    if getattr(args, "format", None) == "json":
        _report_json(target, verbs, rows, False, True, ids, preview=payload)
    else:
        _report_preview_text(args, target, specs, ids, rows, payload)
    return 1 if any(r["status"] in ("failed", "unsupported") for r in rows) else 0


def _report_preview_text(args, target: str, specs, ids, rows, payload) -> None:
    failed = [r for r in rows if r["status"] in ("failed", "unsupported")]
    if failed:
        # The module docstring's promise: quiet suppresses decoration,
        # never failure detail.
        print("Failures (the apply would fail):", file=sys.stderr)
        for r in failed:
            print(
                f"  book {r['id']}, {r['verb']}: [{r['status']}] {r['detail']}",
                file=sys.stderr,
            )
    if args.quiet:
        return
    print(
        "SET WRITE PREVIEW (isolated engine snapshot; nothing written; "
        "commit with --apply --backup-dir DIR)"
    )
    print(f"Target: {target}")
    listing = ", ".join(str(i) for i in ids) if ids else "(none)"
    print(f"Resolved {len(ids)} book(s): {listing}")
    print("Planned verbs (each applies to every targeted book):")
    for _name, label, _make in specs:
        print(f"  - {label}")
    print("Preview:")
    for line in render_plan_lines(payload):
        print(f"  {line}")
    applied = sum(1 for r in rows if r["status"] == "applied")
    already = sum(1 for r in rows if r["status"] == "already-so")
    # Unsupported rows are a separate count, not a subset of failed:
    # each status appears under exactly one number.
    plain_failed = sum(1 for r in failed if r["status"] == "failed")
    unsupported = sum(1 for r in rows if r["status"] == "unsupported")
    print(
        f"Preview summary: {applied} would apply, {already} already-so, "
        f"{plain_failed} failed, {unsupported} unsupported."
    )


def dispatch_set_write(args, db_path: str) -> int | None:
    """Set-mode entry point, called before dispatch_write so the
    single-book/set combination is rejected before anything executes.
    Returns the process exit code, or None when no set-mode flag is
    present (the caller falls through to single-book writes and reads)."""
    apply_mode = bool(getattr(args, "apply", False))
    dangling = (
        apply_mode
        or getattr(args, "backup_dir", None)
        or getattr(args, "commit_per_book", False)
        or getattr(args, "preview", False)
    )
    if not any(_has_source(args, s) for s in _SOURCES) and not _has_verbs(args):
        if dangling:
            print(
                "ERROR: --apply/--backup-dir/--commit-per-book/--preview need "
                "a target source and at least one --batch-* verb.",
                file=sys.stderr,
            )
            return 2
        return None

    try:
        _validate(args)
        specs = _collect_verbs(args)
    except (_UsageError, writeops._ArgError) as e:
        # parse_cover_state raises _ArgError: the same argument-level
        # refusal, not a traceback with exit 1.
        if str(e):
            print(f"ERROR: {e}", file=sys.stderr)
        return 2

    from cquarry.db import CalibreDB

    # The bulk-ratings carve-out, mechanically real: the --from-manifest
    # file must BE a valid (sealed) batch manifest, and the targets are
    # exactly the ids it records as imported. An arbitrary id file no
    # longer unlocks a bulk rating clear. Checked before the generic
    # id-list resolution, which would only reject the JSON's first byte.
    rating_manifest = None
    if args.batch_clear_rating and args.from_manifest is not None:
        from cquarry_cli import manifest as _manifest

        try:
            rating_manifest = _manifest.load(args.from_manifest)
        except (OSError, ValueError) as e:
            print(
                "ERROR: --batch-clear-rating requires a valid batch "
                f"manifest (the NON-NEGOTIABLES bulk-ratings ban); this "
                f"file does not validate as one: {e}",
                file=sys.stderr,
            )
            return 2

    def rails(backup: bool) -> tuple[int, str | None]:
        return guards.preflight_write_rails(
            db_path,
            backup_dir=args.backup_dir,
            require_backup=True,
            make_backup_now=backup,
            context_label="--apply",
            missing_backup_message=(
                "ERROR: --apply requires --backup-dir (back up metadata.db "
                "OUTSIDE the library directory)."
            ),
        )

    if apply_mode and (args.from_pick or args.select):
        # Refuse before asking anything, not after the answers are in.
        rc, _none = rails(False)
        if rc:
            return rc

    # Read-only resolution first: nothing writable is open yet.
    with CalibreDB(db_path) as db:
        try:
            if rating_manifest is not None:
                ids = sorted(
                    f["import"]["imported_id"]
                    for f in rating_manifest["files"]
                    if f["import"]["imported_id"]
                )
                # #318: the manifest's ids are targets like any other --
                # an empty set or ids the library has never seen are the
                # same usage refusal the id-list door raises, at every
                # mode (a deleted-id manifest used to pass dry-run).
                known = set(db.all_ids())
                unknown = [str(i) for i in ids if i not in known]
                if not ids:
                    raise _UsageError(
                        "the batch manifest records no imported ids; nothing to clear"
                    )
                if unknown:
                    raise _UsageError(
                        "the batch manifest names book(s) missing from the "
                        f"library: {', '.join(unknown[:8])}"
                        + (" ..." if len(unknown) > 8 else "")
                    )
                target = f"--from-manifest {args.from_manifest}"
            else:
                ids, target = _resolve_targets(args, db)
            derived = [
                s[2] for s in specs if isinstance(s[2], _FromTemplate | _RenameTag)
            ]
            for verb in derived:
                verb.bind(db, ids)
            # The label is the per-occurrence report identity, and bind()
            # may canonicalize it (_RenameTag's NEW spelling, #534): the
            # spec tuples are refreshed so dry run, preview and apply all
            # show what the write will actually do.
            specs = [
                (
                    name,
                    make.label
                    if isinstance(make, _RenameTag | _FromTemplate)
                    else label,
                    make,
                )
                for name, label, make in specs
            ]
        except _UsageError as e:
            print(f"ERROR: {e}", file=sys.stderr)
            return 2
        titles = (
            {b["id"]: b["title"] for b in db.list_books(ids=ids)} if args.select else {}
        )

    # The label is the per-occurrence identity in every report (two
    # --batch-add-tag flags must stay distinguishable); the machine name
    # in the specs tuples is only internal.
    verbs = list(dict.fromkeys(spec[1] for spec in specs))

    if not args.quiet:
        for verb in derived:
            if verb.lacking:
                shown = ", ".join(map(str, verb.lacking[:8]))
                more = " ..." if len(verb.lacking) > 8 else ""
                print(
                    f"{verb.label}: {len(verb.lacking)} book(s) lack a value it "
                    f"names and stay as they are: {shown}{more}",
                    file=sys.stderr,
                )

    left_out: list[int] | None = None
    nothing = args.from_pick and not ids
    if args.select and ids:
        rc, chosen = setreview.choose_books(
            db_path,
            ids,
            titles,
            lambda handle, some: _preview_rows(handle, some, specs),
        )
        if rc:
            return rc
        left_out = [i for i in ids if i not in set(chosen)]
        ids, nothing = chosen, not chosen
    if nothing:
        if getattr(args, "format", None) == "json":
            _report_json(
                target, verbs, [], False, not apply_mode, ids, left_out=left_out
            )
        elif not args.quiet:
            print("Nothing chosen. Nothing written.")
        return 0

    if not apply_mode:
        if getattr(args, "preview", False):
            return _dispatch_preview(args, db_path, target, specs, verbs, ids)
        if getattr(args, "format", None) == "json":
            # The resolved ids are part of the contract: a dry run that
            # hid them made the caller guess what --apply would touch.
            _report_json(target, verbs, [], False, True, ids)
        elif not args.quiet:
            print(
                "SET WRITE DRY RUN (nothing written; commit with "
                "--apply --backup-dir DIR)"
            )
            print(f"Target: {target}")
            listing = ", ".join(str(i) for i in ids) if ids else "(none)"
            print(f"Resolved {len(ids)} book(s): {listing}")
            print("Planned verbs (each applies to every targeted book):")
            for _name, label, _make in specs:
                print(f"  - {label}")
        return 0

    rc, backup_str = rails(bool(ids))
    if rc:
        return rc
    if not ids:
        from cquarry_cli.backups import validate_backup_dir

        try:
            validate_backup_dir(db_path, args.backup_dir)
        except ValueError as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 2
        if getattr(args, "format", None) == "json":
            _report_json(target, verbs, [], False, False, ids)
        elif not args.quiet:
            print("No books matched. Nothing written.")
        return 0
    backup = Path(backup_str)

    import sqlite3 as _sqlite3

    from cquarry.write import WritableCalibreDB

    results: list[dict] = []
    committed = False
    rolled_back_books: list[int] = []
    try:
        with WritableCalibreDB(db_path) as wdb:
            if args.commit_per_book:
                # The escape hatch, for real: each book is its own
                # outermost batch, so a huge pass bounds the blast radius
                # of any one failure -- a book whose verbs failed rolls
                # back alone and the pass continues.
                for book_id in ids:
                    start = len(results)
                    try:
                        with wdb.batch():
                            for _name, label, make in specs:
                                _run_one(results, wdb, book_id, label, make)
                            if any(r["status"] == "failed" for r in results[start:]):
                                raise _RollbackNeeded()
                    except (
                        _RollbackNeeded,
                        _sqlite3.Error,
                        ValueError,
                        RuntimeError,
                        OSError,
                    ) as e:
                        rolled_back_books.append(book_id)
                        if not isinstance(e, _RollbackNeeded):
                            detail = (
                                guards.format_lock_error(e).removeprefix("ERROR: ")
                                if isinstance(e, _sqlite3.OperationalError)
                                else guards.format_recovery_error(e)
                                if isinstance(e, guards.RecoveryPendingError)
                                else str(e)
                            )
                            print(f"ERROR: book {book_id}: {detail}", file=sys.stderr)
                            results.append(
                                {
                                    "id": book_id,
                                    "verb": "commit book changes",
                                    "status": "failed",
                                    "detail": detail,
                                }
                            )
                        for r in results[start:]:
                            r["book_committed"] = False
                            if r["status"] in ("applied", "already-so"):
                                # The book's batch rolled back: those
                                # verbs wrote nothing and must not read
                                # as applied in any report.
                                r["status"] = "rolled_back"
                    else:
                        for r in results[start:]:
                            r["book_committed"] = True
                committed = not rolled_back_books
            else:
                with wdb.batch():
                    for book_id in ids:
                        for _name, label, make in specs:
                            _run_one(results, wdb, book_id, label, make)
                    if any(r["status"] == "failed" for r in results):
                        raise _RollbackNeeded()
                committed = True
    except _RollbackNeeded:
        committed = False
    except guards.RecoveryPendingError as e:
        print(f"ERROR: {guards.format_recovery_error(e)}", file=sys.stderr)
        return 1
    except _sqlite3.OperationalError as e:
        print(guards.format_lock_error(e), file=sys.stderr)
        return 1
    except (_sqlite3.Error, ValueError, RuntimeError) as e:
        # #318: batch.__exit__ can raise the engine's validation errors
        # (ValueError) and integrity errors (sqlite3.IntegrityError, a
        # DatabaseError); they are run-time refusals with a clean exit 1,
        # never tracebacks.
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    except OSError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1

    if getattr(args, "format", None) == "json":
        _report_json(target, verbs, results, committed, False, ids, left_out=left_out)
    else:
        if left_out and not args.quiet:
            print(f"Left out {len(left_out)} book(s): {', '.join(map(str, left_out))}")
        _report_text(args, target, specs, results, committed, backup, len(ids))
    return 0 if committed else 1
