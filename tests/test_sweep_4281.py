"""Regression pins for the 2026-12-22 audit fix wave (v4.28.1, issues
#299-#320). One class per issue; every test names the defect it pins so
the wave's fixes stay named after the findings that demanded them."""

import contextlib
import io
import json
import os
import sqlite3
import struct
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from _fixtures import SCHEMA as _SCHEMA

from cquarry_cli import manifest, writeops
from cquarry_cli.backups import validate_backup_dir
from cquarry_cli.cli import main
from cquarry_cli.guards import preflight_write_rails


def _library(path, books):
    """The canonical schema at ``path`` with the given books seeded."""
    con = sqlite3.connect(path)
    try:
        con.executescript(_SCHEMA)
        from _fixtures import seed_book

        for spec in books:
            seed_book(con, **spec)
        con.commit()
    finally:
        con.close()
    return path


class _CliCase(unittest.TestCase):
    """A temp library, closed-Calibre mocked, main() captured in-process."""

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.db_path = str(self.root / "metadata.db")
        self.enterContext(
            mock.patch("cquarry_cli.guards.calibre_running", return_value=False)
        )

    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with (
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(err),
        ):
            code = main(list(argv))
        return code, out.getvalue(), err.getvalue()


_MINIMAL_OPF = (
    '<?xml version="1.0" encoding="UTF-8"?>\n'
    '<package xmlns="http://www.idpf.org/2007/opf" '
    'xmlns:dc="http://purl.org/dc/elements/1.1/" version="2.0" '
    'unique-identifier="bookid">\n'
    "  <metadata>\n"
    "    <dc:title>Mutated Title</dc:title>\n"
    "    <dc:creator>New Author</dc:creator>\n"
    '    <dc:identifier id="bookid">urn:uuid:11111111-2222-3333-4444-555555555555</dc:identifier>\n'
    "  </metadata>\n"
    "</package>\n"
)


class TestSetFromOpfPreviewRefusal(_CliCase):
    """#304: --set-from-opf ignored --preview; --preview --apply mutated
    the library, and a lock escaped the lock-error door."""

    def setUp(self):
        super().setUp()
        _library(
            self.db_path,
            [dict(book_id=1, title="Old Title", authors=("A, Author",))],
        )
        self.opf = self.root / "book.opf"
        self.opf.write_text(_MINIMAL_OPF, encoding="utf-8")

    def _title(self):
        con = sqlite3.connect(self.db_path)
        try:
            return con.execute("SELECT title FROM books WHERE id=1").fetchone()[0]
        finally:
            con.close()

    def test_preview_apply_refuses_with_exit_2_and_no_mutation(self):
        code, _, err = self.run_cli(
            "--db",
            self.db_path,
            "--set-from-opf",
            "1",
            str(self.opf),
            "--preview",
            "--apply",
            "--backup-dir",
            str(self.root / "bak"),
        )
        self.assertEqual(code, 2, err)
        self.assertIn("--preview", err)
        self.assertEqual(self._title(), "Old Title")
        self.assertFalse(
            (self.root / "bak").exists(), "a backup was taken for a refused run"
        )

    def test_preview_alone_refuses_with_exit_2(self):
        code, _, err = self.run_cli(
            "--db", self.db_path, "--set-from-opf", "1", str(self.opf), "--preview"
        )
        self.assertEqual(code, 2, err)
        self.assertIn("--preview", err)

    def test_lock_error_maps_to_the_lock_door(self):
        import sqlite3 as _sqlite3
        from types import SimpleNamespace

        dead = mock.MagicMock()
        dead.return_value.__enter__.side_effect = _sqlite3.OperationalError(
            "database is locked"
        )
        err = io.StringIO()
        with (
            mock.patch("cquarry.write.WritableCalibreDB", dead),
            contextlib.redirect_stderr(err),
        ):
            from cquarry_cli import writeops

            # out of tree: the library IS self.root, so the backup lands
            # beside it in the temp parent
            outside = str(self.root.with_name(self.root.name + "-bak"))
            args = SimpleNamespace(
                set_from_opf=("1", str(self.opf)),
                db=self.db_path,
                apply=True,
                backup_dir=outside,
                quiet=False,
                preview=False,
            )
            code = writeops.write_from_opf(args)
        self.assertEqual(code, 1)
        self.assertIn("write lock", err.getvalue())


class TestSetLinkMapForbiddenColumns(_CliCase):
    """#305: --set-link-map wrote link values onto the NON-NEGOTIABLES
    columns without refusal."""

    def setUp(self):
        super().setUp()
        _library(self.db_path, [dict(book_id=1, title="T", authors=("A",))])

    def test_hash_prefixed_and_bare_labels_refuse_at_the_door(self):
        for label in (
            "#reading_status",
            "reading_status",
            "#status",
            "status",
            "#date_read",
            "DATE_READ",
        ):
            with self.subTest(label=label):
                code, _, err = self.run_cli(
                    "--db",
                    self.db_path,
                    "--set-link-map",
                    label,
                    "Read=https://example.com",
                )
                self.assertEqual(code, 2, err)
                self.assertIn("banned", err)

    def test_direct_action_call_raises_the_arg_error(self):

        with self.assertRaises(writeops._ArgError):
            writeops.action_set_link_map("reading_status", {"Read": "https://x"})


class TestBackupDirRefusals(_CliCase):
    """#308: blank/whitespace --backup-dir resolved into CWD (or a
    literal "   " directory) and run_notes_write(None) snapshotted into
    CWD/None."""

    def test_validate_backup_dir_refuses_blank_and_whitespace(self):
        for value in ("", "   ", None):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    validate_backup_dir(self.db_path, value)

    def test_preflight_refuses_blank_before_the_calibre_probe(self):
        # make_backup_now=False used to skip validation entirely, and a
        # running Calibre masked an in-tree destination as exit 1; both
        # are usage (exit 2) at step 1 now.
        rc, _ = preflight_write_rails(
            self.db_path,
            backup_dir="   ",
            require_backup=True,
            make_backup_now=False,
            check_calibre=False,
        )
        self.assertEqual(rc, 2)
        rc, _ = preflight_write_rails(
            self.db_path,
            backup_dir=str(self.root),
            require_backup=True,
            check_calibre=True,
            make_backup_now=True,
            calibre_probe=lambda: True,
        )
        self.assertEqual(rc, 2)

    def test_run_notes_write_refuses_none_before_stringifying(self):
        # The seam stringified backup_dir into "None" and snapshotted
        # into <cwd>/None; with the refusal the engine is never reached.

        cwd = os.getcwd()
        os.chdir(self.root)
        try:
            rc = writeops.run_notes_write(
                self.db_path, writeops.NotesWriteOp(), backup_dir=None
            )
        finally:
            os.chdir(cwd)
        self.assertEqual(rc, 2)
        self.assertFalse((self.root / "None").exists())


class TestManifestSealCoversVerdictAndFormat(_CliCase):
    """#310: the HMAC seal omitted per-file verdict and format, so a
    post-sign flip passed verification and could settle the phase-2
    duplicate gate; validate() also skipped non-dict lossy/import."""

    def _signed_manifest(self):
        man = manifest.new_manifest(os.path.join(self.root, "dl"))
        entry = manifest.new_file_entry("book.epub")
        entry.update(size=10, provenance="p", format="EPUB")
        entry["verdict"] = "approved_for_import"
        entry["lossy"] = {"flagged": False, "repairs": []}
        manifest.add_file(man, entry)
        manifest.approve(man, ["book.epub"])
        manifest.sign(man)
        return man

    def test_verdict_flip_fails_the_seal(self):
        man = self._signed_manifest()
        man["files"][0]["verdict"] = "duplicate_refused"
        self.assertFalse(manifest.verify_seal(man))
        self.assertTrue(manifest.validate(man, check_approval_pairing=False))

    def test_format_flip_fails_the_seal(self):
        man = self._signed_manifest()
        man["files"][0]["format"] = "PDF"
        self.assertFalse(manifest.verify_seal(man))

    def test_re_sign_seals_the_flipped_verdict_cleanly(self):
        man = self._signed_manifest()
        man["files"][0]["verdict"] = "quarantined"
        with mock.patch(
            "cquarry_cli.manifest.approved_from_verdicts",
            return_value=sorted(man["approved_for_import"]),
        ):
            # re-sign after a deliberate edit is the documented repair path
            man["approved_for_import"] = []
            manifest.sign(man)
        self.assertTrue(manifest.verify_seal(man))

    def test_validate_refuses_non_dict_lossy_and_import(self):
        man = self._signed_manifest()
        man["files"][0]["lossy"] = None
        man["files"][0]["import"] = ["not", "an", "object"]
        errors = manifest.validate(man)
        self.assertTrue(any("lossy must be an object" in e for e in errors))
        self.assertTrue(any("import must be an object" in e for e in errors))

    def test_validate_refuses_non_list_approved_for_import(self):
        man = self._signed_manifest()
        man["approved_for_import"] = None
        errors = manifest.validate(man)
        self.assertTrue(any("must be a list" in e for e in errors))
        self.assertTrue(all("TypeError" not in e for e in errors))


class TestPhase2SummaryNamesTheOnDiskBackup(unittest.TestCase):
    """#299: the phase-2 summary printed a backup name a caller could
    not find on disk; it reads the file back now (name + byte size)."""

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.library = self.root / "library"
        self.downloads = self.root / "downloads"
        self.library.mkdir()
        self.downloads.mkdir()
        self.db_path = str(self.library / "metadata.db")
        _library(self.db_path, [])
        # phase 2 stamps provenance into #source: register the column the
        # way test_run's _RUN_SCHEMA does
        con = sqlite3.connect(self.db_path)
        con.executescript(
            """
            CREATE TRIGGER acquisition_fixture_uuid AFTER INSERT ON books
            BEGIN
                UPDATE books SET uuid = lower(hex(randomblob(16))) WHERE id = NEW.id;
            END;
            INSERT INTO library_id (uuid) VALUES (lower(hex(randomblob(16))));
            CREATE TABLE custom_column_10 (id INTEGER PRIMARY KEY, value TEXT UNIQUE);
            CREATE TABLE books_custom_column_10_link (book INTEGER, value INTEGER,
                UNIQUE(book, value));
            INSERT INTO custom_columns (id, label, name, datatype, is_multiple,
                editable, display, normalized) VALUES (10, 'source', 'Source',
                'enumeration', 0, 1, '{"enum_values": ["Standard Ebooks"]}', 1);
            CREATE TABLE custom_column_11 (id INTEGER PRIMARY KEY, value TEXT UNIQUE);
            CREATE TABLE books_custom_column_11_link (book INTEGER, value INTEGER,
                UNIQUE(book, value));
            INSERT INTO custom_columns (id, label, name, datatype, is_multiple,
                editable, display, normalized) VALUES (11, 'audience', 'Audience', 'text',
                1, 1, '{}', 1);
            """
        )
        con.commit()
        con.close()
        self.enterContext(
            mock.patch("cquarry_cli.guards.calibre_running", return_value=False)
        )

    def test_summary_prints_an_existing_file_of_that_size(self):
        from cquarry_cli.run import run_phase2

        path = self.downloads / "Fifth Head.epub"
        path.write_bytes(b"EPUBDATA")
        man = manifest.new_manifest(str(self.downloads))
        entry = manifest.new_file_entry(str(path))
        entry["size"] = path.stat().st_size
        entry["provenance"] = "Standard Ebooks"
        entry["stamps"] = {
            "title": "Fifth Head",
            "authors": ["Ann Leckie"],
            "isbn": "9780000000000",
        }
        entry["verdict"] = "approved_for_import"
        manifest.add_file(man, entry)
        manifest.approve(man, [str(path)])
        manifest.sign(man)
        manifest_path = self.root / "batch.json"
        manifest.save(man, str(manifest_path))
        out, err = io.StringIO(), io.StringIO()
        with (
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(err),
            mock.patch("cquarry_cli.run._fetch_metadata", return_value="no_result"),
        ):
            rc = run_phase2(
                str(manifest_path),
                self.db_path,
                backup_dir=str(self.root / "backups"),
            )
        self.assertEqual(rc, 0, err.getvalue())
        line = next(
            ln
            for ln in out.getvalue().splitlines()
            if ln.startswith("Phase 2:") and "backup" in ln
        )
        # "backup NAME (N bytes)": the named file exists at that size.
        import re

        match = re.search(r"backup (\S+) \((\d+) bytes\)", line)
        self.assertIsNotNone(match, line)
        name, size = match.group(1), int(match.group(2))
        on_disk = self.root / "backups" / name
        self.assertTrue(on_disk.is_file(), line)
        self.assertEqual(on_disk.stat().st_size, size)


class TestSearchShowIdPrefixes(_CliCase):
    """#301: --search --show-id rendered no id prefixes on the text
    listing (the --recent class, unfixed on the search door)."""

    def setUp(self):
        super().setUp()
        _library(
            self.db_path,
            [
                dict(book_id=1, title="Alpha", authors=("A",)),
                dict(book_id=2, title="Beta", authors=("B",)),
            ],
        )

    def test_text_listing_carries_id_prefixes(self):
        code, out, err = self.run_cli(
            "--db", self.db_path, "--search", "id:<=2", "--show-id"
        )
        self.assertEqual(code, 0, err)
        self.assertIn("* [1] Alpha", out)
        self.assertIn("* [2] Beta", out)

    def test_without_the_flag_no_prefixes_render(self):
        code, out, _ = self.run_cli("--db", self.db_path, "--search", "id:<=2")
        self.assertEqual(code, 0)
        self.assertNotIn("[1]", out)


def _make_deflate_epub(path: Path, members: dict) -> None:
    """A real ZIP_DEFLATED EPUB: container + the given doc members."""
    opf_name = "content.opf"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("mimetype", "application/epub+zip")
        z.writestr(
            "META-INF/container.xml",
            '<?xml version="1.0"?><container version="1.0" '
            'xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
            '<rootfiles><rootfile full-path="content.opf" '
            'media-type="application/oebps-package+xml"/></rootfiles></container>',
        )
        z.writestr(
            opf_name,
            '<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf" '
            'xmlns:dc="http://purl.org/dc/elements/1.1/" version="2.0">'
            "<metadata><dc:title>T</dc:title><dc:creator>A</dc:creator></metadata>"
            "<manifest><item id='c1' href='ch1.xhtml' media-type='application/xhtml+xml'/></manifest>"
            "<spine><itemref idref='c1'/></spine></package>",
        )
        for name, text in members.items():
            z.writestr(name, text)


def _corrupt_member(path: Path, member: str) -> None:
    """Flip the first deflate block's type bits: the member's stream
    inflates as zlib.error (never just a CRC complaint)."""
    raw = bytearray(path.read_bytes())
    idx = raw.find(member.encode())
    header = idx - 30
    name_len, extra_len = struct.unpack("<HH", raw[header + 26 : header + 30])
    data_start = header + 30 + name_len + extra_len
    raw[data_start] ^= 0x06
    path.write_bytes(bytes(raw))


class TestCorruptEpubMembersFailTheirRow(_CliCase):
    """#302: a corrupt DEFLATE member raised zlib.error/EOFError past
    every guard -- stamp intake crashed the batch and stamp evidence
    blanked a valid front sample."""

    def test_stamp_intake_plans_a_failed_row_not_a_crash(self):
        from cquarry_cli.intake import extract_stamp_evidence, stamp_intake

        path = self.root / "Broken.opf Book.epub"
        _make_deflate_epub(path, {"ch1.xhtml": "<html><p>Front text.</p></html>"})
        _corrupt_member(path, "content.opf")
        # the ebook-meta seed is not the seam under test; hand the flow a
        # usable seed so the corrupt OPF member is what fails
        seed = (
            {"title": "T", "author(s)": "A"},
            None,
        )
        with mock.patch.object(
            extract_stamp_evidence, "ebook_meta_evidence_seed", return_value=seed
        ):
            row = stamp_intake._plan_row(path)
        self.assertIn("embedded metadata", row.error or "")

        # the same corruption in the OPF of a clean seed is the crash
        # class this fix closes: without the widened catch the batch
        # aborts with zlib.error instead of recording a failed row.

    def test_evidence_keeps_the_front_when_a_tail_member_is_corrupt(self):
        from cquarry_cli.intake import extract_stamp_evidence

        path = self.root / "Tail Broken.epub"
        _make_deflate_epub(
            path,
            {
                "ch1.xhtml": "<html><body>"
                + "Front text here. " * 40
                + "</body></html>",
                "copyright.xhtml": "<html><body>ISBN 9780195019193</body></html>",
            },
        )
        _corrupt_member(path, "copyright.xhtml")
        row = extract_stamp_evidence._row(path, copyright_doc=True)
        self.assertTrue(row["front"], "a corrupt tail blanked the front sample")


class TestRunAddPlanning(_CliCase):
    """#303: --empty planned through a live WritableCalibreDB (twice,
    before the --apply rails) and dry-run plans ignored --tags/--languages."""

    def setUp(self):
        super().setUp()
        _library(self.db_path, [dict(book_id=1, title="Seeded", authors=("A",))])

    def test_apply_without_backup_dir_never_opens_a_write_handle(self):

        calls = []
        with mock.patch("cquarry.write.WritableCalibreDB") as dead:
            dead.side_effect = lambda *a, **k: calls.append(a) or mock.MagicMock()
            code, _, err = self.run_cli(
                "--db",
                self.db_path,
                "run",
                "add",
                "--empty",
                "--title",
                "T",
                "--authors",
                "A",
                "--apply",
            )
        self.assertEqual(code, 2, err)
        self.assertEqual(calls, [], "add_book ran before the --backup-dir rail")

    def test_empty_dry_run_plans_exactly_once(self):
        opened = []

        class _Probe:
            def __init__(self, _path):
                opened.append(self)
                self._batch = mock.MagicMock()

            def batch(self):
                return self._batch()

            def add_book(self, *a, **k):
                return {"predicted_id": 2, "books_row": {"path": "Author A/T (2)"}}

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        with mock.patch("cquarry.write.WritableCalibreDB", _Probe):
            code, out, err = self.run_cli(
                "--db",
                self.db_path,
                "run",
                "add",
                "--empty",
                "--title",
                "T",
                "--authors",
                "A",
            )
        self.assertEqual(code, 0, err)
        self.assertEqual(len(opened), 1, "the --empty dry run opened the db twice")

    def test_plan_rows_carry_the_tag_and_language_overrides(self):

        overrides = {
            "title": "Embedded Title",
            "authors": ["Old Author"],
            "tags": ["OldTag"],
            "languages": ["fra"],
        }
        epub = self.root / "book.epub"
        epub.write_bytes(b"EPUB")
        with mock.patch.object(
            run_add_module(), "_read_embedded", return_value=overrides
        ):
            code, out, err = self.run_cli(
                "--db",
                self.db_path,
                "run",
                "add",
                str(epub),
                "--tags",
                "NewTag",
                "--languages",
                "eng",
                "--format",
                "json",
            )
        self.assertEqual(code, 0, err)
        plan = json.loads(out)["plan"][0]
        self.assertEqual(plan["tags"], ["NewTag"])
        self.assertEqual(plan["languages"], ["eng"])


def run_add_module():
    from cquarry_cli import run_add

    return run_add


class TestPrefixFlagsBeforeCommands(_CliCase):
    """#306: prefix --format/--apply/--backup-dir/--quiet before plugin
    and intake subcommands were clobbered by the subparsers' defaults."""

    def setUp(self):
        super().setUp()
        _library(self.db_path, [dict(book_id=1, title="T", authors=("A",))])
        self.enterContext(
            mock.patch.dict(
                os.environ, {"CQUARRY_PLUGIN_HOME": str(self.root / "plugins")}
            )
        )

    def test_format_json_plugin_list_emits_json(self):
        code, out, err = self.run_cli("--format", "json", "plugin", "list")
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["plugins"], {})

    def test_format_md_plugin_list_is_the_verb_refusal(self):
        code, _, err = self.run_cli("--format", "md", "plugin", "list")
        self.assertEqual(code, 2, err)
        self.assertIn("json only", err)

    def test_apply_and_backup_dir_reach_an_intake_verb(self):
        captured = {}
        with mock.patch(
            "cquarry_cli.intake.common.invoke",
            side_effect=lambda handler, args: (
                captured.update(apply=args.apply, backup_dir=args.backup_dir) or 0
            ),
        ):
            code, _, err = self.run_cli(
                "--apply", "--backup-dir", str(self.root), "reconcile", str(self.root)
            )
        self.assertEqual(code, 0, err)
        self.assertTrue(captured.get("apply"))
        self.assertEqual(captured.get("backup_dir"), str(self.root))

    def test_quiet_reaches_an_intake_verb(self):
        captured = {}
        with mock.patch(
            "cquarry_cli.intake.common.invoke",
            side_effect=lambda handler, args: captured.update(quiet=args.quiet) or 0,
        ):
            code, _, _ = self.run_cli("--quiet", "validate", str(self.root))
        self.assertEqual(code, 0)
        self.assertTrue(captured.get("quiet"))


class TestBlankIntakeBackupArgument(_CliCase):
    def test_refuses_before_inspecting_inputs(self):
        _library(self.db_path, [])
        target = self.root / "incoming"
        target.mkdir()
        epub = target / "fixture.epub"
        pdf = target / "fixture.pdf"
        epub.touch()
        pdf.touch()
        stamps = self.root / "stamps.json"
        stamps.write_text("{}", encoding="utf-8")
        commands = (
            ("reconcile", self.db_path),
            ("stamp", "epub", str(epub), "--title", "Fixture"),
            ("stamp", "pdf", str(pdf), "--title", "Fixture"),
            ("stamp", "drive", str(stamps), str(target)),
            ("stamp", "intake", str(target)),
        )
        for command in commands:
            for value in ("", "  "):
                flags = ("--apply", "--backup-dir", value)
                for argv in ((*command, *flags), (*flags, *command)):
                    with self.subTest(argv=argv):
                        code, _, err = self.run_cli(*argv)
                        self.assertEqual(code, 2, err)
                        self.assertIn("--backup-dir is blank", err)
        self.assertEqual(set(self.root.iterdir()), {target, stamps, Path(self.db_path)})
        self.assertEqual(set(target.iterdir()), {epub, pdf})


class TestRunJsonPurity(_CliCase):
    """#307: refresh-sizes printed a text line before its JSON payload
    and notes --apply --format json --quiet emitted nothing."""

    def setUp(self):
        super().setUp()
        # a tag on the book: the notes seam plans against live entities
        _library(
            self.db_path,
            [dict(book_id=1, title="T", authors=("A",), tags=("Probe",))],
        )

    def test_refresh_sizes_json_is_parseable_alone(self):
        code, out, err = self.run_cli(
            "--db",
            self.db_path,
            "run",
            "refresh-sizes",
            "--apply",
            "--backup-dir",
            str(self.root.with_name(self.root.name + "-b")),
            "--format",
            "json",
        )
        self.assertEqual(code, 0, err)
        payload = json.loads(out)
        self.assertIn("refreshed", payload)

    def test_refresh_sizes_stays_inside_the_library(self):
        # 5.13.2 (#432)
        library = self.root / "lib"
        inside = library / "Good (1)"
        inside.mkdir(parents=True)
        db = library / "metadata.db"
        _library(
            str(db),
            [dict(book_id=n, title=f"T{n}", authors=("A",)) for n in range(1, 6)],
        )
        outside = self.root / "outside"
        outside.mkdir()
        for folder in (self.root, outside, inside, library):
            (folder / "escaped.epub").write_bytes(b"0123456789")
        (library / "Linked").symlink_to(outside)
        (inside / "folder.epub").mkdir()
        paths = {1: "..", 2: str(outside), 3: "Linked", 4: "Good (1)", 5: "Good (1)"}
        names = {4: "../../outside/escaped", 5: "escaped"}
        with contextlib.closing(sqlite3.connect(db)) as con, con:
            con.execute("DELETE FROM data")
            for bid, path in paths.items():
                con.execute("UPDATE books SET path = ? WHERE id = ?", (path, bid))
                con.execute(
                    "INSERT INTO data (book, format, uncompressed_size, name) "
                    "VALUES (?, 'EPUB', 1, ?)",
                    (bid, names.get(bid, "escaped")),
                )
            con.execute(
                "INSERT INTO data (book, format, uncompressed_size, name) "
                "VALUES (5, 'PDF', 1, 'folder')"
            )
        code, out, err = self.run_cli(
            "--db", str(db), "run", "refresh-sizes", "--format", "json"
        )
        self.assertEqual(code, 0, err)
        self.assertEqual(
            json.loads(out)["mismatches"],
            [{"path": "Good (1)", "format": "EPUB", "stored": 1, "actual": 10}],
        )
        code, out, err = self.run_cli(
            *("--db", str(db), "run", "refresh-sizes", "--format", "json", "--apply"),
            *("--backup-dir", str(self.root.with_name(self.root.name + "-b"))),
        )
        self.assertEqual((code, json.loads(out)["refreshed"]), (0, 1), err)

    def test_notes_apply_json_quiet_still_emits_the_envelope(self):
        # The emission branch is the seam under test (#307), not the
        # engine tier: the writer is mocked and the sidecar absent (its
        # plan refusals degrade to empty rows by contract).
        doc = self.root / "note.html"
        doc.write_text("<p>note</p>")
        with mock.patch("cquarry_cli.writeops.run_notes_write", return_value=0):
            code, out, err = self.run_cli(
                "--db",
                self.db_path,
                "run",
                "notes",
                "--set-note",
                "tags",
                "1",
                str(doc),
                "--apply",
                "--backup-dir",
                str(self.root.with_name(self.root.name + "-b")),
                "--format",
                "json",
                "--quiet",
            )
        self.assertEqual(code, 0, err)
        payload = json.loads(out)
        self.assertEqual(payload["op"], "set")
        self.assertTrue(payload["applied"])


class TestSentinelPubdateExports(_CliCase):
    """#309: Calibre's unset-pubdate sentinels (0101/0100) exported as
    literal years in BibTeX and the LibraryThing DATE column."""

    def setUp(self):
        super().setUp()
        _library(
            self.db_path,
            [
                dict(
                    book_id=1, title="Undated New", authors=("A",), pubdate="0101-01-01"
                ),
                dict(
                    book_id=2,
                    title="Undated Legacy",
                    authors=("B",),
                    pubdate="0100-01-01",
                ),
                dict(book_id=3, title="Dated", authors=("C",), pubdate="1965-07-01"),
            ],
        )

    def test_bibtex_omits_sentinel_years_and_keeps_real_ones(self):
        from cquarry.db import CalibreDB

        from cquarry_cli.bibtex import write_bibtex

        out = self.root / "catalog.bib"
        db = CalibreDB(self.db_path)
        try:
            write_bibtex(db, [1, 2, 3], str(out))
        finally:
            db.close()
        text = out.read_text()
        self.assertNotIn("year = {0101}", text)
        self.assertNotIn("year = {0100}", text)
        self.assertIn("year = {1965}", text)

    def test_the_book_page_leaves_unset_dates_out(self):
        # 5.13.2 (#439)
        for bid, shown in ((1, False), (2, False), (3, True)):
            _code, out, _err = self.run_cli("--db", self.db_path, "--book", str(bid))
            self.assertEqual("published " in out, shown, out)

    def test_librarything_leaves_sentinel_dates_empty(self):
        from cquarry.db import CalibreDB

        from cquarry_cli.modes.librarything import build_rows

        db = CalibreDB(self.db_path)
        try:
            read, main = build_rows(db, False, None)
        finally:
            db.close()
        # rows are the fixed 11-column CSV lists; DATE is column 2
        by_title = {r[0]: r[2] for r in read + main}
        self.assertEqual(by_title["Undated New"], "")
        self.assertEqual(by_title["Undated Legacy"], "")
        self.assertEqual(by_title["Dated"], "1965")

    def test_librarything_quiet_suppresses_the_empty_note(self):
        from cquarry_cli.modes.librarything import run_librarything_export

        empty_root = self.root.with_name(self.root.name + "-empty")
        (empty_root / "library").mkdir(parents=True)
        empty_db = str(empty_root / "library" / "metadata.db")
        _library(empty_db, [])
        from cquarry.db import CalibreDB

        db = CalibreDB(empty_db)
        err = io.StringIO()
        try:
            with contextlib.redirect_stderr(err):
                rc = run_librarything_export(db, str(empty_root / "lt-out"), quiet=True)
        finally:
            db.close()
        self.assertEqual(rc, 0)
        self.assertNotIn("No books to export", err.getvalue())


class TestOpfApplyIdentifierRules(_CliCase):
    """#311: apply_opf_metadata wrote uuid/calibre into the identifiers
    table, opf_isbn stopped at the first malformed schemed ISBN, and
    fields={'isbn'} with the old default dropped the ISBN entirely."""

    _OPF = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<package xmlns="http://www.idpf.org/2007/opf" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/" '
        'xmlns:opf="http://www.idpf.org/2007/opf" version="2.0">\n'
        "  <metadata>\n"
        "    <dc:title>T</dc:title>\n"
        "    <dc:creator>A</dc:creator>\n"
        '    <dc:identifier opf:scheme="uuid">11111111-2222-3333-4444-555555555555</dc:identifier>\n'
        '    <dc:identifier opf:scheme="calibre">99</dc:identifier>\n'
        '    <dc:identifier opf:scheme="isbn">not-an-isbn</dc:identifier>\n'
        '    <dc:identifier opf:scheme="isbn">9780131103627</dc:identifier>\n'
        '    <dc:identifier opf:scheme="goodreads">12345</dc:identifier>\n'
        "  </metadata>\n"
        "</package>\n"
    )

    def setUp(self):
        super().setUp()
        _library(self.db_path, [dict(book_id=1, title="T", authors=("A",))])
        self.opf = self.root / "record.opf"
        self.opf.write_text(self._OPF, encoding="utf-8")

    def _identifiers(self):
        con = sqlite3.connect(self.db_path)
        try:
            return dict(
                con.execute("SELECT type, val FROM identifiers WHERE book=1").fetchall()
            )
        finally:
            con.close()

    def test_uuid_and_calibre_schemes_never_reach_identifiers(self):
        from cquarry_cli.opf_apply import apply_opf_metadata

        ok, detail = apply_opf_metadata(self.db_path, 1, str(self.opf))
        self.assertTrue(ok, detail)
        ids = self._identifiers()
        self.assertNotIn("uuid", ids)
        self.assertNotIn("calibre", ids)
        self.assertEqual(ids.get("isbn"), "9780131103627")
        self.assertEqual(ids.get("goodreads"), "12345")

    def test_fields_isbn_writes_the_isbn_with_defaults(self):
        from cquarry_cli.opf_apply import apply_opf_metadata

        ok, detail = apply_opf_metadata(self.db_path, 1, str(self.opf), fields={"isbn"})
        self.assertTrue(ok, detail)
        self.assertEqual(self._identifiers().get("isbn"), "9780131103627")


class TestNcxUidConvergence(unittest.TestCase):
    """#313: a dtb:uid comparison against the RAW attribute text made a
    uid with XML entity characters rewrite the archive on every pass."""

    def test_entity_uid_is_already_in_sync(self):
        from cquarry_cli.epubdates import _ncx_with_synced_uid

        ncx = '<meta name="dtb:uid" content="urn:id:a&amp;b"/>'
        self.assertEqual(_ncx_with_synced_uid(ncx, "urn:id:a&b"), ncx)

    def test_real_difference_still_rewrites(self):
        from cquarry_cli.epubdates import _ncx_with_synced_uid

        ncx = '<meta name="dtb:uid" content="urn:id:old"/>'
        out = _ncx_with_synced_uid(ncx, "urn:id:a&b")
        self.assertIsNotNone(out)
        self.assertIn("urn:id:a&amp;b", out)

    def test_prefix_lookup_scopes_to_package_and_metadata(self):
        from cquarry_cli.epubdates import _opf_prefix_of

        child_only = (
            '<package xmlns="http://www.idpf.org/2007/opf" version="2.0">'
            '<metadata><dc:identifier xmlns:opfs="http://www.idpf.org/2007/opf">x</dc:identifier></metadata>'
            "</package>"
        )
        # a binding on a child element does not count...
        self.assertIsNone(_opf_prefix_of(child_only))
        bound = (
            '<package xmlns="http://www.idpf.org/2007/opf" version="2.0">'
            '<metadata xmlns:opf="http://www.idpf.org/2007/opf"/>'
            "</package>"
        )
        self.assertEqual(_opf_prefix_of(bound), "opf")
        # a fully prefixed package binds on <o:package>/<o:metadata>;
        # the OPF URI's own prefix is what the lookup returns
        prefixed = (
            '<o:package xmlns:o="http://www.idpf.org/2007/opf" version="3.0">'
            "<o:metadata/></o:package>"
        )
        self.assertEqual(_opf_prefix_of(prefixed), "o")


class TestIntakeHardening314(_CliCase):
    """#314: placeholder ISBN-10s bound as duplicates, ExifTool failures
    skipped silently, filename author guesses rode any creator tag, and
    isbn_snips skipped the HTML unescape."""

    def test_placeholder_isbn10s_never_bind(self):
        from cquarry_cli.intake import screen_duplicate

        self.assertIsNone(screen_duplicate._isbn13_form("0000000000"))
        self.assertIsNone(screen_duplicate._isbn13_form("0123456789"))
        self.assertFalse(screen_duplicate._isbn_shaped("0000000000"))
        # real shapes still bind
        self.assertIsNotNone(screen_duplicate._isbn13_form("9780131103627"))

    def test_exiftool_failure_raises_in_seed_mode(self):
        from cquarry_cli.intake import stamp_pdf

        result = mock.MagicMock(returncode=1, stdout="", stderr="boom")
        with mock.patch.object(stamp_pdf, "_run_exiftool", return_value=result):
            with self.assertRaises(RuntimeError):
                stamp_pdf._exiftool_arbitration_readback(
                    Path("x.pdf"), raise_on_error=True
                )
        # fail-closed default is untouched
        with mock.patch.object(stamp_pdf, "_run_exiftool", return_value=result):
            self.assertEqual(
                stamp_pdf._exiftool_arbitration_readback(Path("x.pdf")), {}
            )

    def test_isbn_snips_decodes_html_entities(self):
        from cquarry_cli.intake.extract_stamp_evidence import _isbn_snips

        snips = _isbn_snips("ISBN 978&#8209;0&#8209;13&#8209;110362&#8209;7")
        self.assertTrue(snips)
        self.assertTrue(any("978" in s and "110362" in s for s in snips))

    def test_unrelated_creator_never_vouches_for_the_author_seed(self):
        from cquarry_cli.intake import extract_stamp_evidence, stamp_intake

        epub = self.root / "Wrong Author.epub"
        _make_deflate_epub(
            epub,
            {"ch1.xhtml": "<html><p>text</p></html>"},
        )
        seed = ({"title": "T", "author(s)": "Filename Guess [Sort]"}, None)
        with mock.patch.object(
            extract_stamp_evidence, "ebook_meta_evidence_seed", return_value=seed
        ):
            row = stamp_intake._plan_row(epub)
        self.assertNotIn("authors", row.fields)


class TestRunOperandHardening(_CliCase):
    """#315: leading-hyphen operands reached ebook-meta/ebook-device as
    options, --timeout 0 fell through to the default, and a catalog
    write failure escaped as a traceback."""

    def setUp(self):
        super().setUp()
        # the library nested one level down: --dest and friends refuse
        # anything inside the library directory
        (self.root / "library").mkdir()
        self.db_path = str(self.root / "library" / "metadata.db")
        _library(self.db_path, [dict(book_id=1, title="T", authors=("A",))])

    def test_read_embedded_spells_leading_dash_paths_absolutely(self):
        from cquarry_cli import run_add

        seen = {}
        probe = mock.MagicMock(returncode=1, stdout="", stderr="")

        def fake_run(cmd, **kwargs):
            seen["cmd"] = cmd
            return probe

        with (
            mock.patch("shutil.which", return_value="/usr/bin/ebook-meta"),
            mock.patch("cquarry_cli.run._run", side_effect=fake_run),
        ):
            run_add._read_embedded("-book.epub")
        self.assertEqual(seen["cmd"][0], "ebook-meta")
        self.assertFalse(seen["cmd"][1].startswith("-"))

    def test_device_targets_are_normalized_before_the_spawn(self):
        seen = {}
        probe = mock.MagicMock(returncode=0, stdout="", stderr="")

        def fake_run(cmd, **kwargs):
            seen["cmd"] = cmd
            return probe

        with (
            mock.patch("shutil.which", return_value="/usr/bin/ebook-device"),
            mock.patch("cquarry_cli.headless.subprocess.run", side_effect=fake_run),
        ):
            code, _, err = self.run_cli(
                "--db",
                self.db_path,
                "run",
                "device",
                "--device-cp",
                "-local.epub",
                "/mnt/dev/",
                "--apply",
            )
        self.assertEqual(code, 0, err)
        self.assertEqual(seen["cmd"][0], "ebook-device")
        self.assertFalse(seen["cmd"][2].startswith("-"))
        self.assertEqual(seen["cmd"][3], "/mnt/dev/")

    def test_cover_source_timeout_zero_is_usage_before_the_plan(self):
        code, _, err = self.run_cli(
            "--db", self.db_path, "run", "cover-source", "--timeout", "0"
        )
        self.assertEqual(code, 2, err)
        self.assertIn("must be positive", err)

    def test_catalog_bibtex_write_failure_is_a_clean_exit(self):
        out = self.root / "catalog.bib"
        with mock.patch(
            "cquarry_cli.bibtex.write_bibtex",
            side_effect=OSError("disk full"),
        ):
            code, _, err = self.run_cli(
                "--db",
                self.db_path,
                "run",
                "catalog-bibtex",
                "--dest",
                str(out),
                "--apply",
            )
        self.assertEqual(code, 1, err)
        self.assertIn("ERROR:", err)


class TestBareBookModeConflict(_CliCase):
    """#316: bare --book parsed to [] and dodged the mutual-exclusion
    check by table order; both orders refuse identically now."""

    def setUp(self):
        super().setUp()
        (self.root / "library").mkdir()
        self.db_path = str(self.root / "library" / "metadata.db")
        _library(self.db_path, [dict(book_id=1, title="T", authors=("A",))])

    def test_both_orders_refuse_the_combination(self):
        for argv in (
            ("--stats", "--book"),
            ("--book", "--stats"),
            ("--info", "--book"),
            ("--book", "--info"),
        ):
            with self.subTest(argv=argv):
                code, _, err = self.run_cli("--db", self.db_path, *argv)
                self.assertEqual(code, 2, err)
                self.assertIn("mutually exclusive", err)


def _load_test_plugins_helpers():
    """Sibling test modules load by path (the discovery rule); this
    imports test_plugins' plugin-tree helpers without a plain import."""
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "test_plugins_helpers",
        Path(__file__).with_name("test_plugins.py"),
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestPluginHostHardening(_CliCase):
    """#317: WriteGate.apply crashed unpacking a bare NotesWriteOp,
    load_plugin broke on dotted names and symlinked parents, cmd_run
    exited 1 on a missing library, and a local --force refresh skipped
    the removed-plugin check."""

    def test_apply_names_the_notes_verbs_instead_of_unpack_crash(self):
        from cquarry_cli.plugins.gates import WriteGate

        gate = WriteGate()
        with self.assertRaises(ValueError) as caught:
            gate.apply(
                self.db_path,
                [gate.plan_notes(gc_resources=True)],
                backup_dir=str(self.root.with_name(self.root.name + "-b")),
            )
        self.assertIn("apply_notes", str(caught.exception))

    def test_dotted_manifest_name_loads_a_dotted_entry(self):
        helpers = _load_test_plugins_helpers()
        home = self.root / "plugin-home"
        home.mkdir()
        plugin_dir = home / "my.plugin"
        plugin_dir.mkdir()
        (plugin_dir / "cquarry-plugin.toml").write_text(
            helpers._manifest_text("my.plugin").replace(
                'entry = "example_plugin:register"',
                'entry = "sub.mod:register"',
            )
        )
        sub = plugin_dir / "sub"
        sub.mkdir()
        (sub / "__init__.py").write_text("")
        (sub / "mod.py").write_text("def register(context):\n    return {}\n")
        from cquarry_cli.plugins.gates import PluginContext
        from cquarry_cli.plugins.harness import load_plugin
        from cquarry_cli.plugins.manifest import load_manifest

        manifest_ = load_manifest(plugin_dir / "cquarry-plugin.toml")
        context = PluginContext(
            plugin_name=manifest_.name,
            capabilities=manifest_.capabilities,
            db_path=self.db_path,
            dry_run=True,
            backup_dir=None,
        )
        # the load itself is the pin: the dotted name used to die in
        # import_module before register could run
        register = load_plugin(manifest_, context)
        self.assertIsNotNone(register)

    def test_symlinked_plugin_home_still_resolves_the_entry(self):
        helpers = _load_test_plugins_helpers()
        real_home = self.root / "real-home"
        real_home.mkdir()
        helpers._write_plugin(real_home, "linked_plugin")
        link = self.root / "link-home"
        link.symlink_to(real_home)
        from cquarry_cli.plugins.gates import PluginContext
        from cquarry_cli.plugins.harness import load_plugin
        from cquarry_cli.plugins.manifest import load_manifest

        manifest_ = load_manifest(link / "linked_plugin" / "cquarry-plugin.toml")
        context = PluginContext(
            plugin_name=manifest_.name,
            capabilities=manifest_.capabilities,
            db_path=self.db_path,
            dry_run=True,
            backup_dir=None,
        )
        verbs = load_plugin(manifest_, context)
        self.assertIsNotNone(verbs)

    def test_cmd_run_missing_library_is_usage_exit_2(self):
        helpers = _load_test_plugins_helpers()
        home = self.root / "plugin-home"
        source = self.root / "runner-src"
        source.mkdir()
        helpers._write_plugin(source, "runner")
        with mock.patch.dict(os.environ, {"CQUARRY_PLUGIN_HOME": str(home)}):
            code, _, err = self.run_cli("plugin", "add", str(source), "--yes")
            self.assertEqual(code, 0, err)
            with mock.patch(
                "cquarry.helpers.find_db", side_effect=FileNotFoundError("gone")
            ):
                code, _, err = self.run_cli("plugin", "run", "runner")
        self.assertEqual(code, 2, err)
        self.assertIn("no calibre library found", err)

    def test_local_force_refresh_detects_removed_plugins(self):
        helpers = _load_test_plugins_helpers()
        home = self.root / "plugin-home"
        home.mkdir()
        source = self.root / "local-src"
        plugin_dir = helpers._write_plugin(source, "local_writer")
        with mock.patch.dict(os.environ, {"CQUARRY_PLUGIN_HOME": str(home)}):
            code, _, err = self.run_cli("plugin", "add", str(source), "--yes")
            self.assertEqual(code, 0, err)
            # remove the installed plugin from the source, then re-add
            import shutil as _shutil

            _shutil.rmtree(plugin_dir)
            code, _, err = self.run_cli(
                "plugin", "add", str(source), "--force", "--yes"
            )
        self.assertEqual(code, 1, err)
        self.assertIn("missing upstream", err)


class TestSchemaWriteParity318(_CliCase):
    """#318: empty-string flags dodged the company refusal, dry-run
    passed shapes preview/apply refuse, --quiet leaked text, and the
    from-manifest targets never validated."""

    def setUp(self):
        super().setUp()
        (self.root / "library").mkdir()
        self.db_path = str(self.root / "library" / "metadata.db")
        _library(self.db_path, [dict(book_id=1, title="T", authors=("A",))])

    def test_saved_search_write_refuses_empty_string_book_flags(self):
        for argv in (
            ("--saved-search-add", "Foo", "tags:a", "--ids", ""),
            ("--saved-search-add", "Foo", "tags:a", "--batch-set-title", ""),
        ):
            with self.subTest(argv=argv):
                code, _, err = self.run_cli("--db", self.db_path, *argv)
                self.assertEqual(code, 2, err)
                self.assertIn("refuse company", err)

    def test_vl_add_onto_existing_name_refuses_the_dry_run(self):
        backup = str(self.root.with_name(self.root.name + "-b"))
        code, _, err = self.run_cli(
            "--db",
            self.db_path,
            "--vl-add",
            "Wing",
            "tags:one",
            "--apply",
            "--backup-dir",
            backup,
        )
        self.assertEqual(code, 0, err)
        code, _, err = self.run_cli(
            "--db", self.db_path, "--vl-add", "Wing", "tags:two"
        )
        self.assertEqual(code, 2, err)
        self.assertIn("already exists", err)

    def test_blank_meta_name_refuses_the_dry_run(self):
        code, _, err = self.run_cli(
            "--db", self.db_path, "--set-column-meta", "source", "--meta-name", ""
        )
        self.assertEqual(code, 2, err)
        self.assertIn("blank", err)

    def test_quiet_dry_run_prints_nothing(self):
        code, out, err = self.run_cli(
            "--db", self.db_path, "--saved-search-add", "Quiet", "tags:one", "--quiet"
        )
        self.assertEqual(code, 0, err)
        self.assertEqual(out, "")

    def test_from_manifest_targets_validate_against_the_library(self):
        from cquarry_cli import manifest as _manifest

        man = _manifest.new_manifest(str(self.root))
        entry = _manifest.new_file_entry("book.epub")
        entry.update(size=5, provenance="p")
        entry["verdict"] = "approved_for_import"
        entry["import"] = {
            "imported_id": 404,
            "download_outcome": None,
            "clears": {"tags_removed": 0, "rating_cleared": False},
            "fixes": [],
            "clobber_watch": None,
        }
        _manifest.add_file(man, entry)
        _manifest.approve(man, ["book.epub"])
        _manifest.sign(man)
        path = self.root / "batch.json"
        _manifest.save(man, str(path))
        for argv in (("--batch-clear-rating", "--from-manifest", str(path)),):
            with self.subTest(argv=argv):
                code, _, err = self.run_cli("--db", self.db_path, *argv)
                self.assertEqual(code, 2, err)
                self.assertIn("missing from the library", err)

    def test_empty_custom_series_index_label_refuses_at_dry_run(self):
        code, _, err = self.run_cli(
            "--db",
            self.db_path,
            "--ids",
            "1",
            "--batch-set-custom-series-index",
            "#",
            "2",
        )
        self.assertEqual(code, 2, err)
        self.assertIn("blank", err)
        code, _, err = self.run_cli(
            "--db",
            self.db_path,
            "--ids",
            "1",
            "--batch-set-custom-series-index",
            "#source",
            "",
        )
        self.assertEqual(code, 2, err)
        self.assertIn("refused", err)


class TestTuiHardening319(unittest.TestCase):
    """#319: the TUI accepted non-finite series indices, reset the
    terminal before its last prompt, and a blank notes field ran."""

    def _tui(self):
        from cquarry_cli import tui

        return tui

    def test_series_index_rejects_non_finite(self):
        tui = self._tui()
        notified = []
        written = []
        answers = iter(["Series", "nan"])
        with (
            mock.patch.object(tui, "ask", side_effect=lambda *a, **k: next(answers)),
            mock.patch.object(tui, "_notify", side_effect=notified.append),
            mock.patch.object(
                tui.writeops, "op_set_series", side_effect=lambda *a: written.append(a)
            ),
        ):
            tui._edit_set_series("/tmp/db", 1)
        self.assertTrue(any("finite" in n for n in notified))
        self.assertEqual(written, [])

    def test_blank_notes_field_cancels_the_show(self):
        tui = self._tui()
        shown = []
        answers = iter(["s", ""])
        with (
            mock.patch.object(tui, "ask", side_effect=lambda *a, **k: next(answers)),
            mock.patch.object(
                tui, "run_notes_show", side_effect=lambda *a, **k: shown.append(a)
            ),
            mock.patch.object(tui, "prompt_int", side_effect=AssertionError("reached")),
        ):
            tui._action_notes(mock.MagicMock(), "/tmp/db")
        self.assertEqual(shown, [])

    def test_fts_resets_the_terminal_after_its_last_prompt(self):
        tui = self._tui()
        order = []
        with (
            mock.patch.object(tui, "ask", return_value="tags:fic"),
            mock.patch.object(
                tui,
                "ask_yn",
                side_effect=lambda *a, **k: order.append("ask_yn") or False,
            ),
            mock.patch.object(
                tui,
                "reset_terminal",
                side_effect=lambda: order.append("reset"),
            ),
            mock.patch.object(tui, "_capture_report", return_value=None),
        ):
            tui._action_fts_search(mock.MagicMock(), "/tmp/db")
        self.assertEqual(order, ["ask_yn", "reset"])


class Test320PhaseHardening(_CliCase):
    """#320: the acquisition phases' edge-case failures, pinned one per
    sub-fix (the reviewer's gap: the wave shipped these untested)."""

    def setUp(self):
        super().setUp()
        self.library = self.root / "library"
        self.library.mkdir()
        self.downloads = self.root / "downloads"
        self.downloads.mkdir()
        self.db_path = str(self.library / "metadata.db")
        _library(self.db_path, [])

    def _phase2_manifest(self, entries, decisions=()):
        import sys

        sys.path.insert(0, str(Path(__file__).parent))
        man = manifest.new_manifest(str(self.downloads))
        for name, entry_kwargs in entries:
            entry = manifest.new_file_entry(name)
            entry.update(**entry_kwargs)
            entry["verdict"] = "approved_for_import"
            entry.setdefault("lossy", {"flagged": False, "repairs": []})
            manifest.add_file(man, entry)
        manifest.approve(man, [name for name, _ in entries])
        for kind, detail in decisions:
            manifest.add_decision(man, kind, **detail)
        manifest.sign(man)
        path = self.root / "batch.json"
        manifest.save(man, str(path))
        return path

    def _run_phase2(self, manifest_path):
        from cquarry_cli.run import run_phase2

        out, err = io.StringIO(), io.StringIO()
        with (
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(err),
            mock.patch("cquarry_cli.run._fetch_metadata", return_value="no_result"),
        ):
            rc = run_phase2(
                str(manifest_path),
                self.db_path,
                backup_dir=str(self.root.with_name(self.root.name + "-b")),
            )
        return rc, out.getvalue(), err.getvalue()

    def _register_phase2_columns(self):
        con = sqlite3.connect(self.db_path)
        con.executescript(
            """
            INSERT INTO library_id (uuid) VALUES (lower(hex(randomblob(16))));
            CREATE TABLE custom_column_10 (id INTEGER PRIMARY KEY, value TEXT UNIQUE);
            CREATE TABLE books_custom_column_10_link (book INTEGER, value INTEGER,
                UNIQUE(book, value));
            INSERT INTO custom_columns (id, label, name, datatype, is_multiple,
                editable, display, normalized) VALUES (10, 'source', 'Source',
                'enumeration', 0, 1, '{"enum_values": ["Standard Ebooks"]}', 1);
            CREATE TABLE custom_column_11 (id INTEGER PRIMARY KEY, value TEXT UNIQUE);
            CREATE TABLE books_custom_column_11_link (book INTEGER, value INTEGER,
                UNIQUE(book, value));
            INSERT INTO custom_columns (id, label, name, datatype, is_multiple,
                editable, display, normalized) VALUES (11, 'audience', 'Audience', 'text',
                1, 1, '{}', 1);
            """
        )
        con.commit()
        con.close()

    def test_copy_back_survives_a_symlinked_tmpdir(self):
        from cquarry_cli.run_phases import phase1

        import shutil as _shutil

        real_tmp = Path(tempfile.mkdtemp(prefix="cq-vet-real-"))
        self.addCleanup(_shutil.rmtree, real_tmp, True)
        link_root = self.root / "link-tmp"
        link_root.mkdir()
        link_tmp = link_root / "link"
        link_tmp.symlink_to(real_tmp)
        epub = self.downloads / "Book.epub"
        epub.write_bytes(b"EPUB")
        replaced = {}

        def fake_replace(src, dst):
            replaced[str(dst)] = str(src)

        def fake_phase1(stage, *, apply_lossy):
            resolved = str((Path(stage) / "Book.epub").resolve())
            return {
                "books": [{"path": resolved, "repair": {"applied": True, "fixes": []}}],
                "decisions": [{"files": [resolved], "detail": f"Review {resolved}"}],
            }

        with (
            mock.patch.object(tempfile, "tempdir", str(link_tmp)),
            mock.patch.object(phase1.run, "_bindery_phase1", side_effect=fake_phase1),
            mock.patch.object(
                phase1, "_replace_repaired_epub", side_effect=fake_replace
            ),
        ):
            report = phase1._vet_bindery_inventory(
                str(self.downloads), [str(epub)], apply_lossy=True
            )
        self.assertEqual(report["books"][0]["path"], str(epub))
        self.assertEqual(
            report["decisions"], [{"files": [str(epub)], "detail": f"Review {epub}"}]
        )
        self.assertEqual(
            replaced,
            {str(epub.resolve()): replaced.get(str(epub.resolve()))},
            "the repaired-EPUB copy-back never fired under the symlinked TMPDIR",
        )

    def test_consent_without_a_file_key_reaches_the_clean_refusal(self):
        self._register_phase2_columns()
        path = self.downloads / "Flagged.epub"
        path.write_bytes(b"EPUB")
        entry_kwargs = {
            "size": path.stat().st_size,
            "provenance": "Standard Ebooks",
            "lossy": {"flagged": True, "repairs": [{"fix": "strip", "applied": False}]},
        }
        manifest_path = self._phase2_manifest(
            [(str(path), entry_kwargs)],
            decisions=[("lossy_consent", {"resolution": "apply"})],
        )
        rc, _, err = self._run_phase2(manifest_path)
        self.assertEqual(rc, 2, err)
        self.assertIn("all-or-nothing", err)

    def test_vanished_approved_file_refuses_before_import(self):
        self._register_phase2_columns()
        path = self.downloads / "Gone.epub"
        path.write_bytes(b"EPUBDATA")
        manifest_path = self._phase2_manifest(
            [(str(path), {"size": 8, "provenance": "p"})]
        )
        path.unlink()
        rc, _, err = self._run_phase2(manifest_path)
        self.assertEqual(rc, 2, err)
        self.assertIn("Gone.epub", err)
        self.assertFalse(Path(str(manifest_path) + ".receipt.json").exists())

    def test_phase3_prints_stderr_for_any_nonzero_bindery_exit(self):
        from cquarry_cli.run import run_phase3

        self._register_phase2_columns()
        con = sqlite3.connect(self.db_path)
        from _fixtures import seed_book

        con.executescript("BEGIN")
        seed_book(con, 10, "New Import", authors=("X",), uuid="uuid-10")
        seed_book(con, 11, "Tagged Import", authors=("X",), uuid="uuid-11")
        con.execute(
            "INSERT INTO data (book,format,name,uncompressed_size) VALUES (10,'EPUB','New Import',10),(11,'EPUB','Tagged Import',10)"
        )
        con.commit()
        con.close()
        man = manifest.new_manifest(str(self.downloads))
        for bid in (10, 11):
            entry = manifest.new_file_entry(f"book{bid}.epub")
            entry["import"]["imported_id"] = bid
            manifest.add_file(man, entry)
        from _fixtures import seed_acquisition_receipt

        manifest_path = self.root / "batch.json"
        seed_acquisition_receipt(self.db_path, manifest_path, man)
        answers = self.root / "answers.json"
        answers.write_text(json.dumps({"10": {"tags": ["Curated"]}}))
        dead_bindery = mock.Mock(returncode=3, stdout="", stderr="boom")
        captured = mock.Mock(returncode=0, stderr="", stdout="")
        err = io.StringIO()
        with (
            contextlib.redirect_stderr(err),
            mock.patch("cquarry_cli.run.capture", return_value=captured),
            mock.patch("cquarry_cli.run.shutil.which", return_value="/usr/bin/bindery"),
            mock.patch("cquarry_cli.run._run", return_value=dead_bindery),
        ):
            rc = run_phase3(
                manifest_path,
                self.db_path,
                answer_file=answers,
                backup_dir=str(self.root / "phase3-backups"),
            )
        self.assertEqual(rc, 1)
        self.assertIn("exited 3", err.getvalue())
        self.assertIn("boom", err.getvalue())

    def test_phase_timeout_maps_to_exit_one(self):
        import subprocess as _subprocess

        from types import SimpleNamespace

        from cquarry_cli.run import dispatch_run

        args = SimpleNamespace(
            phase="phase1",
            dir=str(self.downloads),
            db=self.db_path,
            manifest=None,
            bindery_report=None,
            stamp=None,
            apply_lossy=False,
            quarantine=None,
            quiet=False,
            exclude_dirs=None,
            exclude_globs=None,
        )
        from cquarry_cli import run as run_module

        err = io.StringIO()
        with (
            contextlib.redirect_stderr(err),
            mock.patch.object(
                run_module,
                "run_phase1",
                side_effect=_subprocess.TimeoutExpired(
                    cmd=["bindery", "run", "phase1"], timeout=3600
                ),
            ),
        ):
            rc = dispatch_run(args)
        self.assertEqual(rc, 1)
        self.assertIn("timed out", err.getvalue())

    def _flush_setup(self):
        # real Calibre-shaped book directories: the engine's path helper
        # refuses anything that is not <author>/<title (id)>
        con = sqlite3.connect(self.db_path)
        con.execute(
            "CREATE TABLE IF NOT EXISTS metadata_dirtied (book INT, "
            "seq INTEGER PRIMARY KEY AUTOINCREMENT, format TEXT, "
            "timestamp TIMESTAMP)"
        )
        dirs = []
        for bid, stem in ((1, "b1"), (2, "b2")):
            rel = f"Author X/{stem.title()} ({bid})"
            book_dir = self.library / rel
            book_dir.mkdir(parents=True)
            (book_dir / f"{stem}.epub").write_bytes(b"EPUB")
            dirs.append(rel)
        con.executescript(
            f"""
            INSERT INTO books (id,title,sort,author_sort,timestamp,pubdate,
                has_cover,last_modified,series_index,path,uuid) VALUES
                (1,'B1','B1','A','2020-01-01','2020-01-01',0,'2020-01-01',1.0,'{dirs[0]}','u1'),
                (2,'B2','B2','A','2020-01-01','2020-01-01',0,'2020-01-01',1.0,'{dirs[1]}','u2');
            INSERT INTO data (book,format,name,uncompressed_size) VALUES
                (1,'EPUB','b1',5),(2,'EPUB','b2',5);
            INSERT INTO metadata_dirtied (book) VALUES (1),(2);
            """
        )
        con.commit()
        con.close()
        return self.library / dirs[0] / "b1.epub"

    def test_flush_chunk_failure_keeps_earlier_chunks_normalized(self):
        self._flush_setup()
        normalized = []

        def fake_normalize(path, **kwargs):
            normalized.append(str(path))
            return mock.Mock(dates=[1], identifiers=[1], ncx=[1])

        calls = []

        def fake_run(cmd, **kw):
            calls.append(cmd)
            if len(calls) == 1:
                return mock.Mock(returncode=0, stdout="", stderr="")
            return mock.Mock(returncode=1, stdout="", stderr="embed boom")

        with (
            mock.patch(
                "cquarry_cli.integrate.shutil.which", return_value="/usr/bin/calibredb"
            ),
            mock.patch("subprocess.run", side_effect=fake_run),
            mock.patch(
                "cquarry_cli.integrate.inspect_metadata_edit", return_value=None
            ),
            mock.patch(
                "cquarry_cli.integrate.normalize_epub", side_effect=fake_normalize
            ),
        ):
            code, _, err = self.run_cli(
                "--db",
                self.db_path,
                "run",
                "flush",
                "--apply",
                "--backup-dir",
                str(self.root.with_name(self.root.name + "-b")),
                "--chunk",
                "1",
            )
        self.assertEqual(code, 1, err)
        self.assertIn("embed boom", err)
        self.assertEqual(
            len(normalized), 1, "the embedded chunk's EPUB was not normalized"
        )
        self.assertTrue(normalized[0].endswith("b1.epub"))


class Test316HelpInterceptPins(unittest.TestCase):
    """#316's helpcli half: only a real option-position help token
    intercepts, and an unknown verb named before --help is the
    unknown-verb error."""

    def _handle(self, argv):
        from cquarry_cli import helpcli

        return helpcli.handle_help(list(argv))

    def test_unknown_run_verb_before_help_is_exit_2(self):
        code, text = self._handle(["run", "bogus", "--help"])
        self.assertEqual(code, 2)
        self.assertIn("unknown run verb", text)

    def test_help_in_a_value_slot_never_intercepts(self):
        # --set-title's fixed arity consumes -h raw; the trailing-x shape
        # is argparse's own error, not a topic lookup
        self.assertIsNone(self._handle(["--set-title", "1", "-h"]))
        self.assertIsNone(self._handle(["--set-title", "1", "-h", "x"]))

    def test_post_terminator_and_starved_option_never_intercept(self):
        self.assertIsNone(self._handle(["--", "-h", "x"]))
        self.assertIsNone(self._handle(["--restrict", "--help", "tags:fic"]))


class Test318RemainingPins(_CliCase):
    """#318's sub-fixes the reviewer found untested: the duplicate
    column dry-run refusal, the empty from-manifest refusal, the
    rolled_back totals, and the widened batch/preview catch lists."""

    def setUp(self):
        super().setUp()
        (self.root / "library").mkdir()
        self.db_path = str(self.root / "library" / "metadata.db")
        _library(self.db_path, [dict(book_id=1, title="T", authors=("A",))])

    def test_duplicate_column_add_refuses_the_plain_dry_run(self):
        con = sqlite3.connect(self.db_path)
        con.execute(
            "INSERT INTO custom_columns (id, label, name, datatype, is_multiple,"
            " editable, display, normalized) "
            "VALUES (1, 'genre', 'Genre', 'text', 0, 1, '{}', 1)"
        )
        con.commit()
        con.close()
        code, _, err = self.run_cli(
            "--db", self.db_path, "--add-custom-column", "genre", "Genre", "text"
        )
        self.assertEqual(code, 2, err)
        self.assertIn("already exists", err)

    def test_from_manifest_without_imported_ids_refuses(self):
        from cquarry_cli import manifest as _manifest

        man = _manifest.new_manifest(str(self.root))
        entry = _manifest.new_file_entry("book.epub")
        entry.update(size=5, provenance="Standard Ebooks")
        entry["verdict"] = "approved_for_import"
        _manifest.add_file(man, entry)
        _manifest.approve(man, ["book.epub"])
        _manifest.sign(man)
        path = self.root / "empty.json"
        _manifest.save(man, str(path))
        code, _, err = self.run_cli(
            "--db", self.db_path, "--batch-clear-rating", "--from-manifest", str(path)
        )
        self.assertEqual(code, 2, err)
        self.assertIn("no imported ids", err)

    def test_counts_pin_the_rolled_back_total(self):
        from cquarry_cli.setwrite import _counts

        results = [
            {"verb": "add-tag", "status": "applied"},
            {"verb": "add-tag", "status": "rolled_back"},
            {"verb": "add-tag", "status": "failed"},
        ]
        counts = _counts(results, "add-tag")
        self.assertEqual(counts["rolled_back"], 1)
        self.assertEqual(counts["applied"], 1)

    def test_batch_validation_error_is_a_clean_exit_one(self):
        class _BoomBatch:
            def __enter__(self):
                raise ValueError("engine said no")

            def __exit__(self, *exc):
                return False

        class _BoomWriter:
            def __init__(self, _path):
                pass

            def batch(self):
                return _BoomBatch()

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        with mock.patch("cquarry.write.WritableCalibreDB", _BoomWriter):
            code, _, err = self.run_cli(
                "--db",
                self.db_path,
                "--ids",
                "1",
                "--batch-add-tag",
                "X",
                "--apply",
                "--backup-dir",
                str(self.root.with_name(self.root.name + "-b")),
            )
        self.assertEqual(code, 1, err)
        self.assertIn("engine said no", err)

    def test_preview_engine_value_error_is_a_clean_exit_one(self):
        from cquarry_cli import preview

        rc, rows, payload = preview.preview_pass(
            self.db_path, lambda handle: (_ for _ in ()).throw(ValueError("bad plan"))
        )
        self.assertEqual(rc, 1)
        self.assertEqual(rows, [])


if __name__ == "__main__":
    unittest.main()
