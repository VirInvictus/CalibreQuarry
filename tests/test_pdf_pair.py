"""``check pdf-pair``: does a rewritten PDF still hold the source's pages? (#380)

Every comparison case runs twice from the same synthetic documents: once with
stand-ins for the PDF tools, so hosts without them (CI) still cover the logic,
and once through the installed qpdf and poppler.
"""

import contextlib
import io
import json
import re
import shutil
import subprocess
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest import mock

from cquarry_cli import acquisition
from cquarry_cli.cli import main
from cquarry_cli.intake import compare_pdf

_TOOLS = ("qpdf", "pdftotext", "pdftoppm")
_REF = re.compile(r"\d+ \d+ R\Z")


def document(pages, *, info=None, first=1, flate=False, catalog=None, extra=None):
    """Objects in qpdf's JSON spelling. ``first`` shifts every object number."""
    objects = {}

    def ref(offset):
        return f"{first + offset} 0 R"

    kids = []
    for index, page in enumerate(pages):
        page_ref, body = ref(10 + index * 3), ref(11 + index * 3)
        kids.append(page_ref)
        data = f"BT /F1 24 Tf 72 700 Td ({page['text']}) Tj ET".encode()
        info_dict = {"/Filter": "/FlateDecode"} if flate else {}
        objects[body] = (info_dict, zlib.compress(data) if flate else data)
        entry = {
            "/Type": "/Page",
            "/Parent": ref(1),
            "/Contents": body,
            "/Resources": {"/Font": {"/F1": ref(2)}},
        }
        if note := page.get("note"):
            note_ref = ref(12 + index * 3)
            objects[note_ref] = {
                "/Type": "/Annot",
                "/Subtype": "/Text",
                "/Rect": [0, 0, 0, 0],
                "/Contents": f"u:{note}",
                "/P": page_ref,
            }
            entry["/Annots"] = [note_ref]
        objects[page_ref] = entry
    objects[ref(0)] = {"/Type": "/Catalog", "/Pages": ref(1), **(catalog or {})}
    objects[ref(1)] = {
        "/Type": "/Pages",
        "/Kids": kids,
        "/Count": len(kids),
        "/MediaBox": [0, 0, 612, 792],
    }
    objects[ref(2)] = {
        "/Type": "/Font",
        "/Subtype": "/Type1",
        "/BaseFont": "/Helvetica",
    }
    trailer = {"/Root": ref(0)}
    if info:
        objects[ref(3)] = {key: f"u:{value}" for key, value in info.items()}
        trailer["/Info"] = ref(3)
    objects.update(extra or {})
    trailer["/Size"] = 1 + max(int(key.split()[0]) for key in objects)
    return {"objects": objects, "trailer": trailer}


def _spell(value) -> bytes:
    if isinstance(value, dict):
        inner = b" ".join(k.encode() + b" " + _spell(v) for k, v in value.items())
        return b"<< " + inner + b" >>"
    if isinstance(value, list):
        return b"[" + b" ".join(map(_spell, value)) + b"]"
    if isinstance(value, str) and value.startswith("u:"):
        return b"(" + value[2:].encode() + b")"
    return str(value).encode()


def write_pdf(path: Path, doc) -> Path:
    out = bytearray(b"%PDF-1.4\n")
    offsets = {}
    for ref, value in doc["objects"].items():
        number = int(ref.split()[0])
        offsets[number] = len(out)
        out += b"%d 0 obj\n" % number
        if isinstance(value, tuple):
            info, data = value
            out += _spell({**info, "/Length": len(data)})
            out += b"\nstream\n" + data + b"\nendstream"
        else:
            out += _spell(value)
        out += b"\nendobj\n"
    start = len(out)
    out += b"xref\n0 1\n0000000000 65535 f \n"
    for number, offset in sorted(offsets.items()):
        out += b"%d 1\n%010d 00000 n \n" % (number, offset)
    out += b"trailer\n" + _spell(doc["trailer"])
    out += b"\nstartxref\n%d\n%%%%EOF\n" % start
    path.write_bytes(out)
    return path


class FakeTools:
    """Answers for qpdf, pdftotext and pdftoppm, from the same documents."""

    def __init__(self):
        self.documents = {}
        self.broken = {}

    def __call__(self, command, timeout, ok=(0,)):
        tool, path = command[0], command[-1] if command[-1] != "-" else command[-2]
        if tool in self.broken:
            raise compare_pdf.Unavailable(self.broken[tool])
        doc = self.documents[path]
        if tool == "pdftotext":
            return b"".join(text + b"\n\f" for text in self._texts(doc))
        if tool == "pdftoppm":
            page = int(command[command.index("-f") + 1])
            return b"P6 1 1 255\n" + self._texts(doc)[page - 1]
        prefix = next(a for a in command if a.startswith("--json-stream-prefix="))
        prefix = prefix.partition("=")[2]
        objects = {}
        for ref, value in doc["objects"].items():
            if isinstance(value, tuple):
                name = f"{prefix}-{ref.split()[0]}"
                Path(name).write_bytes(value[1])
                value = {"stream": {"dict": value[0], "datafile": name}}
            else:
                value = {"value": value}
            objects[f"obj:{ref}"] = value
        objects["trailer"] = {"value": doc["trailer"]}
        return json.dumps({"qpdf": [{"jsonversion": 2}, objects]}).encode()

    @staticmethod
    def _texts(doc):
        root = doc["objects"][doc["trailer"]["/Root"]]
        out = []
        for kid in doc["objects"][root["/Pages"]]["/Kids"]:
            info, data = doc["objects"][doc["objects"][kid]["/Contents"]]
            data = zlib.decompress(data) if info else data
            out.append(re.search(rb"\((.*?)\)", data)[1])
        return out


class _Cases:
    """The comparison contract; the subclasses supply the tools."""

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def add(self, name, doc) -> Path:
        return write_pdf(self.root / name, doc)

    def compare(self, before, after, **options):
        source, candidate = self.add("source.pdf", before), self.add("new.pdf", after)
        digests = [acquisition.content(p) for p in (source, candidate)]
        report = compare_pdf.compare(str(source), str(candidate), **options)
        self.assertEqual([acquisition.content(p) for p in (source, candidate)], digests)
        self.assertEqual(
            [report["source"]["sha256"], report["candidate"]["sha256"]],
            [d["sha256"] for d in digests],
        )
        return report

    PAGES = [{"text": "One"}, {"text": "Two"}, {"text": "Three"}]

    def test_a_metadata_rewrite_is_preserved_and_named(self):
        report = self.compare(
            document(self.PAGES, info={"/Title": "Old"}),
            document(self.PAGES, info={"/Title": "New"}),
        )
        self.assertEqual(report["result"], "preserved")
        self.assertEqual(report["metadata_changed"], ["info"])
        self.assertEqual(report["raster"]["compared"], [1, 2, 3])

    def test_renumbered_and_recompressed_objects_are_preserved(self):
        report = self.compare(
            document(self.PAGES), document(self.PAGES, first=40, flate=True)
        )
        self.assertEqual(report["result"], "preserved", report)

    def test_rewritten_numbers_and_form_dates_are_preserved(self):
        """Calibre's PDF writer respells 1 as 1.0 and restamps drawn forms."""

        def with_form(matrix, stamp, body=b"q Q"):
            form = {"/Type": "/XObject", "/Subtype": "/Form", "/BBox": [0, 0, 9, 9]}
            form |= {"/Matrix": matrix, "/LastModified": f"u:{stamp}"}
            doc = document(self.PAGES, extra={"90 0 R": (form, body)})
            for value in doc["objects"].values():
                if isinstance(value, dict) and value.get("/Type") == "/Page":
                    value["/Resources"]["/XObject"] = {"/Fm0": "90 0 R"}
            return doc

        old = with_form([1, 0, 0, 1, 0, 0], "D:2001")
        new = with_form([1.0, 0.0, 0.0, 1.0, 0.0, 0.0], "D:2026")
        report = self.compare(old, new)
        self.assertEqual(report["result"], "preserved", report)
        self.assertIn("/LastModified", json.dumps(report["limits"]))
        for changed in (
            with_form([1.5, 0, 0, 1, 0, 0], "D:2001"),
            with_form([1, 0, 0, 1, 0, 0], "D:2001", b"q  Q"),
        ):
            self.assertEqual(self.compare(old, changed)["result"], "changed")

    def test_a_changed_page_is_named(self):
        pages = [self.PAGES[0], {"text": "Twice"}, self.PAGES[2]]
        report = self.compare(document(self.PAGES), document(pages))
        self.assertEqual(report["result"], "changed")
        [row] = report["pages"]["changed"]
        self.assertEqual((row["page"], row["parts"]), (2, ["/Contents"]))
        self.assertEqual(report["text"]["changed"], [2])
        self.assertEqual(report["raster"]["changed"], [2])

    def test_an_invisible_annotation_change_is_not_missed(self):
        before = [{"text": "One", "note": "keep"}, {"text": "Two"}]
        after = [{"text": "One", "note": "lost"}, {"text": "Two"}]
        report = self.compare(document(before), document(after))
        self.assertEqual(report["result"], "changed")
        self.assertEqual(report["pages"]["changed"][0]["parts"], ["/Annots"])
        self.assertEqual(report["text"]["changed"], [])
        self.assertEqual(report["raster"]["changed"], [])

    def test_reordered_repeated_and_missing_pages(self):
        one, two, three = self.PAGES
        swapped = self.compare(document(self.PAGES), document([two, one, three]))
        self.assertEqual(swapped["result"], "changed")
        self.assertEqual(len(swapped["pages"]["moved"]), 1)
        self.assertEqual(swapped["pages"]["changed"], [])
        repeated = self.compare(document(self.PAGES), document([one, one, two, three]))
        self.assertEqual(len(repeated["pages"]["repeated"]), 1)
        self.assertEqual(repeated["pages"]["repeated"][0]["of"], 1)
        missing = self.compare(document(self.PAGES), document([one, three]))
        self.assertEqual(missing["pages"]["removed"], [2])
        added = self.compare(document([one, three]), document(self.PAGES))
        self.assertEqual(added["pages"]["added"], [2])
        for report in (repeated, missing, added):
            self.assertEqual(report["result"], "changed")

    def test_an_expected_page_does_not_fail_but_others_do(self):
        cover = [{"text": "Cover"}, *self.PAGES[1:]]
        options = {"expected_pages": frozenset({1})}
        report = self.compare(document(self.PAGES), document(cover), **options)
        self.assertEqual(report["result"], "preserved")
        self.assertTrue(report["pages"]["changed"][0]["expected"])
        both = [{"text": "Cover"}, {"text": "Oops"}, self.PAGES[2]]
        report = self.compare(document(self.PAGES), document(both), **options)
        self.assertEqual(report["result"], "changed")

    def test_document_entries_are_compared(self):
        links = {"/Lang": "u:en"}
        report = self.compare(document(self.PAGES, catalog=links), document(self.PAGES))
        self.assertEqual(report["result"], "changed")
        self.assertEqual(report["document_changed"], ["/Lang"])

    def test_a_cycle_of_bookmarks_ends(self):
        def outlined(first, title):
            root, item = f"{first + 100} 0 R", f"{first + 101} 0 R"
            return document(
                self.PAGES,
                first=first,
                catalog={"/Outlines": root},
                extra={
                    root: {"/First": item, "/Last": item},
                    item: {
                        "/Title": f"u:{title}",
                        "/Parent": root,
                        "/Dest": [f"{first + 13} 0 R", "/Fit"],
                    },
                },
            )

        same = self.compare(outlined(1, "Two"), outlined(7, "Two"))
        self.assertEqual(same["result"], "preserved")
        renamed = self.compare(outlined(1, "Two"), outlined(1, "2"))
        self.assertEqual(renamed["document_changed"], ["/Outlines"])

    def test_raster_modes(self):
        pages = [{"text": f"Page {n}"} for n in range(30)]
        after = document(pages, info={"/Title": "New"})
        report = self.compare(document(pages), after)
        self.assertEqual(len(report["raster"]["compared"]), compare_pdf.RASTER_SAMPLE)
        self.assertEqual(report["raster"]["compared"][0], 1)
        self.assertEqual(report["raster"]["compared"][-1], 30)
        report = self.compare(document(pages), after, raster="none")
        self.assertIsNone(report["raster"])
        # A changed page outside the sample is rendered as well.
        pages = [*pages[:3], {"text": "Changed"}, *pages[4:]]
        report = self.compare(after, document(pages))
        self.assertEqual(report["raster"]["changed"], [4])


class TestWithStandInTools(_Cases, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.tools = FakeTools()
        self.enterContext(mock.patch.object(compare_pdf, "_capture", self.tools))
        self.enterContext(
            mock.patch.object(compare_pdf, "_tool_version", return_value="stand-in")
        )

    def add(self, name, doc):
        path = super().add(name, doc)
        self.tools.documents[str(path)] = doc
        return path

    def test_missing_structure_is_unproven_not_clean(self):
        self.tools.broken["qpdf"] = "qpdf is not installed"
        report = self.compare(
            document(self.PAGES), document(self.PAGES, info={"/Title": "New"})
        )
        self.assertEqual(report["result"], "unproven")
        self.assertIsNone(report["pages"])
        self.assertIn(
            "structure of the source: qpdf is not installed", report["limits"]
        )
        self.assertEqual(report["raster"]["compared"], [1, 2, 3])

    def test_other_methods_still_find_changes_without_qpdf(self):
        self.tools.broken["qpdf"] = "qpdf timed out after 1 s"
        report = self.compare(
            document(self.PAGES), document([*self.PAGES[:2], {"text": "Four"}])
        )
        self.assertEqual(report["result"], "changed")

    def test_missing_text_and_raster_tools_are_reported(self):
        self.tools.broken |= {"pdftotext": "gone", "pdftoppm": "gone"}
        report = self.compare(
            document(self.PAGES), document(self.PAGES, info={"/Title": "New"})
        )
        self.assertEqual(report["result"], "preserved")
        self.assertIsNone(report["text"])
        self.assertEqual(report["raster"]["compared"], [])
        self.assertTrue(any("raster of the source" in x for x in report["limits"]))

    def test_unreadable_reports_and_damaged_page_trees_are_unproven(self):
        loop = document(self.PAGES)
        loop["objects"]["2 0 R"]["/Kids"] = ["2 0 R"]
        source = self.add("source.pdf", document(self.PAGES))
        for payload in (b"not json", b"{}", b'{"qpdf": [{}, {"trailer": {}}]}'):
            with (
                self.subTest(payload=payload),
                mock.patch.object(compare_pdf, "_capture", return_value=payload),
                self.assertRaises(compare_pdf.Unavailable),
            ):
                compare_pdf.read_structure(str(source), 5)
        looped = self.add("loop.pdf", loop)
        with self.assertRaisesRegex(compare_pdf.Unavailable, "page tree"):
            compare_pdf.read_structure(str(looped), 5)

    def test_a_file_changed_during_the_comparison_is_refused(self):
        source = self.add("source.pdf", document(self.PAGES))
        candidate = self.add("new.pdf", document(self.PAGES, first=9))
        real = compare_pdf._compare_text

        def replace(*args):
            candidate.write_bytes(candidate.read_bytes() + b"%late\n")
            return real(*args)

        with (
            mock.patch.object(compare_pdf, "_compare_text", side_effect=replace),
            self.assertRaisesRegex(ValueError, "changed while"),
        ):
            compare_pdf.compare(str(source), str(candidate))


@unittest.skipUnless(all(map(shutil.which, _TOOLS)), "needs qpdf and poppler")
class TestWithRealTools(_Cases, unittest.TestCase):
    def test_a_qpdf_rebuild_and_an_owner_password(self):
        source = self.add("source.pdf", document(self.PAGES))
        rebuilt, locked = self.root / "rebuilt.pdf", self.root / "locked.pdf"
        run = {"check": True, "timeout": 30}
        subprocess.run(["qpdf", "--object-streams=generate", source, rebuilt], **run)
        report = compare_pdf.compare(str(source), str(rebuilt))
        self.assertEqual(report["result"], "preserved", report)
        subprocess.run(
            ["qpdf", "--encrypt", "", "owner", "256", "--", source, locked], **run
        )
        report = compare_pdf.compare(str(source), str(locked))
        self.assertEqual(report["result"], "changed")
        self.assertEqual(report["document_changed"], ["encryption"])
        self.assertEqual(report["pages"]["changed"], [])

    def test_a_password_protected_file_is_unproven(self):
        source = self.add("source.pdf", document(self.PAGES))
        locked = self.root / "locked.pdf"
        subprocess.run(
            ["qpdf", "--encrypt", "user", "owner", "256", "--", source, locked],
            check=True,
            timeout=30,
        )
        report = compare_pdf.compare(str(source), str(locked))
        self.assertEqual(report["result"], "unproven")
        self.assertTrue(report["limits"])


class TestCommand(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.tools = FakeTools()
        self.enterContext(mock.patch.object(compare_pdf, "_capture", self.tools))
        pages = [{"text": "One"}, {"text": "Two"}]
        self.source = self.add("source.pdf", document(pages))
        self.same = self.add("same.pdf", document(pages, info={"/Title": "New"}))
        self.other = self.add("other.pdf", document([pages[0], {"text": "2"}]))

    def add(self, name, doc):
        path = write_pdf(self.root / name, doc)
        self.tools.documents[str(path)] = doc
        return path

    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(["check", "pdf-pair", *map(str, argv)])
        return code, out.getvalue(), err.getvalue()

    def test_exit_codes_and_receipt(self):
        receipt = self.root / "receipt.json"
        code, out, _ = self.run_cli(self.source, self.same, "--json", receipt)
        self.assertEqual(code, 0)
        self.assertIn("preserved: every page matches.", out)
        data = json.loads(receipt.read_text())
        self.assertEqual(data["schema"], "pdf-comparison/1")
        digest = data.pop("receipt_sha256")
        self.assertEqual(digest, acquisition.json_digest(data))
        code, out, _ = self.run_cli(self.source, self.other)
        self.assertEqual(code, 1)
        self.assertIn("page 2 changed: /Contents", out)
        code, out, _ = self.run_cli(self.source, self.other, "--expect-changed", "2")
        self.assertEqual(code, 0)
        self.assertIn("except the ones you expected", out)
        code, out, _ = self.run_cli(self.source, self.source, "--quiet")
        self.assertEqual((code, out.count("\n")), (0, 1))

    def test_unusable_inputs_exit_2(self):
        book = self.root / "book.epub"
        book.write_bytes(b"PK")
        for argv in (
            (self.source, self.root / "missing.pdf"),
            (self.source, book),
            (self.source, self.root),
            (self.source, self.same, "--json", self.source),
            (self.source, self.same, "--expect-changed", "0"),
            (self.source, self.same, "--dpi", "0"),
        ):
            with self.subTest(argv=argv):
                before = self.source.read_bytes()
                try:
                    code, _, err = self.run_cli(*argv)
                except SystemExit as exc:
                    code, err = exc.code, "usage"
                self.assertEqual(code, 2, err)
                self.assertEqual(self.source.read_bytes(), before)

    def test_a_blank_receipt_path_is_refused(self):
        # 5.13.2 (#441): "" used to skip the receipt and exit 0.
        with contextlib.chdir(self.root):
            before = set(self.root.iterdir())
            for blank in ("", "   "):
                code, out, err = self.run_cli(self.source, self.same, "--json", blank)
                self.assertEqual((code, out), (2, ""))
                self.assertIn("--json is blank", err)
            self.assertEqual(set(self.root.iterdir()), before)

    def test_a_refused_run_creates_no_folder(self):
        new = self.root / "new" / "deeper"
        for argv in (
            (self.root / "missing.pdf", self.same),
            (self.source, self.root),
        ):
            code, _, _ = self.run_cli(*argv, "--json", new / "out.json")
            self.assertEqual(code, 2)
            self.assertFalse(new.parent.exists())
        blocked = self.source / "out.json"
        code, _, err = self.run_cli(self.source, self.same, "--json", blocked)
        self.assertEqual(code, 2)
        self.assertIn("not a directory", err)
        code, _, err = self.run_cli(self.source, self.same, "--json", new / "out.json")
        self.assertEqual(code, 0, err)
        self.assertTrue((new / "out.json").is_file())

    def test_links_are_followed(self):
        link = self.root / "link.pdf"
        link.symlink_to(self.same)
        receipt = self.root / "receipt.json"
        code, out, err = self.run_cli(self.source, link, "--json", receipt)
        self.assertEqual(code, 0, err)
        self.assertIn("preserved", out)
        data = json.loads(receipt.read_text())["candidate"]
        self.assertEqual(data["path"], str(link))
        self.assertEqual(data["sha256"], acquisition.content(self.same)["sha256"])
        (self.root / "loop.pdf").symlink_to(self.root / "loop.pdf")
        (self.root / "gone.pdf").symlink_to(self.root / "nowhere.pdf")
        for name in ("loop.pdf", "gone.pdf"):
            self.assertEqual(self.run_cli(self.source, self.root / name)[0], 2)
        code, _, err = self.run_cli(self.source, link, "--json", link)
        self.assertEqual(code, 2)
        self.assertIn("would replace", err)

    def test_names_that_start_with_a_hyphen(self):
        for name, path in (("-a.pdf", self.source), ("-b.pdf", self.same)):
            shutil.copy2(path, self.root / name)
            doc = self.tools.documents[str(path)]
            self.tools.documents[str(self.root / name)] = doc
        with contextlib.chdir(self.root):
            code, out, err = self.run_cli("--", "-a.pdf", "-b.pdf")
        self.assertEqual(code, 0, err)
        self.assertIn("preserved", out)

    def test_a_damaged_pdf_is_unproven(self):
        for name in ("a", "b"):
            (self.root / f"{name}.pdf").write_bytes(b"%PDF-1.7\n" + name.encode())
        with mock.patch.object(
            compare_pdf,
            "_capture",
            side_effect=compare_pdf.Unavailable("damaged"),
        ):
            code, out, _ = self.run_cli(self.root / "a.pdf", self.root / "b.pdf")
        self.assertEqual(code, 1)
        self.assertIn("unproven", out)


if __name__ == "__main__":
    unittest.main()
