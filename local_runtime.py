from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Dict, Optional

from catalog import DocumentCatalog
from config import LOCAL_CACHE_DIR, LOCAL_DOCS_DIR, LOCAL_EXCEL_PATH
from document_summary_engine import answer_document_question
from doc_functions import DocFunctions
from integrated_retrieval import build_integrated_context, search_integrated_context
from llm import LLMClient, SystemMessageT as SystemMessage, UserMessageT as UserMessage
from local_knowledge import get_local_knowledge_base
from portal_store import PortalStore
from questionnaire_store import QuestionnaireStore
from semantic_layer import SemanticLayerStore
from search import SearchClientWrapper
from user_library import UserLibraryStore
from utils_debug import log_timing, now_ms


def _extract_sql(text: str) -> str:
    """Handle the extract sql logic for this module."""
    # COMMENTO: Estrae sql.
    if not text:
        return ""
    match = re.search(r"```sql\s*(.*?)```", text, flags=re.IGNORECASE | re.DOTALL)
    if match:
        return match.group(1).strip()
    return text.strip()


def _clip(text: str, limit: int = 12000) -> str:
    """Clip the text to the configured maximum length.value."""
    # COMMENTO: Riduce.
    text = text or ""
    return text if len(text) <= limit else text[:limit] + "\n...[truncated]"


def _split_pipe_values(value: Any, limit: int = 5) -> list[str]:
    """Normalize pipe-separated values into a deduplicated short list."""
    raw = str(value or "")
    items: list[str] = []
    for part in raw.split("|"):
        cleaned = str(part).strip()
        if cleaned and cleaned not in items:
            items.append(cleaned)
        if len(items) >= limit:
            break
    return items


def _compact_action_samples(value: Any, limit: int = 3) -> list[str]:
    """Extract a few compact human-readable collaboration action snippets."""
    text = str(value or "").replace("\r", "\n")
    raw_parts = re.split(r"\n{2,}|\n• |\n- |\n\d+\.\d+ |\n", text)
    samples: list[str] = []
    for part in raw_parts:
        cleaned = " ".join(str(part).split()).strip(" -\t")
        if not cleaned or len(cleaned) < 18:
            continue
        if cleaned not in samples:
            samples.append(cleaned[:220])
        if len(samples) >= limit:
            break
    return samples


@dataclass
class SimpleExecutor:
    runtime: "LocalFusionRuntime"

    def invoke(self, payload: Dict[str, Any]) -> Dict[str, str]:
        """Execute the wrapped runtime with the provided payload."""
        # COMMENTO: Gestisce invoke.
        return {
            "output": self.runtime.answer(
                payload.get("input", ""),
                cluster_label=payload.get("cluster"),
                document_scope=payload.get("document_scope", "local_docs"),
            )
        }


class LocalFusionRuntime:
    def __init__(self):
        """Handle the init logic for this module."""
        # COMMENTO: Inizializza l'istanza.
        self.llm_client: Optional[LLMClient] = None
        self.doc_functions: Optional[DocFunctions] = None
        try:
            self.llm_client = LLMClient(temperature=0.0)
            self.doc_functions = DocFunctions(llm=self.llm_client)
        except Exception:
            self.llm_client = None
            self.doc_functions = None
        self.catalog = DocumentCatalog()
        self.search = SearchClientWrapper(use_langchain=False)
        self.local_kb = get_local_knowledge_base(LOCAL_DOCS_DIR, LOCAL_EXCEL_PATH, LOCAL_CACHE_DIR)
        self.semantic_layer_store = SemanticLayerStore(cache_dir=LOCAL_CACHE_DIR)
        self.guided_objectives = {
            "similarity": {
                "title": "Priorita e aree progettuali simili",
                "instruction": "Data la tecnologia o il cluster scelto, individua aree progettuali, priorita convergenti, pattern comuni e differenze rilevanti tra i soggetti coinvolti.",
            },
            "collaboration": {
                "title": "Collaborazioni con FRT",
                "instruction": "Data la tecnologia o il cluster scelto, individua potenziali collaborazioni con l'ecosistema FRT e Rome Technopole incrociando questionari e documenti strategici.",
            },
            "competences": {
                "title": "Competenze EU necessarie",
                "instruction": "Data la tecnologia o il cluster scelto, elenca competenze necessarie con riferimento a cataloghi e framework EU e assegna un livello di competenza richiesto da 1 a 5. Non usare il TRL come livello di competenza: il TRL va citato solo come evidenza di contesto o maturita.",
            },
            "competence_table": {
                "title": "Tabella unica competenze",
                "instruction": "Data la tecnologia o il cluster scelto, produci una tabella strutturata soggetto-area-livello-razionale. Il livello deve essere un livello di competenza da 1 a 5. Usa priorita, risultati attesi, collaborazione e segnali progettuali come base; il TRL va riportato solo nel razionale, non come livello.",
            },
            "interest": {
                "title": "Livello di interesse dei soggetti",
                "instruction": "Data la tecnologia o il cluster scelto, stima per ciascun soggetto un indice di interesse o investimento da 1 a 10. Non usare il TRL come punteggio di interesse: il TRL va trattato come segnale di maturita o avanzamento, non come intensita di interesse.",
            },
            "overlap": {
                "title": "Sovrapposizioni e complementarita",
                "instruction": "Data la tecnologia o il cluster scelto, verifica sovrapposizioni tra soggetti, duplicazioni potenziali e complementarita sui TRL e sulle competenze.",
            },
        }

    def _guided_local_report(self, cluster_label: str, objective_key: str, document_scope: str = "local_docs") -> str:
        """Return a deterministic local fallback for one guided objective."""
        # COMMENTO: Restituisce fallback locale deterministico.
        if str(document_scope or "local_docs").strip() != "local_docs":
            return (
                "## Fallback locale\n"
                "Il modello non ha risposto in tempo e per la fonte selezionata non e disponibile un fallback strutturato equivalente. "
                "Riprova oppure usa la fonte locale del questionario."
            )
        if objective_key == "similarity":
            return self.local_kb.generate_similarity_report(cluster_label)
        if objective_key == "collaboration":
            return self.local_kb.generate_collaboration_report(cluster_label)
        if objective_key == "competences":
            return self.local_kb.generate_cluster_competence_report(cluster_label)
        if objective_key == "competence_table":
            return self.local_kb.generate_cluster_competence_table(cluster_label)
        if objective_key == "interest":
            return self.local_kb.generate_investment_interest_report(cluster_label)
        if objective_key == "overlap":
            return self.local_kb.generate_overlap_report(cluster_label)
        return "Nessun fallback locale disponibile per l'obiettivo selezionato."

    def _build_cluster_scope(self, cluster_label: str | None) -> tuple[str, list[str]]:
        """Build a compact textual scope for the selected cluster and its technologies."""
        # COMMENTO: Costruisce cluster scope.
        normalized_cluster = str(cluster_label or "").strip()
        if not normalized_cluster:
            return "", []
        descriptions = self.local_kb.get_cluster_descriptions(normalized_cluster) if self.local_kb.is_available() else []
        technologies = []
        for item in descriptions:
            technology = str(item.get("technology") or "").strip()
            if technology and technology not in technologies:
                technologies.append(technology)
        scope_lines = [f"Cluster selezionato: {normalized_cluster}"]
        if technologies:
            scope_lines.append("Tecnologie associate: " + ", ".join(technologies[:8]))
        return "\n".join(scope_lines), technologies

    def _resolve_competenze_scope(self, document_scope: str) -> tuple[str, list[str], bool, bool, bool, bool]:
        """Resolve one competenze scope into selected paths and source switches."""
        # COMMENTO: Risolve competenze scope.
        raw_scope = str(document_scope or "local_docs").strip()
        normalized_scope = raw_scope.lower()
        if normalized_scope == "local_docs":
            return "local_docs", [], True, False, False, False
        if raw_scope.startswith("doc::"):
            selected_path = raw_scope.split("doc::", 1)[1].strip()
            if selected_path.startswith("portal::"):
                return raw_scope, [selected_path], False, False, True, False
            if selected_path.startswith("questionnaire::"):
                return raw_scope, [selected_path], False, False, False, True
            return raw_scope, [selected_path], False, True, False, False
        return "local_docs", [], True, False, False, False

    def _semantic_layer_note(self, source_key: str) -> str:
        """Serialize one semantic-layer config into a short prompt note."""
        # COMMENTO: Costruisce semantic layer note.
        config = self.semantic_layer_store.get_document_config(source_key)
        if not config or not config.get("configured"):
            return ""
        parts = [
            f"Sorgente configurata: {source_key}",
            f"Tipo sorgente: {config.get('source_kind') or 'document'}",
        ]
        if config.get("primary_topic"):
            parts.append(f"Tema o dominio principale del documento: {config.get('primary_topic')}")
        if config.get("secondary_topics"):
            parts.append("Temi o domini secondari: " + ", ".join(config.get("secondary_topics") or []))
        if config.get("selected_sheet"):
            parts.append(f"Foglio principale: {config.get('selected_sheet')}")
        if config.get("grouping_column"):
            parts.append(f"Colonna raggruppamento principale: {config.get('grouping_column')}")
        if config.get("item_column"):
            parts.append(f"Colonna oggetto o tema: {config.get('item_column')}")
        if config.get("entity_column"):
            parts.append(f"Colonna ente o soggetto: {config.get('entity_column')}")
        if config.get("detail_column"):
            parts.append(f"Colonna dettaglio o testo: {config.get('detail_column')}")
        if config.get("notes"):
            parts.append(f"Note analitiche: {config.get('notes')}")
        return "\n".join(parts)

    def answer(self, question: str, cluster_label: str | None = None, document_scope: str = "local_docs") -> str:
        """Handle the answer logic for this module."""
        # COMMENTO: Fornisce una risposta per.
        total_start = now_ms()
        cluster_scope, technologies = self._build_cluster_scope(cluster_label)
        fast_answer = self._fast_cluster_factual_answer(question, cluster_label, document_scope=document_scope)
        if fast_answer:
            log_timing("competenze.answer.fast_path", total_start, cluster=cluster_label or "", doc_scope=document_scope)
            return fast_answer
        effective_question = question
        if cluster_scope:
            effective_question = f"{cluster_scope}\nDomanda utente: {question}"
        intent = self._classify(effective_question)
        if intent == "docs":
            result = self._run_docs(effective_question, document_scope=document_scope)
            log_timing("competenze.answer.docs_only", total_start, cluster=cluster_label or "", doc_scope=document_scope)
            return result
        if intent == "sql":
            result = self._run_sql(effective_question, cluster_label=cluster_label, technologies=technologies)
            log_timing("competenze.answer.sql_only", total_start, cluster=cluster_label or "", doc_scope=document_scope)
            return result
        docs_result = self._run_docs(effective_question, document_scope=document_scope)
        sql_result = self._run_sql(effective_question, cluster_label=cluster_label, technologies=technologies)
        fused = self._fuse(effective_question, docs_result, sql_result)
        log_timing("competenze.answer.hybrid", total_start, cluster=cluster_label or "", doc_scope=document_scope)
        return fused

    def guided_answer(self, cluster_label: str, objective_key: str, document_scope: str = "local_docs") -> str:
        """Generate the guided answer for the selected analysis objective."""
        # COMMENTO: Gestisce guided answer.
        total_start = now_ms()
        objective = self.guided_objectives.get(objective_key)
        if objective is None:
            return f"Obiettivo guidato non riconosciuto: {objective_key}"
        if objective_key == "interest" and str(document_scope or "local_docs").strip() == "local_docs":
            self.local_kb.refresh_ai_interest_tables(self.llm_client, cluster_label=cluster_label)
        bundle_start = now_ms()
        bundle = self._build_guided_bundle(cluster_label, document_scope=document_scope, objective_key=objective_key)
        log_timing("competenze.guided.bundle", bundle_start, cluster=cluster_label, objective=objective_key)
        if self.llm_client is None:
            return self._guided_fallback(cluster_label, objective, bundle)

        system_prompt = (
            "Sei il motore analitico del progetto QA-FRT. "
            "Lavori in locale ma devi produrre un output coerente con una futura esecuzione in produzione su Azure. "
            "Interpreta dinamicamente i dati, integra dati strutturati e documenti, non inventare valori. "
            "Scrivi come un analista senior: prima una lettura interpretativa vera, poi eventuali evidenze. "
            "Evita risposte meccaniche o troppo schematiche, evita template rigidi se non servono. "
            "Usa italiano professionale, naturale e orientato al significato dei risultati. "
            "Regole di scoring: i livelli di competenza sono sempre su scala 1-5; i livelli di interesse o investimento sono sempre su scala 1-10; il TRL non va mai riusato come punteggio di competenza o interesse, ma solo come evidenza di maturita progettuale."
        )
        user_prompt = (
            f"Cluster selezionato: {cluster_label}\n"
            f"Obiettivo: {objective['title']}\n"
            f"Istruzione analitica: {objective['instruction']}\n\n"
            f"Bundle dati e documenti:\n{bundle}"
        )
        llm_start = now_ms()
        try:
            response = self.llm_client.complete_chat([
                SystemMessage(content=system_prompt),
                UserMessage(content=user_prompt),
            ])
            log_timing("competenze.guided.llm", llm_start, cluster=cluster_label, objective=objective_key)
            log_timing("competenze.guided.total", total_start, cluster=cluster_label, objective=objective_key)
            return response.choices[0].message.content
        except Exception as exc:
            log_timing("competenze.guided.llm_timeout", llm_start, cluster=cluster_label, objective=objective_key)
            fallback = self._guided_local_report(cluster_label, objective_key, document_scope=document_scope)
            return (
                f"{fallback}\n\n"
                "_Nota: il modello remoto non ha risposto in tempo; e stato restituito il fallback locale basato sui dati strutturati disponibili._"
            )

    def _compact_table_records(self, title: str, query: str, max_rows: int = 8) -> str:
        """Serialize SQL rows in a compact JSON block suitable for prompt context."""
        records = self.local_kb.read_sql_records(query=query, max_rows=max_rows)
        if not records:
            return f"## {title}\nNessun record disponibile."
        return f"## {title}\n{json.dumps(records, ensure_ascii=False)}"

    def _fast_cluster_factual_answer(
        self,
        question: str,
        cluster_label: str | None,
        document_scope: str = "local_docs",
    ) -> str | None:
        """Answer the most common cluster-scoped factual questions without extra LLM calls."""
        if str(document_scope or "local_docs").strip() != "local_docs":
            return None
        safe_cluster = str(cluster_label or "").replace("'", "''").strip()
        if not safe_cluster:
            return None

        q = question.lower()
        asks_interest = any(token in q for token in ["interesse", "interessati", "interest", "piu interess"])
        asks_collaboration = any(token in q for token in ["collabor", "partnership", "cooperaz"])
        if not (asks_interest or asks_collaboration):
            return None

        interest_rows = self.local_kb.read_sql_records(
            query=(
                f"SELECT ente, interest_score, interest_level, max_trl "
                f"FROM subject_cluster_interest "
                f"WHERE cluster_label = '{safe_cluster}' "
                f"ORDER BY interest_score DESC, ente ASC LIMIT 8"
            ),
            max_rows=8,
        )
        profile_rows = self.local_kb.read_sql_records(
            query=(
                f"SELECT ente, collaboration_areas, collaboration_actions, collaboration_count, priority_topics, expected_results "
                f"FROM cluster_subject_profiles "
                f"WHERE cluster_label = '{safe_cluster}' "
                f"ORDER BY collaboration_count DESC, priority_count DESC, expected_result_count DESC, ente ASC LIMIT 8"
            ),
            max_rows=8,
        )
        if not interest_rows and not profile_rows:
            return None

        lines: list[str] = []
        if asks_interest and interest_rows:
            top_subjects = []
            for row in interest_rows[:3]:
                subject = str(row.get("ente") or "Soggetto")
                score = str(row.get("interest_score") or "").strip()
                level = str(row.get("interest_level") or "").strip()
                trl = str(row.get("max_trl") or "").strip()
                detail = f"{subject} ({score}/10"
                if level:
                    detail += f", {level.lower()}"
                if trl:
                    detail += f", TRL max {trl}"
                detail += ")"
                top_subjects.append(detail)
            lines.append(
                "I soggetti con interesse piu alto nel cluster sono "
                + ", ".join(top_subjects)
                + "."
            )

        if asks_collaboration and profile_rows:
            ranked_entities = []
            area_frequency: dict[str, int] = {}
            action_samples: list[str] = []
            for row in profile_rows:
                subject = str(row.get("ente") or "Soggetto")
                count = str(row.get("collaboration_count") or "").strip() or "0"
                ranked_entities.append(f"{subject} ({count} aree/azioni)")
                for area in _split_pipe_values(row.get("collaboration_areas"), limit=8):
                    area_frequency[area] = area_frequency.get(area, 0) + 1
                for sample in _compact_action_samples(row.get("collaboration_actions"), limit=2):
                    if sample not in action_samples:
                        action_samples.append(sample)
                    if len(action_samples) >= 4:
                        break

            if area_frequency:
                top_areas = sorted(area_frequency.items(), key=lambda item: (-item[1], item[0].lower()))[:5]
                area_labels = ", ".join(area for area, _ in top_areas)
                lines.append(f"Le aree di collaborazione che emergono piu spesso sono: {area_labels}.")
            else:
                lines.append(
                    "Nei dati disponibili non compaiono etichette puntuali delle aree di collaborazione: "
                    "si osserva solo quante aree/azioni sono associate a ciascun soggetto."
                )
            if action_samples:
                lines.append(
                    "Fra i contenuti di collaborazione gia descritti nei questionari emergono soprattutto: "
                    + "; ".join(action_samples[:3])
                    + "."
                )

            lines.append(
                "Per numerosita di aree di collaborazione, i soggetti piu attivi risultano "
                + ", ".join(ranked_entities[:3])
                + "."
            )

        if not lines:
            return None
        return " ".join(lines)

    def _build_guided_bundle(self, cluster_label: str, document_scope: str = "local_docs", objective_key: str = "") -> str:
        """Build the guided bundle."""
        # COMMENTO: Costruisce guided bundle.
        _, selected_paths, include_local_docs, include_user_library, include_portal_docs, include_questionnaire_docs = self._resolve_competenze_scope(document_scope)
        if not include_local_docs:
            docs = search_integrated_context(
                cluster_label,
                top_k=6,
                query_mode="hybrid",
                relative_paths=selected_paths or None,
                include_local_docs=False,
                include_user_library=include_user_library,
                include_portal_docs=include_portal_docs,
                include_questionnaire_docs=include_questionnaire_docs,
                lock_local_docs_on_selected_library=False,
                retrieval_profile="competenze",
            )
            semantic_notes = [self._semantic_layer_note(path) for path in selected_paths]
            semantic_block = "\n\n".join(item for item in semantic_notes if item)
            doc_parts = []
            for idx, doc in enumerate(docs, start=1):
                doc_parts.append(f"[{idx}] {doc.get('document_name')}\n{_clip(doc.get('content', ''), 500)}")
            sections = []
            if semantic_block:
                sections.append("## Semantic layer della fonte selezionata\n" + semantic_block)
            sections.append(
                "## Documenti rilevanti della fonte selezionata\n"
                + ("\n\n".join(doc_parts) if doc_parts else "Nessun contenuto rilevante recuperato dalla fonte selezionata.")
            )
            return "\n\n".join(sections)

        safe_cluster = cluster_label.replace("'", "''")
        tables = [
            self._compact_table_records(
                "cluster_landscape",
                f"SELECT cluster_label, technologies, subjects, subject_count, record_count, priority_topics, target_trl, collaboration_areas "
                f"FROM cluster_landscape WHERE cluster_label = '{safe_cluster}' LIMIT 3",
                max_rows=3,
            ),
        ]
        if objective_key in {"similarity", "collaboration", "competences", "competence_table", "overlap"}:
            tables.append(
                self._compact_table_records(
                    "cluster_subject_profiles",
                    f"SELECT ente, technologies, priority_topics, expected_results, collaboration_areas, collaboration_count, target_trl "
                    f"FROM cluster_subject_profiles WHERE cluster_label = '{safe_cluster}' "
                    f"ORDER BY collaboration_count DESC, priority_count DESC, expected_result_count DESC LIMIT 8",
                    max_rows=8,
                )
            )
        if objective_key in {"interest", "overlap"}:
            tables.append(
                self._compact_table_records(
                    "subject_cluster_interest",
                    f"SELECT ente, interest_score, interest_level, max_trl, rationale "
                    f"FROM subject_cluster_interest WHERE cluster_label = '{safe_cluster}' "
                    f"ORDER BY interest_score DESC LIMIT 8",
                    max_rows=8,
                )
            )
        if objective_key == "interest":
            tables.append(
                self._compact_table_records(
                    "subject_cluster_interest_final",
                    f"SELECT ente, interest_score_final, interest_level_final, interest_rationale_final "
                    f"FROM subject_cluster_interest_final WHERE cluster_label = '{safe_cluster}' "
                    f"ORDER BY interest_score_final DESC LIMIT 8",
                    max_rows=8,
                )
            )
        tables.append(
            self._compact_table_records(
                "technology_cluster_bridge",
                f"SELECT cluster_label, technology_label, description "
                f"FROM technology_cluster_bridge WHERE cluster_label = '{safe_cluster}' LIMIT 10",
                max_rows=10,
            )
        )
        docs = self.search.semantic_search(cluster_label, top_k=3)
        doc_parts = []
        for idx, doc in enumerate(docs, start=1):
            doc_parts.append(f"[{idx}] {doc.get('document_name')}\n{_clip(doc.get('content', ''), 450)}")
        sections = tables
        sections.append("## Documenti rilevanti\n" + ("\n\n".join(doc_parts) if doc_parts else "Nessun documento rilevante nella fonte selezionata."))
        return "\n\n".join(sections)

    def _guided_fallback(self, cluster_label: str, objective: Dict[str, str], bundle: str) -> str:
        """Handle the guided fallback logic for this module."""
        # COMMENTO: Gestisce guided fallback.
        return (
            f"## {objective['title']}\n"
            "Modalita locale senza LLM attivo.\n\n"
            f"Cluster: {cluster_label}\n"
            f"Istruzione: {objective['instruction']}\n\n"
            f"Bundle utilizzato:\n{bundle}"
        )

    def _classify(self, question: str) -> str:
        """Handle the classify logic for this module."""
        # COMMENTO: Classifica.
        q = question.lower()
        docs_hits = sum(
            token in q
            for token in [
                "piano strategico",
                "rome technopole",
                "step",
                "orientamenti",
                "document",
                "pdf",
                "txt",
                "strateg",
                "filier",
            ]
        )
        sql_hits = sum(
            token in q
            for token in [
                "quanti",
                "conteggio",
                "tabella",
                "trend",
                "top",
                "gdl",
                "trl",
                "ente",
                "tecnologia",
                "competenze",
                "gap",
                "fabbisogni",
                "collaborazione",
                "priorit",
            ]
        )
        if docs_hits and not sql_hits:
            return "docs"
        if sql_hits and not docs_hits:
            return "sql"
        return "hybrid"

    def _select_doc_filter(self, question: str) -> Optional[str]:
        """Handle the select doc filter logic for this module."""
        # COMMENTO: Seleziona doc filter.
        rows = self.catalog.search(query_text=question, limit=5)
        names = [row.get("Nome_file") for row in rows if row.get("Nome_file")]
        q = question.lower()
        manual_boosts = []
        if "piano strategico" in q or "rome technopole" in q:
            manual_boosts.append("Piano Strategico Rome Technopole.pdf")
        if "step" in q:
            manual_boosts.extend(
                [
                    "Scheda Avviso STEP.pdf",
                    "STEP per la Ricerca nel Lazio.pdf",
                    "Presentazione bandi step regionale.pdf",
                    "Filiere Tecnologiche e Infrastrutture STEP.pdf",
                ]
            )
        if "orientamenti" in q or "unione europea" in q:
            manual_boosts.append("Orientamenti delle tecnologie strategiche dell'Unione Europea.pdf")
        names = manual_boosts + names
        return self.search.make_eq_filter_for_names(names, field="document_name", max_items=3)

    def _run_docs(self, question: str, document_scope: str = "local_docs") -> str:
        """Handle the run docs logic for this module."""
        # COMMENTO: Esegue docs.
        total_start = now_ms()
        _, selected_paths, include_local_docs, include_user_library, include_portal_docs, include_questionnaire_docs = self._resolve_competenze_scope(document_scope)
        if not include_local_docs and not selected_paths:
            return (
                "Nessun documento attivo nel perimetro selezionato per `RAG Competenze`. "
                "Attiva prima almeno un documento dalla Libreria documentale."
            )
        retrieval_start = now_ms()
        docs = search_integrated_context(
            question,
            top_k=8,
            query_mode="hybrid",
            relative_paths=selected_paths or None,
            include_local_docs=include_local_docs,
            include_user_library=include_user_library,
            include_portal_docs=include_portal_docs,
            include_questionnaire_docs=include_questionnaire_docs,
            lock_local_docs_on_selected_library=False,
            retrieval_profile="competenze",
        )
        log_timing("competenze.docs.retrieval", retrieval_start, hits=len(docs), doc_scope=document_scope)
        if not docs:
            return "Non ho trovato evidenze documentali coerenti nel perimetro selezionato per la domanda corrente."
        semantic_notes = [
            self._semantic_layer_note(path)
            for path in selected_paths
        ]
        semantic_block = "\n\n".join(item for item in semantic_notes if item)
        context_scope = (
            "Contesto documentale Competenze:\n"
            if not selected_paths
            else "Contesto documentale Competenze filtrato sulle fonti attive selezionate:\n"
        )
        answer_start = now_ms()
        result = answer_document_question(
            question,
            "hybrid",
            docs,
            self.llm_client,
            (
                ("Semantic layer della sorgente:\n" + semantic_block + "\n\n") if semantic_block else ""
            ) + context_scope + build_integrated_context(docs),
        )
        log_timing("competenze.docs.answer", answer_start, hits=len(docs), doc_scope=document_scope)
        log_timing("competenze.docs.total", total_start, hits=len(docs), doc_scope=document_scope)
        return result

    def _run_sql(self, question: str, cluster_label: str | None = None, technologies: list[str] | None = None) -> str:
        """Handle the run sql logic for this module."""
        # COMMENTO: Esegue sql.
        total_start = now_ms()
        if self.llm_client is None:
            sql = self._fallback_sql(question, cluster_label=cluster_label, technologies=technologies)
            raw = self.local_kb.read_sql_data(query=sql)
            log_timing("competenze.sql.total", total_start, mode="fallback_no_llm", cluster=cluster_label or "")
            return self._deterministic_sql_summary(question, sql, raw)

        question_lower = question.lower()
        use_fast_sql_template = bool(cluster_label) and any(
            token in question_lower
            for token in ["interesse", "interessati", "collabor", "trl", "soggetti", "enti", "priorit", "risultati attesi"]
        )

        if use_fast_sql_template:
            sql = self._fallback_sql(question, cluster_label=cluster_label, technologies=technologies)
        else:
            schema = self.local_kb.analyze_schema()
            guidance = """
Tabelle prioritarie:
- questionnaire_profiles: profili aggregati per ente/email/GDL/tecnologia con priorita, risultati attesi, TRL e aree di collaborazione
- questionnaire_fact: profili aggregati con cluster tecnologico derivato
- technology_cluster_bridge: bridge cluster -> tecnologia associata
- cluster_landscape: aggregazione per cluster tecnologico
- cluster_subject_profiles: aggregazione per cluster e soggetto
- subject_cluster_interest: score/livello di interesse strutturato per cluster e soggetto
- subject_cluster_intent_ai: analisi AI dell'intenzione e del commitment testuale
- subject_cluster_interest_final: fusione tra score strutturato e score AI di intenzione
- technology_landscape: aggregazione per GDL e tecnologia
- entity_landscape: aggregazione per ente
- raw_questionnaire_responses: risposte grezze del questionario

Regole SQL:
- usa solo SELECT
- usa sintassi SQLite
- preferisci questionnaire_fact, cluster_subject_profiles, subject_cluster_interest_final, subject_cluster_interest, technology_landscape, entity_landscape
- se il cluster selezionato e esplicito, filtra o priorizza quel cluster quando la domanda lo consente
- limita a 15 righe se la query restituisce dettagli
- niente DDL/DML
"""
            sql_prompt = (
                "Genera una singola query SQL SQLite per rispondere alla domanda. "
                "Restituisci solo SQL in un blocco ```sql```."
            )
            scope_block = ""
            if cluster_label:
                tech_text = ", ".join((technologies or [])[:8])
                scope_block = f"Cluster selezionato: {cluster_label}\nTecnologie associate: {tech_text}\n\n"
            sql_llm_start = now_ms()
            try:
                sql_resp = self.llm_client.complete_chat(
                    [
                        SystemMessage(content=sql_prompt),
                        UserMessage(content=f"{schema}\n\n{guidance}\n\n{scope_block}Domanda: {question}"),
                    ]
                )
                log_timing("competenze.sql.generate_query", sql_llm_start, cluster=cluster_label or "")
                sql = _extract_sql(sql_resp.choices[0].message.content)
            except Exception:
                log_timing("competenze.sql.generate_query_timeout", sql_llm_start, cluster=cluster_label or "")
                sql = self._fallback_sql(question, cluster_label=cluster_label, technologies=technologies)
            if not sql.lower().startswith("select"):
                sql = self._fallback_sql(question, cluster_label=cluster_label, technologies=technologies)

        sql_exec_start = now_ms()
        raw = self.local_kb.read_sql_data(query=sql)
        if raw.startswith("Local SQL error") or raw.startswith("Query returned no results"):
            if "subject_cluster_interest_final" in sql:
                safe_cluster = str(cluster_label or "").replace("'", "''").strip()
                if safe_cluster:
                    sql = f"""
SELECT cluster_label, ente, interest_score, interest_level, max_trl, rationale
FROM subject_cluster_interest
WHERE cluster_label = '{safe_cluster}'
ORDER BY interest_score DESC, ente ASC
LIMIT 15
""".strip()
                    raw = self.local_kb.read_sql_data(query=sql)
            if raw.startswith("Local SQL error") or raw.startswith("Query returned no results"):
                sql = self._fallback_sql(question, cluster_label=cluster_label, technologies=technologies)
                raw = self.local_kb.read_sql_data(query=sql)
        records = self.local_kb.read_sql_records(query=sql, max_rows=50)
        log_timing("competenze.sql.execute", sql_exec_start, rows=len(records), cluster=cluster_label or "")

        analysis_prompt = """
Sei un analista dell'ecosistema dell'innovazione.
Rispondi in italiano in modo chiaro e diretto, senza appendici tecniche.

Regole obbligatorie:
- se la domanda e fattuale o semplice, rispondi in 2-4 frasi oppure con un elenco molto breve
- usa un tono interpretativo solo quando la domanda richiede davvero analisi, confronti o implicazioni
- cita solo le informazioni necessarie per rispondere alla domanda
- se i dati non bastano, dillo chiaramente in una frase breve
- analizza tutte le righe ricevute, non solo un campione
- se la domanda chiede "quali soggetti/enti", elenca tutti i valori distinti del campo `ente` presenti nelle righe ricevute
- non mostrare SQL, query, conteggi di righe, dump, blocchi "evidenze", note di sistema o dettagli tecnici di backend
- non chiudere con offerte automatiche del tipo "se desiderate posso..."
"""
        analysis_start = now_ms()
        try:
            analysis = self.llm_client.complete_chat(
                [
                    SystemMessage(content=analysis_prompt),
                    UserMessage(
                        content=(
                            f"Domanda: {question}\n\n"
                            f"Righe complete restituite ({len(records)}):\n"
                            f"{json.dumps(records, ensure_ascii=False)}"
                        )
                    ),
                ]
            )
            log_timing("competenze.sql.summarize", analysis_start, rows=len(records), cluster=cluster_label or "")
            summary_text = analysis.choices[0].message.content
        except Exception:
            log_timing("competenze.sql.summarize_timeout", analysis_start, rows=len(records), cluster=cluster_label or "")
            summary_text = self._deterministic_sql_summary(question, sql, raw)
        log_timing(
            "competenze.sql.total",
            total_start,
            rows=len(records),
            cluster=cluster_label or "",
            mode="fast_template" if use_fast_sql_template else "llm_query",
        )
        return summary_text

    def _fallback_sql(self, question: str, cluster_label: str | None = None, technologies: list[str] | None = None) -> str:
        """Handle the fallback sql logic for this module."""
        # COMMENTO: Gestisce fallback sql.
        q = question.lower()
        safe_cluster = str(cluster_label or "").replace("'", "''").strip()
        if safe_cluster:
            if "interesse" in q or "investment" in q or "investimento" in q:
                return f"""
SELECT cluster_label, ente, interest_score, interest_level, max_trl, rationale
FROM subject_cluster_interest
WHERE cluster_label = '{safe_cluster}'
ORDER BY interest_score DESC, ente ASC
LIMIT 15
""".strip()
            return f"""
SELECT cluster_label, ente, technologies, priority_topics, expected_results, collaboration_areas, collaboration_count, target_trl
FROM cluster_subject_profiles
WHERE cluster_label = '{safe_cluster}'
ORDER BY priority_count DESC, expected_result_count DESC, collaboration_count DESC, ente ASC
LIMIT 15
""".strip()
        if "ente" in q and ("top" in q or "piu" in q or "più" in q):
            return """
SELECT ente, contributor_count, gdls
FROM entity_landscape
ORDER BY contributor_count DESC, ente ASC
LIMIT 10
""".strip()
        if "trl" in q:
            return """
SELECT gdl, tecnologia, target_trl, contributor_count
FROM technology_landscape
WHERE target_trl <> ''
ORDER BY contributor_count DESC, tecnologia ASC
LIMIT 15
""".strip()
        if "collabor" in q:
            return """
SELECT gdl, tecnologia, collaboration_areas, entity_count
FROM technology_landscape
WHERE collaboration_areas <> ''
ORDER BY entity_count DESC, tecnologia ASC
LIMIT 15
""".strip()
        return """
SELECT gdl, tecnologia, entity_count, contributor_count, priority_topics, target_trl, collaboration_areas
FROM technology_landscape
ORDER BY entity_count DESC, contributor_count DESC, tecnologia ASC
LIMIT 15
""".strip()

    def _fuse(self, question: str, docs_result: str, sql_result: str) -> str:
        """Handle the fuse logic for this module."""
        # COMMENTO: Combina.
        if self.llm_client is None:
            return (
                "## Valutazione complessiva\n"
                "Modalita locale senza LLM: la risposta combina evidenze documentali e dati strutturati, ma la sintesi e deterministica.\n\n"
                f"Domanda: {question}\n\n---\n## Contesto documentale\n{docs_result}\n\n## Contesto dati\n{sql_result}"
            )
        fuse_start = now_ms()
        fusion_prompt = """
Fondi risultati documentali e risultati tabellari in una risposta unica per il management.
Obblighi:
- italiano
- collega i dati del questionario con gli orientamenti strategici dei documenti
- evidenzia gap di innovazione, competenze, fabbisogni, aree di collaborazione e possibili progettualita ad alto valore
- non inventare numeri
- usa markdown semplice con sezioni brevi
- apri con una lettura interpretativa, non con un elenco meccanico
- evita di ripetere in modo pedissequo tutto il contenuto di partenza
- privilegia insight, implicazioni e connessioni tra i segnali
"""
        try:
            result = self.llm_client.complete_chat(
                [
                    SystemMessage(content=fusion_prompt),
                    UserMessage(
                        content=(
                            f"Domanda: {question}\n\n"
                            f"Contesto documentale:\n{_clip(docs_result)}\n\n"
                            f"Contesto dati:\n{_clip(sql_result)}"
                        )
                    ),
                ]
            )
            log_timing("competenze.fuse.llm", fuse_start)
            return result.choices[0].message.content
        except Exception:
            log_timing("competenze.fuse.timeout", fuse_start)
            return (
                "## Sintesi integrata\n"
                "Il modello remoto non ha completato la fusione nei tempi previsti; riporto quindi una sintesi locale delle due componenti.\n\n"
                f"Contesto documentale:\n{_clip(docs_result, 1600)}\n\n"
                f"Contesto dati:\n{_clip(sql_result, 1600)}"
            )

    def _deterministic_sql_summary(self, question: str, sql: str, raw: str) -> str:
        """Handle the deterministic sql summary logic for this module."""
        # COMMENTO: Gestisce deterministic sql summary.
        highlights = [
            "Risposta in fallback deterministico: il modello LLM non e configurato nell'ambiente locale.",
            "La query e stata eseguita sulla base dati locale derivata dall'Excel.",
            "Usa questo output per verificare che la UI, il backend locale e le viste curate funzionino correttamente.",
        ]
        return (
            "## Analisi dati\n"
            + "\n".join(f"- {line}" for line in highlights)
            + f"\n\nDomanda\n{question}\n\nSQL\n```sql\n{sql}\n```\n\nRisultati\n{raw}"
        )

    def _compact_sql_evidence(self, sql: str, raw: str, max_chars: int = 1800) -> str:
        """Handle the compact sql evidence logic for this module."""
        # COMMENTO: Compatta sql evidence.
        clipped = _clip(raw, max_chars)
        return (
            "## Evidenze principali\n"
            "Sintesi dei dati usati per la risposta:\n\n"
            f"```sql\n{sql}\n```\n\n"
            f"{clipped}"
        )


def build_local_fusion_executor() -> SimpleExecutor:
    """Build the local fusion executor."""
    # COMMENTO: Costruisce local fusion executor.
    return SimpleExecutor(runtime=LocalFusionRuntime())



