"""The --relations read mode (#388 consumer): the sidecar projection,
per-book dossiers, and the absent-sidecar answer. The catalogue's
writers are cquarry's own verbs; this mode only reads."""

import json
import tempfile
import unittest
from pathlib import Path

from cquarry.write import create_library


class _FakeConn:
    """Answers the one uuid query the mode makes; unknown ids are None."""

    @staticmethod
    def execute(sql, params=()):
        wanted = params[0] if params else None

        class _R:
            def fetchone(self_inner):
                if wanted == 999:
                    return None
                return {"uuid": "test-uuid-0001"}

        return _R()


class _FakeDB:
    def __init__(self, db_path: str):
        self.db_path = db_path
        self.conn = _FakeConn()


class TestRelationsMode(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db_path = create_library(self.tmp.name + "/lib")

    def _run(self, book_id=None):
        from cquarry_cli.modes.relations import show_relations

        out = Path(self.tmp.name) / "out.json"
        code = show_relations(
            _FakeDB(self.db_path),
            fmt="json",
            output=str(out),
            book_id=book_id,
        )
        payload = None
        if out.is_file():
            payload = json.loads(out.read_text(encoding="utf-8"))
        return code, payload

    def test_absent_sidecar_is_an_explicit_empty_answer(self):
        code, payload = self._run()
        self.assertEqual(code, 0)
        self.assertFalse(payload["sidecar"]["present"])
        self.assertIsNone(payload["graph"])
        self.assertIsNone(payload["identity"])

    def test_present_sidecar_projects_identity_and_graph(self):
        # Seed a minimal catalogue through the engine's own writer.
        from cquarry.writerelations import WritableRelationStore

        store = WritableRelationStore(Path(self.db_path).parent)
        store.initialize()
        code, payload = self._run()
        self.assertEqual(code, 0)
        self.assertTrue(payload["sidecar"]["present"])
        self.assertIsNotNone(payload["identity"])
        self.assertIsNotNone(payload["graph"])
        self.assertEqual(payload["graph"]["counts"]["entities"], 0)

    def test_dossier_mode_answers_per_book(self):
        from cquarry.writerelations import WritableRelationStore

        store = WritableRelationStore(Path(self.db_path).parent)
        store.initialize()
        code, payload = self._run(book_id=1)
        self.assertEqual(code, 0)
        self.assertEqual(payload["book_uuid"], "test-uuid-0001")
        self.assertIsNotNone(payload["dossier"])
        self.assertEqual(payload["dossier"]["coverage"]["entities_bound"], 0)

    def test_dossier_unknown_book_id_refuses(self):
        code, _payload = self._run(book_id=999)
        self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main()
