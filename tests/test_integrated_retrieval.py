from __future__ import annotations

import unittest
from unittest.mock import patch

import integrated_retrieval


class _LocalKbStub:
    def is_available(self) -> bool:
        # COMMENTO: Verifica se available.
        return True

    def semantic_search(self, question: str, top_k: int = 8) -> list[dict]:
        # COMMENTO: Esegue una ricerca semantica su search.
        return [
            {
                "document_name": "Filiere Strategiche - Lazio Smart - Verso la nuova Strategia di Specializzazione Intelligente del Lazio.pdf",
                "content": "Contenuto corpus locale QA-FRT",
                "relevance_score": 99.0,
            }
        ]


class _UserLibraryStoreStub:
    def semantic_search(
        self,
        query_text: str,
        top_k: int = 8,
        analysis_mode: str = "hybrid",
        relative_path: str | None = None,
    ) -> list[dict]:
        # COMMENTO: Esegue una ricerca semantica su search.
        selected = relative_path or "Hub Intermediate Report 31 October 2024.pdf"
        return [
            {
                "document_name": "Hub Intermediate Report 31 October 2024.pdf",
                "content": "Descrizione del progresso delle attivita del documento selezionato",
                "relative_path": selected,
                "relevance_score": 10.0,
            }
        ]


class IntegratedRetrievalTests(unittest.TestCase):
    def setUp(self) -> None:
        # COMMENTO: Gestisce setUp.
        integrated_retrieval.get_local_kb.cache_clear()
        integrated_retrieval.get_user_library_store.cache_clear()

    def tearDown(self) -> None:
        # COMMENTO: Gestisce tearDown.
        integrated_retrieval.get_local_kb.cache_clear()
        integrated_retrieval.get_user_library_store.cache_clear()

    def test_selected_library_document_excludes_local_qa_corpus(self):
        # COMMENTO: Gestisce test selected library document excludes local qa corpus.
        with patch.object(integrated_retrieval, "get_local_kb", return_value=_LocalKbStub()), patch.object(
            integrated_retrieval, "get_user_library_store", return_value=_UserLibraryStoreStub()
        ):
            results = integrated_retrieval.search_integrated_context(
                question="sintesi del progresso delle attivita",
                query_mode="textual",
                relative_path="Hub Intermediate Report 31 October 2024.pdf",
                include_local_docs=True,
                include_user_library=True,
            )

        self.assertEqual(1, len(results))
        self.assertEqual("user_library", results[0]["source_group"])
        self.assertEqual("Hub Intermediate Report 31 October 2024.pdf", results[0]["document_name"])

    def test_without_selected_library_document_integrated_search_keeps_both_sources(self):
        # COMMENTO: Gestisce test without selected library document integrated search keeps both sources.
        with patch.object(integrated_retrieval, "get_local_kb", return_value=_LocalKbStub()), patch.object(
            integrated_retrieval, "get_user_library_store", return_value=_UserLibraryStoreStub()
        ):
            results = integrated_retrieval.search_integrated_context(
                question="sintesi del progresso delle attivita",
                query_mode="textual",
                relative_path=None,
                include_local_docs=True,
                include_user_library=True,
            )

        source_groups = {item["source_group"] for item in results}
        self.assertIn("qa_local_docs", source_groups)
        self.assertIn("user_library", source_groups)


if __name__ == "__main__":
    unittest.main(verbosity=2)
