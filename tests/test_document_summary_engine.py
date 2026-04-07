from __future__ import annotations

import unittest

from document_summary_engine import infer_question_profile, rank_chunks_by_intent


class DocumentSummaryEngineTests(unittest.TestCase):
    def test_progress_question_prefers_progress_chunks(self):
        # COMMENTO: Gestisce test progress question prefers progress chunks.
        profile = infer_question_profile(
            "Dammi una sintesi del documento concentrandoti sullo stato di avanzamento delle attivita",
            "textual",
        )
        self.assertEqual("progress_status", profile.primary_intent)

        chunks = [
            {
                "document_name": "doc.pdf",
                "content": "Executive summary generale del progetto con descrizione ad alto livello.",
                "relevance_score": 1.2,
                "content_kind": "text",
            },
            {
                "document_name": "doc.pdf",
                "content": "Current status: key milestones completed, ongoing activities, delays and next steps.",
                "relevance_score": 1.0,
                "content_kind": "text",
            },
        ]
        ranked = rank_chunks_by_intent(
            "stato di avanzamento delle attivita",
            chunks,
            profile,
            top_primary=1,
            top_secondary=1,
        )
        self.assertIn("Current status", ranked["primary"][0]["content"])

    def test_economic_question_prefers_budget_chunk(self):
        # COMMENTO: Gestisce test economic question prefers budget chunk.
        profile = infer_question_profile(
            "Qual e il quadro economico del documento con budget e spese principali?",
            "hybrid",
        )
        self.assertEqual("economic_numerical", profile.primary_intent)

        chunks = [
            {
                "document_name": "doc.pdf",
                "content": "Governance structure and staffing overview.",
                "relevance_score": 1.1,
                "content_kind": "text",
            },
            {
                "document_name": "doc.pdf",
                "content": "Financial table: budget allocation EUR 12.5M, expenses EUR 4.2M, remaining funding EUR 8.3M.",
                "relevance_score": 1.0,
                "content_kind": "numeric",
            },
        ]
        ranked = rank_chunks_by_intent(
            "budget e spese principali",
            chunks,
            profile,
            top_primary=1,
            top_secondary=1,
        )
        self.assertIn("Financial table", ranked["primary"][0]["content"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
