from __future__ import annotations

import unittest
from pathlib import Path
import shutil
import uuid

from user_library import UserLibraryStore
from local_knowledge import get_local_knowledge_base
from search import SearchClientWrapper


class _UploadStub:
    def __init__(self, name: str, data: bytes):
        """Initialize the object state used by this component."""
        # COMMENTO: Inizializza l'istanza.
        self.name = name
        self._data = data

    def getbuffer(self):
        """Return the in-memory payload buffer."""
        # COMMENTO: Restituisce il buffer associato.
        return self._data


class BackendSmokeTests(unittest.TestCase):
    def test_user_library_upload_filter_and_search(self):
        """Handle the test user library upload filter and search logic for this module."""
        # COMMENTO: Gestisce test user library upload filter and search.
        tmp_root = Path(".tmp_test_workspace") / f"run_{uuid.uuid4().hex}"
        root = tmp_root / "user_library"
        cache = tmp_root / ".cache"
        try:
            store = UserLibraryStore(root_dir=str(root), cache_dir=str(cache))

            self.assertTrue(store.create_folder("team/docs"))

            uploads = [
                _UploadStub("a.txt", b"Alpha beta gamma. Documento di test."),
                _UploadStub("b.txt", b"Delta epsilon zeta. Altro documento."),
            ]
            saved = store.save_uploads(uploads, folder="team/docs")
            self.assertEqual(2, len(saved))

            rows = store.list_files()
            self.assertEqual(2, len(rows))
            self.assertTrue(all("relative_path" in row for row in rows))

            first = rows[0]["relative_path"]
            store.set_doc_enabled(first, True)
            self.assertIn(first, store.get_enabled_docs())

            store.set_doc_in_gallery(first, True)
            self.assertIn(first, store.get_gallery_docs())

            out = store.semantic_search("alpha gamma", top_k=2)
            self.assertIsInstance(out, list)
            self.assertGreaterEqual(len(out), 1)
            self.assertIn("content", out[0])
        finally:
            if tmp_root.exists():
                shutil.rmtree(tmp_root, ignore_errors=True)

    def test_local_knowledge_sql_and_semantic_search(self):
        """Handle the test local knowledge sql and semantic search logic for this module."""
        # COMMENTO: Gestisce test local knowledge sql and semantic search.
        kb = get_local_knowledge_base("docs", "docs/FRT_raccoltaDati.xlsx", ".cache")
        self.assertTrue(kb.is_available())

        sql_out = kb.read_sql_data(query="SELECT * FROM technology_landscape LIMIT 1")
        self.assertIsInstance(sql_out, str)
        self.assertNotIn("Local SQL error", sql_out)

        sem_out = kb.semantic_search("rome technopole", top_k=2)
        self.assertIsInstance(sem_out, list)
        self.assertGreaterEqual(len(sem_out), 1)
        self.assertIn("document_name", sem_out[0])

    def test_search_wrapper_uses_local_backend_when_available(self):
        """Handle the test search wrapper uses local backend when available logic for this module."""
        # COMMENTO: Gestisce test search wrapper uses local backend when available.
        wrapper = SearchClientWrapper(use_langchain=True)
        self.assertIsNotNone(wrapper.local_kb)
        self.assertTrue(wrapper.local_kb.is_available())
        self.assertFalse(wrapper.use_langchain)

        out = wrapper.semantic_search("step lazio", top_k=2)
        self.assertIsInstance(out, list)
        self.assertGreaterEqual(len(out), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
