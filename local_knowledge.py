from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

import pandas as pd
from persistent_rag_index import PersistedChunk, PersistentRagIndex

try:
    from pypdf import PdfReader
except Exception:
    PdfReader = None  # type: ignore

from ocr_fallback import extract_pdf_text_with_ocr


CURATED_SCHEMA_VERSION = 3
AI_INTENT_PROMPT_VERSION = 3


def _clean_text(value: Any) -> str:
    """Handle the clean text logic for this module."""
    # COMMENTO: Pulisce text.
    if value is None:
        return ""
    if isinstance(value, float) and pd.isna(value):
        return ""
    text = str(value)
    text = text.replace("_x000D_", "\n").replace("\xa0", " ")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _slugify(name: str) -> str:
    """Handle the slugify logic for this module."""
    # COMMENTO: Converte in slug.
    name = _clean_text(name).lower()
    name = re.sub(r"[^a-z0-9]+", "_", name)
    return name.strip("_") or "table"


def _tokenize(text: str) -> List[str]:
    """Handle the tokenize logic for this module."""
    # COMMENTO: Suddivide in token.
    return re.findall(r"[a-z0-9]{2,}", _clean_text(text).lower())


def _join_unique(values: Iterable[Any], sep: str = " | ") -> str:
    """Handle the join unique logic for this module."""
    # COMMENTO: Gestisce join unique.
    seen = set()
    out: List[str] = []
    for value in values:
        cleaned = _clean_text(value)
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            out.append(cleaned)
    return sep.join(out)


def _dedupe_labels(values: Iterable[Any]) -> List[str]:
    """Handle the dedupe labels logic for this module."""
    # COMMENTO: Gestisce dedupe labels.
    preferred: Dict[str, str] = {}
    for value in values:
        cleaned = _clean_text(value)
        if not cleaned:
            continue
        key = cleaned.casefold()
        current = preferred.get(key)
        if current is None or cleaned < current:
            preferred[key] = cleaned
    return sorted(preferred.values())


def _normalize_selection(values: Any) -> List[str]:
    """Handle the normalize selection logic for this module."""
    # COMMENTO: Normalizza selection.
    if values is None:
        return []
    if isinstance(values, str):
        cleaned = _clean_text(values)
        return [cleaned] if cleaned else []
    normalized: List[str] = []
    for value in values:
        cleaned = _clean_text(value)
        if cleaned:
            normalized.append(cleaned)
    return normalized


def _safe_filename(name: str) -> str:
    """Handle the safe filename logic for this module."""
    # COMMENTO: Gestisce safe filename.
    return Path(_clean_text(name)).name


def _sanitize_dataframe_columns(df: pd.DataFrame) -> pd.DataFrame:
    """Handle the sanitize dataframe columns logic for this module."""
    # COMMENTO: Sanifica dataframe columns.
    cleaned = df.copy()
    columns: List[str] = []
    seen: Dict[str, int] = {}
    for idx, raw in enumerate(cleaned.columns, start=1):
        base = _clean_text(raw) or f"column_{idx}"
        count = seen.get(base, 0)
        seen[base] = count + 1
        columns.append(base if count == 0 else f"{base}_{count + 1}")
    cleaned.columns = columns
    return cleaned


def _parse_filter_expression(filter_expression: Optional[str]) -> Dict[str, set[str]]:
    """Handle the parse filter expression logic for this module."""
    # COMMENTO: Analizza filter expression.
    if not filter_expression:
        return {}

    matches = re.findall(r"([A-Za-z_][A-Za-z0-9_]*)\s+eq\s+'([^']*(?:''[^']*)*)'", filter_expression)
    parsed: Dict[str, set[str]] = {}
    for field, raw_value in matches:
        value = raw_value.replace("''", "'").strip().lower()
        parsed.setdefault(field.lower(), set()).add(value)
    return parsed


def _extract_trl_number(value: Any) -> int:
    """Handle the extract trl number logic for this module."""
    # COMMENTO: Estrae trl number.
    match = re.search(r"TRL\s*([1-9])", _clean_text(value), flags=re.IGNORECASE)
    return int(match.group(1)) if match else 0


def _matches_keyword(text: str, keyword: str) -> bool:
    """Check whether the keyword."""
    # COMMENTO: Gestisce matches keyword.
    normalized_text = _clean_text(text).lower()
    normalized_keyword = _clean_text(keyword).lower()
    if " " in normalized_keyword:
        return normalized_keyword in normalized_text
    return re.search(rf"\b{re.escape(normalized_keyword)}", normalized_text) is not None


@dataclass
class LocalChunk:
    content: str
    document_name: str
    source: str
    id: str
    tipo: str = ""
    area: str = ""
    topic: str = ""
    ente: str = ""
    token_set: frozenset[str] = frozenset()


class LocalKnowledgeBase:
    def __init__(self, docs_dir: str, excel_path: str, cache_dir: str):
        """Handle the init logic for this module."""
        # COMMENTO: Inizializza l'istanza.
        self.docs_dir = Path(docs_dir)
        self.excel_path = Path(excel_path)
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.sqlite_path = self.cache_dir / "local_questionnaire.db"
        self._sheets: Optional[Dict[str, pd.DataFrame]] = None
        self._catalog_rows: Optional[List[Dict[str, Any]]] = None
        self._doc_chunks: Optional[List[LocalChunk]] = None
        self._metadata_by_name: Optional[Dict[str, Dict[str, Any]]] = None
        self._grouped_tech_frame: Optional[pd.DataFrame] = None
        self._doc_index = PersistentRagIndex(cache_dir=str(self.cache_dir))

    def is_available(self) -> bool:
        """Handle the is available logic for this module."""
        # COMMENTO: Verifica se available.
        return self.docs_dir.exists() and bool(self._source_files())

    def sheet_names(self) -> List[str]:
        """Handle the sheet names logic for this module."""
        # COMMENTO: Gestisce sheet names.
        return list(self._get_sheets().keys())

    def get_gdl_options(self) -> List[str]:
        """Return the gdl options."""
        # COMMENTO: Restituisce gdl options.
        profiles = self._get_questionnaire_profiles()
        if profiles.empty:
            return []
        values = sorted({value for value in profiles["gdl"].map(_clean_text) if value})
        return values

    def get_technology_options(self, gdl: Any = None) -> List[str]:
        """Return the technology options."""
        # COMMENTO: Restituisce technology options.
        profiles = self._filter_profiles(gdl=gdl)
        if profiles.empty:
            return []
        return _dedupe_labels(profiles["tecnologia"].map(_clean_text))

    def get_subject_options(self, gdl: Any = None, technology: Any = None) -> List[str]:
        """Return the subject options."""
        # COMMENTO: Restituisce subject options.
        profiles = self._filter_profiles(gdl=gdl, technology=technology)
        if profiles.empty:
            return []
        return _dedupe_labels(profiles["ente"].map(_clean_text))

    def get_all_subject_options(self) -> List[str]:
        """Return the all subject options."""
        # COMMENTO: Restituisce all subject options.
        profiles = self._get_questionnaire_profiles()
        if profiles.empty:
            return []
        return _dedupe_labels(profiles["ente"].map(_clean_text))


    def get_cluster_options(self) -> List[str]:
        """Return the cluster options."""
        # COMMENTO: Restituisce cluster options.
        grouped = self._get_grouped_technologies_frame()
        if grouped.empty:
            return self.get_technology_options()
        return _dedupe_labels(grouped["cluster_label"].tolist())

    def get_cluster_technologies(self, cluster_label: Optional[str]) -> List[str]:
        """Return the cluster technologies."""
        # COMMENTO: Restituisce cluster technologies.
        grouped = self._get_grouped_technologies_frame()
        selected = _clean_text(cluster_label)
        if not selected:
            return []
        if grouped.empty:
            return [selected]
        subset = grouped[grouped["cluster_label"].map(_clean_text) == selected]
        if subset.empty:
            return [selected]
        return _dedupe_labels(subset["technology_label"].tolist())

    def get_cluster_descriptions(self, cluster_label: Optional[str]) -> List[Dict[str, str]]:
        """Return the cluster descriptions."""
        # COMMENTO: Restituisce cluster descriptions.
        grouped = self._get_grouped_technologies_frame()
        selected = _clean_text(cluster_label)
        if not selected or grouped.empty:
            return []
        subset = grouped[grouped["cluster_label"].map(_clean_text) == selected]
        if subset.empty:
            return []
        out: List[Dict[str, str]] = []
        for _, row in subset.iterrows():
            out.append(
                {
                    "technology": _clean_text(row.get("technology_label")),
                    "description": _clean_text(row.get("description")),
                }
            )
        return out

    def _split_pipe_values(self, value: Any) -> List[str]:
        """Handle the split pipe values logic for this module."""
        # COMMENTO: Gestisce split pipe values.
        return [item for item in (_clean_text(part) for part in _clean_text(value).split("|")) if item]

    def _compute_interest_metrics(self, row: Dict[str, Any]) -> Dict[str, Any]:
        """Handle the compute interest metrics logic for this module."""
        # COMMENTO: Gestisce compute interest metrics.
        priority_count = float(row.get("priority_count", 0) or 0)
        expected_count = float(row.get("expected_result_count", 0) or 0)
        collaboration_count = float(row.get("collaboration_count", 0) or 0)
        email_count = float(row.get("email_count", 0) or 0)
        technologies_count = len(self._split_pipe_values(row.get("technologies", "")))
        max_trl = max((_extract_trl_number(value) for value in self._split_pipe_values(row.get("target_trl", ""))), default=0)

        priority_component = min(priority_count, 4.0) / 4.0 * 3.0
        expected_component = min(expected_count, 4.0) / 4.0 * 2.5
        collaboration_component = min(collaboration_count, 6.0) / 6.0 * 2.0
        technology_component = min(float(technologies_count), 3.0) / 3.0 * 1.5
        evidence_signals = sum(
            1
            for key in ["priority_notes", "expected_results", "collaboration_actions", "priority_topics"]
            if _clean_text(row.get(key))
        )
        evidence_component = min(evidence_signals, 4) / 4.0 * 0.7 + min(email_count, 2.0) / 2.0 * 0.3

        score = round(min(10.0, 1.0 + priority_component + expected_component + collaboration_component + technology_component + evidence_component), 1)
        if score >= 8.5:
            level = "Molto alto"
        elif score >= 6.5:
            level = "Alto"
        elif score >= 4.5:
            level = "Medio"
        elif score >= 2.5:
            level = "Medio-basso"
        else:
            level = "Basso"

        rationale = []
        if priority_count:
            rationale.append(f"priorita dichiarate={int(priority_count)}")
        if expected_count:
            rationale.append(f"risultati attesi={int(expected_count)}")
        if collaboration_count:
            rationale.append(f"azioni/aree di collaborazione={int(collaboration_count)}")
        if technologies_count:
            rationale.append(f"tecnologie presidiate={technologies_count}")
        if evidence_signals:
            rationale.append(f"evidenze testuali={evidence_signals}")
        if max_trl:
            rationale.append(f"TRL massimo osservato={max_trl} (maturita, non punteggio di interesse)")

        return {
            "interest_score": score,
            "interest_level": level,
            "max_trl": max_trl,
            "rationale": "; ".join(rationale),
        }

    def _compute_final_interest_level(self, score: float) -> str:
        """Handle the compute final interest level logic for this module."""
        # COMMENTO: Gestisce compute final interest level.
        if score >= 8.5:
            return "Molto alto"
        if score >= 6.5:
            return "Alto"
        if score >= 4.5:
            return "Medio"
        if score >= 2.5:
            return "Medio-basso"
        return "Basso"

    def _build_interest_evidence_text(self, row: Dict[str, Any]) -> str:
        """Build the interest evidence text."""
        # COMMENTO: Costruisce interest evidence text.
        parts = [
            f"Cluster: {_clean_text(row.get('cluster_label'))}",
            f"Soggetto: {_clean_text(row.get('ente'))}",
            f"Tecnologie: {_clean_text(row.get('technologies'))}",
            f"Priorita: {_clean_text(row.get('priority_topics'))}",
            f"Note priorita: {_clean_text(row.get('priority_notes'))}",
            f"Risultati attesi: {_clean_text(row.get('expected_results'))}",
            f"Collaborazioni: {_clean_text(row.get('collaboration_areas'))}",
            f"Azioni collaborazione: {_clean_text(row.get('collaboration_actions'))}",
            f"TRL osservati: {_clean_text(row.get('target_trl'))}",
        ]
        return "\\n".join([part for part in parts if _clean_text(part)])

    def _heuristic_intent_analysis(self, evidence_text: str) -> Dict[str, Any]:
        """Handle the heuristic intent analysis logic for this module."""
        # COMMENTO: Gestisce heuristic intent analysis.
        text_lower = _clean_text(evidence_text).lower()
        strong_markers = [
            "assolutamente", "forte interesse", "alta priorita", "priorita strategica", "vogliamo",
            "intendiamo", "puntiamo", "investire", "partecipare", "collaborare", "sviluppare",
            "realizzare", "roadmap", "programma", "attivare", "industrializzare",
        ]
        medium_markers = [
            "interesse", "opportunita", "progetto", "sperimentazione", "prototipo", "validazione",
            "partnership", "integrazione", "supporto", "ricerca", "iniziativa",
        ]
        cautious_markers = ["valutare", "potenziale", "possibile", "eventuale", "esplorare", "monitorare"]
        strong_hits = [marker for marker in strong_markers if marker in text_lower]
        medium_hits = [marker for marker in medium_markers if marker in text_lower]
        cautious_hits = [marker for marker in cautious_markers if marker in text_lower]
        score = 3.0 + min(len(strong_hits), 4) * 1.3 + min(len(medium_hits), 4) * 0.5 - min(len(cautious_hits), 3) * 0.4
        score = round(max(1.0, min(10.0, score)), 1)
        if score >= 8.5:
            label = "Molto alto"
        elif score >= 6.5:
            label = "Alto"
        elif score >= 4.5:
            label = "Medio"
        elif score >= 2.5:
            label = "Medio-basso"
        else:
            label = "Basso"
        positives = strong_hits[:3] + medium_hits[:2]
        cautions = cautious_hits[:2]
        rationale_parts = []
        if positives:
            rationale_parts.append("segnali positivi: " + ", ".join(positives))
        if cautions:
            rationale_parts.append("segnali cautela: " + ", ".join(cautions))
        if not rationale_parts:
            rationale_parts.append("segnali testuali deboli o neutri")
        return {
            "intent_score_ai": score,
            "intent_label_ai": label,
            "intent_rationale_ai": "; ".join(rationale_parts),
            "signals_positive": json.dumps(positives, ensure_ascii=True),
            "signals_caution": json.dumps(cautions, ensure_ascii=True),
            "source_excerpt": _clean_text(evidence_text)[:500],
        }

    def _infer_ai_intent(self, llm_client: Any, row: Dict[str, Any]) -> Dict[str, Any]:
        """Handle the infer ai intent logic for this module."""
        # COMMENTO: Determina ai intent.
        evidence_text = self._build_interest_evidence_text(row)
        fallback = self._heuristic_intent_analysis(evidence_text)
        if llm_client is None:
            return fallback
        try:
            from llm import SystemMessageT as SystemMessage, UserMessageT as UserMessage
            system_prompt = (
                "Sei un analista che valuta l'intenzione di investimento e partecipazione di un soggetto su una tecnologia. "
                "Restituisci solo JSON valido. Valuta solo la forza di intenzione nel testo, non il TRL. "
                "Campi richiesti: intent_score_ai (1-10), intent_label_ai, intent_rationale_ai, signals_positive, signals_caution, source_excerpt."
            )
            user_prompt = (
                f"Cluster: {_clean_text(row.get('cluster_label'))}\n"
                f"Soggetto: {_clean_text(row.get('ente'))}\n"
                "Analizza i testi e stima la forza di intenzione o interesse.\n\n"
                f"Testi:\n{evidence_text}\n\n"
                "Regole: intent_score_ai da 1 a 10; non usare il TRL come punteggio; source_excerpt max 240 caratteri."
            )
            response = llm_client.complete_chat([
                SystemMessage(content=system_prompt),
                UserMessage(content=user_prompt),
            ])
            payload = _clean_text(response.choices[0].message.content)
            match = re.search(r"\{.*\}", payload, flags=re.DOTALL)
            parsed = json.loads(match.group(0) if match else payload)
            score = float(parsed.get("intent_score_ai", fallback["intent_score_ai"]))
            score = round(max(1.0, min(10.0, score)), 1)
            label = self._compute_final_interest_level(score)
            positive = parsed.get("signals_positive", [])
            caution = parsed.get("signals_caution", [])
            if not isinstance(positive, list):
                positive = [str(positive)] if positive else []
            if not isinstance(caution, list):
                caution = [str(caution)] if caution else []
            return {
                "intent_score_ai": score,
                "intent_label_ai": label,
                "intent_rationale_ai": _clean_text(parsed.get("intent_rationale_ai")) or fallback["intent_rationale_ai"],
                "signals_positive": json.dumps([_clean_text(v) for v in positive if _clean_text(v)][:5], ensure_ascii=True),
                "signals_caution": json.dumps([_clean_text(v) for v in caution if _clean_text(v)][:5], ensure_ascii=True),
                "source_excerpt": _clean_text(parsed.get("source_excerpt"))[:240] or fallback["source_excerpt"],
            }
        except Exception:
            return fallback

    def _infer_ai_intent_batch(self, llm_client: Any, rows: List[Dict[str, Any]]) -> Dict[tuple[str, str], Dict[str, Any]]:
        """Handle the infer ai intent batch logic for this module."""
        # COMMENTO: Determina ai intent batch.
        results: Dict[tuple[str, str], Dict[str, Any]] = {}
        fallback_map: Dict[tuple[str, str], Dict[str, Any]] = {}
        if not rows:
            return results

        payload_rows = []
        for row in rows:
            key = (_clean_text(row.get("cluster_label")), _clean_text(row.get("ente")))
            evidence_text = self._build_interest_evidence_text(row)
            fallback = self._heuristic_intent_analysis(evidence_text)
            fallback_map[key] = fallback
            payload_rows.append(
                {
                    "cluster_label": key[0],
                    "ente": key[1],
                    "evidence_text": evidence_text[:1200],
                }
            )

        if llm_client is None:
            for key, value in fallback_map.items():
                results[key] = value
            return results

        try:
            from llm import SystemMessageT as SystemMessage, UserMessageT as UserMessage

            system_prompt = (
                "Sei un analista che valuta l'intenzione di investimento e partecipazione di piu soggetti su una tecnologia o cluster. "
                "Restituisci solo JSON valido. Per ogni elemento valuta solo la forza di intenzione nel testo, non il TRL. "
                "Usa sempre questa tassonomia per intent_label_ai: Molto alto, Alto, Medio, Medio-basso, Basso."
            )
            user_prompt = (
                "Analizza la lista seguente e restituisci un array JSON. "
                "Ogni oggetto deve contenere: cluster_label, ente, intent_score_ai (1-10), intent_label_ai, intent_rationale_ai, signals_positive, signals_caution, source_excerpt. "
                "Non aggiungere testo fuori dal JSON.\n\n"
                f"Input: {json.dumps(payload_rows, ensure_ascii=True)}"
            )
            response = llm_client.complete_chat([
                SystemMessage(content=system_prompt),
                UserMessage(content=user_prompt),
            ])
            payload = _clean_text(response.choices[0].message.content)
            match = re.search(r"\[.*\]", payload, flags=re.DOTALL)
            parsed = json.loads(match.group(0) if match else payload)
            if not isinstance(parsed, list):
                parsed = []

            for item in parsed:
                key = (_clean_text(item.get("cluster_label")), _clean_text(item.get("ente")))
                if key not in fallback_map:
                    continue
                score = float(item.get("intent_score_ai", fallback_map[key]["intent_score_ai"]))
                score = round(max(1.0, min(10.0, score)), 1)
                positive = item.get("signals_positive", [])
                caution = item.get("signals_caution", [])
                if not isinstance(positive, list):
                    positive = [str(positive)] if positive else []
                if not isinstance(caution, list):
                    caution = [str(caution)] if caution else []
                results[key] = {
                    "intent_score_ai": score,
                    "intent_label_ai": self._compute_final_interest_level(score),
                    "intent_rationale_ai": _clean_text(item.get("intent_rationale_ai")) or fallback_map[key]["intent_rationale_ai"],
                    "signals_positive": json.dumps([_clean_text(v) for v in positive if _clean_text(v)][:5], ensure_ascii=True),
                    "signals_caution": json.dumps([_clean_text(v) for v in caution if _clean_text(v)][:5], ensure_ascii=True),
                    "source_excerpt": _clean_text(item.get("source_excerpt"))[:240] or fallback_map[key]["source_excerpt"],
                }

            for key, fallback in fallback_map.items():
                results.setdefault(key, fallback)
            return results
        except Exception:
            for key, fallback in fallback_map.items():
                results[key] = fallback
            return results

    def refresh_ai_interest_tables(self, llm_client: Any = None, cluster_label: Optional[str] = None) -> None:
        """Refresh the ai interest tables."""
        # COMMENTO: Aggiorna ai interest tables.
        self._ensure_sqlite()
        with sqlite3.connect(self.sqlite_path) as conn:
            profiles_all = pd.read_sql("SELECT * FROM cluster_subject_profiles", conn)
            structured_all = pd.read_sql("SELECT * FROM subject_cluster_interest", conn)
            try:
                cached_ai = pd.read_sql("SELECT * FROM subject_cluster_intent_ai", conn)
            except Exception:
                cached_ai = pd.DataFrame()
            try:
                cached_final = pd.read_sql("SELECT * FROM subject_cluster_interest_final", conn)
            except Exception:
                cached_final = pd.DataFrame()

        if profiles_all.empty or structured_all.empty:
            return
        profiles = profiles_all.copy()
        structured = structured_all.copy()
        if cluster_label:
            target = _clean_text(cluster_label)
            profiles = profiles[profiles["cluster_label"].map(_clean_text) == target].copy()
            structured = structured[structured["cluster_label"].map(_clean_text) == target].copy()
        if profiles.empty:
            return

        cached_index = {}
        if not cached_ai.empty:
            cached_index = {
                (_clean_text(row.get("cluster_label")), _clean_text(row.get("ente"))): row
                for _, row in cached_ai.iterrows()
            }

        ai_rows: List[Dict[str, Any]] = []
        pending_rows: List[Dict[str, Any]] = []
        pending_meta: Dict[tuple[str, str], Dict[str, str]] = {}
        for _, row in profiles.iterrows():
            row_dict = row.to_dict()
            evidence_text = self._build_interest_evidence_text(row_dict)
            evidence_hash = hashlib.md5(evidence_text.encode("utf-8", errors="ignore")).hexdigest()
            cache_key = (_clean_text(row.get("cluster_label")), _clean_text(row.get("ente")))
            cached_row = cached_index.get(cache_key)
            if cached_row is not None and _clean_text(cached_row.get("evidence_hash")) == evidence_hash and _clean_text(cached_row.get("prompt_version")) == str(AI_INTENT_PROMPT_VERSION):
                ai_rows.append({col: cached_row.get(col) for col in cached_ai.columns})
                continue
            pending_rows.append(row_dict)
            pending_meta[cache_key] = {
                "evidence_hash": evidence_hash,
                "model_name": llm_client.llm.__class__.__name__ if llm_client is not None and hasattr(llm_client, "llm") else "heuristic",
            }

        inferred_batch = self._infer_ai_intent_batch(llm_client, pending_rows)
        for row_dict in pending_rows:
            cache_key = (_clean_text(row_dict.get("cluster_label")), _clean_text(row_dict.get("ente")))
            inferred = inferred_batch.get(cache_key, self._heuristic_intent_analysis(self._build_interest_evidence_text(row_dict)))
            meta = pending_meta[cache_key]
            ai_rows.append(
                {
                    "cluster_label": cache_key[0],
                    "ente": cache_key[1],
                    "intent_score_ai": inferred["intent_score_ai"],
                    "intent_label_ai": inferred["intent_label_ai"],
                    "intent_rationale_ai": inferred["intent_rationale_ai"],
                    "signals_positive": inferred["signals_positive"],
                    "signals_caution": inferred["signals_caution"],
                    "source_excerpt": inferred["source_excerpt"],
                    "evidence_hash": meta["evidence_hash"],
                    "prompt_version": str(AI_INTENT_PROMPT_VERSION),
                    "model_name": meta["model_name"],
                }
            )

        ai_df = pd.DataFrame(ai_rows)
        ai_columns = ["cluster_label", "ente", "intent_score_ai", "intent_label_ai", "intent_rationale_ai", "signals_positive", "signals_caution", "source_excerpt", "evidence_hash", "prompt_version", "model_name"]
        if ai_df.empty:
            ai_df = pd.DataFrame(columns=ai_columns)
        if not cached_ai.empty and cluster_label:
            cached_ai = cached_ai[cached_ai["cluster_label"].map(_clean_text) != _clean_text(cluster_label)].copy()
            ai_df = pd.concat([cached_ai, ai_df], ignore_index=True, sort=False)
        ai_df = ai_df.fillna("")

        current_final = structured.merge(ai_df, on=["cluster_label", "ente"], how="left")
        if current_final.empty:
            return
        current_final["intent_score_ai"] = pd.to_numeric(current_final["intent_score_ai"], errors="coerce").fillna(0)
        current_final["interest_score"] = pd.to_numeric(current_final["interest_score"], errors="coerce").fillna(0)
        current_final["interest_score_final"] = ((current_final["interest_score"] * 0.7) + (current_final["intent_score_ai"] * 0.3)).round(1)
        current_final["interest_level_final"] = current_final["interest_score_final"].map(self._compute_final_interest_level)
        current_final["interest_rationale_final"] = current_final.apply(
            lambda row: _clean_text(
                f"Strutturato: {row.get('rationale', '')}; AI intenzione: {row.get('intent_rationale_ai', '')}; TRL max: {int(float(row.get('max_trl', 0) or 0)) if _clean_text(row.get('max_trl')) else 0}"
            )[:420],
            axis=1,
        )

        final_df = current_final
        if not cached_final.empty and cluster_label:
            cached_final = cached_final[cached_final["cluster_label"].map(_clean_text) != _clean_text(cluster_label)].copy()
            final_df = pd.concat([cached_final, current_final], ignore_index=True, sort=False)

        with sqlite3.connect(self.sqlite_path) as conn:
            ai_df.to_sql("subject_cluster_intent_ai", conn, if_exists="replace", index=False)
            final_df.to_sql("subject_cluster_interest_final", conn, if_exists="replace", index=False)

    def generate_similarity_report(self, cluster_label: Optional[str]) -> str:
        """Generate the similarity report."""
        # COMMENTO: Genera similarity report.
        technologies = self.get_cluster_technologies(cluster_label)
        profiles = self._filter_profiles(technology=technologies)
        if profiles.empty:
            return "Nessun dato disponibile per il cluster tecnologico selezionato."

        priority_terms = self._explode_pipe_column(profiles, "priority_topics")
        priority_table = priority_terms.groupby("value").size().sort_values(ascending=False).head(10) if not priority_terms.empty else pd.Series(dtype=int)
        technology_table = profiles.groupby("tecnologia").agg(soggetti=("ente", "nunique"), record=("tecnologia", "count")).sort_values(["soggetti", "record"], ascending=False).head(12).reset_index()
        samples = self._collect_text_samples(profiles, "priority_notes", limit=6)

        lines = [
            f"## Priorita e aree progettuali convergenti per `{cluster_label or 'cluster selezionato'}`",
            f"- Tecnologie associate: {', '.join(technologies)}",
            f"- Soggetti con evidenze: {profiles['ente'].nunique()}",
            "",
            "### Priorita ricorrenti",
        ]
        if not priority_table.empty:
            for topic, count in priority_table.items():
                lines.append(f"- {topic}: {int(count)} ricorrenze")
        else:
            lines.append("- Le priorita non sono codificate per topic, ma presenti nelle note testuali.")
        lines.extend(["", "### Tecnologie concrete con piu evidenze"])
        for _, row in technology_table.iterrows():
            lines.append(f"- {row['tecnologia']}: {int(row['soggetti'])} soggetti, {int(row['record'])} record")
        if samples:
            lines.extend(["", "### Estratti sintetici dalle priorita dichiarate"])
            for sample in samples:
                lines.append(f"- {sample}")
        return "\n".join(lines)

    def generate_collaboration_report(self, cluster_label: Optional[str]) -> str:
        """Generate the collaboration report."""
        # COMMENTO: Genera collaboration report.
        technologies = self.get_cluster_technologies(cluster_label)
        profiles = self._filter_profiles(technology=technologies)
        if profiles.empty:
            return "Nessun dato disponibile per il cluster tecnologico selezionato."

        collab = self._explode_pipe_column(profiles, "collaboration_areas")
        collab_table = collab.groupby("value").size().sort_values(ascending=False).head(10) if not collab.empty else pd.Series(dtype=int)
        subject_table = profiles.groupby("ente").agg(priorita=("priority_count", "sum"), risultati=("expected_result_count", "sum"), collaborazioni=("collaboration_count", "sum"), focus=("priority_topics", lambda s: _join_unique(s))).sort_values(["collaborazioni", "risultati", "priorita"], ascending=False).reset_index()
        snippets = self._get_strategy_snippets(cluster_label, technologies, limit=4)

        lines = [
            f"## Potenziali collaborazioni con FRT per `{cluster_label or 'cluster selezionato'}`",
            f"- Tecnologie associate: {', '.join(technologies)}",
            "",
            "### Aree di collaborazione dichiarate nei questionari",
        ]
        if not collab_table.empty:
            for area, count in collab_table.items():
                lines.append(f"- {area}: {int(count)} occorrenze")
        else:
            lines.append("- Nessuna area codificata direttamente; il razionale resta nelle note progettuali.")
        lines.extend(["", "### Soggetti con maggiore attivabilita collaborativa"])
        for _, row in subject_table.head(10).iterrows():
            lines.append(f"- {row['ente']}: collaborazioni={int(float(row['collaborazioni'] or 0))}, risultati attesi={int(float(row['risultati'] or 0))}, focus={_clean_text(row['focus']) or 'non codificato'}")
        if snippets:
            lines.extend(["", "### Allineamento con documenti strategici FRT"])
            for snippet in snippets:
                lines.append(f"- {snippet}")
        return "\n".join(lines)

    def generate_cluster_competence_report(self, cluster_label: Optional[str]) -> str:
        """Generate the cluster competence report."""
        # COMMENTO: Genera cluster competence report.
        technologies = self.get_cluster_technologies(cluster_label)
        profiles = self._filter_profiles(technology=technologies)
        if profiles.empty:
            return "Nessun dato disponibile per il cluster tecnologico selezionato."
        catalog = self._infer_competence_catalog(gdl=None, technology=technologies, profiles=profiles)
        lines = [
            f"## Competenze necessarie per `{cluster_label or 'cluster selezionato'}`",
            f"- Tecnologie associate: {', '.join(technologies)}",
            "_Riferimenti EU usati nel backend: ESCO per skills/occupazioni europee e e-CF per competenze digitali e di project execution._",
            "",
            "| Area | Competenza | Riferimento EU | Livello richiesto (1-5) |",
            "|---|---|---|---|",
        ]
        for item in catalog:
            lines.append(f"| {item['area']} | {item['skill']} | {item['eu_reference']} | {item['required_level']} |")
        return "\n".join(lines)

    def generate_cluster_competence_table(self, cluster_label: Optional[str]) -> str:
        """Generate the cluster competence table."""
        # COMMENTO: Genera cluster competence table.
        technologies = self.get_cluster_technologies(cluster_label)
        profiles = self._filter_profiles(technology=technologies)
        if profiles.empty:
            return "Nessun dato disponibile per il cluster tecnologico selezionato."
        catalog = self._infer_competence_catalog(gdl=None, technology=technologies, profiles=profiles)
        frame = self._build_subject_competence_frame(profiles, catalog)
        lines = [
            f"## Tabella unica competenze per `{cluster_label or 'cluster selezionato'}`",
            "| Soggetto | Area di competenza | Livello di competenza | Razionale del livello |",
            "|---|---|---|---|",
        ]
        for _, row in frame.iterrows():
            lines.append(f"| {row['subject']} | {row['area']} | {row['level']} | {row['rationale']} |")
        return "\n".join(lines)

    def generate_investment_interest_report(self, cluster_label: Optional[str]) -> str:
        """Generate the investment interest report."""
        # COMMENTO: Genera investment interest report.
        technologies = self.get_cluster_technologies(cluster_label)
        profiles = self._filter_profiles(technology=technologies)
        if profiles.empty:
            return "Nessun dato disponibile per il cluster tecnologico selezionato."

        lines = [
            f"## Livello di interesse dei soggetti su `{cluster_label or 'cluster selezionato'}`",
            "_Indice espresso su scala 1-10. Il TRL viene riportato solo come segnale di maturita progettuale e non entra direttamente nel punteggio di interesse._",
        ]
        grouped = profiles.groupby("ente", dropna=False).agg(
            email_count=("email", lambda s: len({v for v in map(_clean_text, s) if v})),
            technologies=("tecnologia", lambda s: _join_unique(s)),
            priority_topics=("priority_topics", lambda s: _join_unique(s)),
            priority_notes=("priority_notes", lambda s: _join_unique(s, sep="\n\n")),
            expected_results=("expected_results", lambda s: _join_unique(s, sep="\n\n")),
            target_trl=("target_trl", lambda s: _join_unique(s)),
            collaboration_areas=("collaboration_areas", lambda s: _join_unique(s)),
            collaboration_actions=("collaboration_actions", lambda s: _join_unique(s, sep="\n\n")),
            priority_count=("priority_count", lambda s: sum(float(v or 0) for v in s)),
            expected_result_count=("expected_result_count", lambda s: sum(float(v or 0) for v in s)),
            collaboration_count=("collaboration_count", lambda s: sum(float(v or 0) for v in s)),
        ).reset_index()

        scored = []
        for _, row in grouped.iterrows():
            metrics = self._compute_interest_metrics(row.to_dict())
            rationale_text = metrics["rationale"] or (_clean_text(row.get("priority_notes")) or _clean_text(row.get("expected_results")))
            scored.append((metrics["interest_score"], _clean_text(row.get("ente")), metrics["interest_level"], metrics["max_trl"], rationale_text[:260]))
        for score, subject, level, max_trl, rationale in sorted(scored, reverse=True):
            trl_suffix = f"; TRL max osservato={max_trl}" if max_trl else ""
            lines.append(f"- {subject}: **{level}** (indice={score:.1f}/10{trl_suffix}) - {rationale or 'evidenze distribuite'}")
        return "\n".join(lines)

    def generate_overlap_report(self, cluster_label: Optional[str]) -> str:
        """Generate the overlap report."""
        # COMMENTO: Genera overlap report.
        technologies = self.get_cluster_technologies(cluster_label)
        profiles = self._filter_profiles(technology=technologies)
        if profiles.empty:
            return "Nessun dato disponibile per il cluster tecnologico selezionato."

        subject_profiles = []
        for subject, subject_df in profiles.groupby('ente', dropna=False):
            evidence = ' '.join([
                _join_unique(subject_df.get('priority_notes', []), sep=' '),
                _join_unique(subject_df.get('expected_results', []), sep=' '),
                _join_unique(subject_df.get('collaboration_actions', []), sep=' '),
            ]).lower()
            tokens = {token for token in _tokenize(evidence) if len(token) > 3}
            trls = [_extract_trl_number(value) for value in subject_df['target_trl']]
            subject_profiles.append({'subject': _clean_text(subject), 'tokens': tokens, 'max_trl': max(trls or [0])})

        lines = [f"## Sovrapposizioni e complementarita tra soggetti per `{cluster_label or 'cluster selezionato'}`"]
        findings = 0
        for idx, left in enumerate(subject_profiles):
            for right in subject_profiles[idx + 1:]:
                union = left['tokens'] | right['tokens']
                if not union:
                    continue
                overlap = len(left['tokens'] & right['tokens']) / len(union)
                if overlap >= 0.15:
                    findings += 1
                    trl_gap = abs(left['max_trl'] - right['max_trl'])
                    complementarity = 'complementarita TRL' if trl_gap >= 2 else 'TRL simili'
                    lines.append(f"- {left['subject']} / {right['subject']}: overlap competenze={overlap:.2f}; {complementarity} ({left['max_trl']} vs {right['max_trl']})")
        if findings == 0:
            lines.append('- Non emergono sovrapposizioni forti o complementarita TRL marcate sui dati disponibili.')
        return "\n".join(lines)

    def analyze_schema(self) -> str:
        """Handle the analyze schema logic for this module."""
        # COMMENTO: Gestisce analyze schema.
        lines = ["Local questionnaire schema", "=" * 48]
        for sheet_name, df in self._get_sheets().items():
            lines.append(f"- {sheet_name}: {len(df)} rows, {len(df.columns)} columns")
            lines.append(f"  Columns: {', '.join(map(str, df.columns[:12]))}")
        return "\n".join(lines)

    def generate_metamodel_report(
        self,
        gdl: Any = None,
        technology: Any = None,
        subjects: Optional[List[str]] = None,
    ) -> str:
        """Generate the metamodel report."""
        # COMMENTO: Genera metamodel report.
        profiles = self._filter_profiles(gdl=gdl, technology=technology, subjects=subjects)
        if profiles.empty:
            return "Nessun dato disponibile per i filtri selezionati."

        subject_count = profiles["ente"].nunique()
        technology_count = profiles["tecnologia"].nunique()
        gdl_count = profiles["gdl"].nunique()
        priority_count = int(pd.to_numeric(profiles["priority_count"], errors="coerce").fillna(0).sum())
        expected_count = int(pd.to_numeric(profiles["expected_result_count"], errors="coerce").fillna(0).sum())
        collab_count = int(pd.to_numeric(profiles["collaboration_count"], errors="coerce").fillna(0).sum())

        top_tech = (
            profiles.groupby("tecnologia")
            .agg(soggetti=("ente", "nunique"), occorrenze=("tecnologia", "count"))
            .sort_values(["soggetti", "occorrenze"], ascending=False)
            .head(8)
            .reset_index()
        )
        top_collab = (
            self._explode_pipe_column(profiles, "collaboration_areas")
            .groupby("value")
            .size()
            .sort_values(ascending=False)
            .head(8)
        )
        trl_dist = (
            self._explode_pipe_column(profiles, "target_trl")
            .assign(trl_num=lambda df: df["value"].map(_extract_trl_number))
            .query("trl_num > 0")
            .groupby("trl_num")
            .size()
            .sort_index(ascending=False)
        )

        lines = [
            "## Report metamodello",
            f"- Filtri applicati: GDL=`{', '.join(_normalize_selection(gdl)) or 'tutti'}`, tecnologia=`{', '.join(_normalize_selection(technology)) or 'tutte'}`, soggetti=`{', '.join(subjects or ['tutti'])}`",
            f"- Soggetti coinvolti: **{subject_count}**",
            f"- GDL coperti: **{gdl_count}**",
            f"- Tecnologie osservate: **{technology_count}**",
            f"- Priorita di sviluppo rilevate: **{priority_count}**",
            f"- Iniziative / risultati attesi rilevati: **{expected_count}**",
            f"- Aree di collaborazione selezionate: **{collab_count}**",
            "",
            "### Lettura del metamodello",
            "Il dataset locale conferma il metamodello richiesto: per ogni soggetto e per ogni coppia GDL-tecnologia vengono raccolte priorita di sviluppo, risultati attesi con indicazione TRL e aree di collaborazione potenziale.",
            "L'insieme dei record consente quindi di leggere contemporaneamente domanda di innovazione, maturita tecnologica e disponibilita alla collaborazione all'interno dell'ecosistema Lazio.",
            "",
            "### Tecnologie piu ricorrenti",
        ]
        for _, row in top_tech.iterrows():
            lines.append(f"- {row['tecnologia']}: {int(row['soggetti'])} soggetti, {int(row['occorrenze'])} occorrenze")

        if not top_collab.empty:
            lines.extend(["", "### Aree di collaborazione piu citate"])
            for area, count in top_collab.items():
                lines.append(f"- {area}: {int(count)} occorrenze")

        if not trl_dist.empty:
            lines.extend(["", "### Distribuzione TRL osservata"])
            for trl, count in trl_dist.items():
                lines.append(f"- TRL {trl}: {int(count)} evidenze")

        sample_priorities = self._collect_text_samples(profiles, "priority_notes", limit=3)
        sample_results = self._collect_text_samples(profiles, "expected_results", limit=3)
        if sample_priorities:
            lines.extend(["", "### Esempi di priorita emerse"])
            for sample in sample_priorities:
                lines.append(f"- {sample}")
        if sample_results:
            lines.extend(["", "### Esempi di risultati attesi"])
            for sample in sample_results:
                lines.append(f"- {sample}")

        return "\n".join(lines)

    def generate_competence_report(
        self,
        gdl: Any,
        technology: Any,
        subjects: Optional[List[str]] = None,
    ) -> str:
        """Generate the competence report."""
        # COMMENTO: Genera competence report.
        selected_technologies = _normalize_selection(technology)
        if not selected_technologies:
            return "Seleziona una tecnologia di interesse dal dropdown per generare questo report."
        profiles = self._filter_profiles(gdl=gdl, technology=technology, subjects=subjects)
        if profiles.empty:
            return "Nessun dato disponibile per i filtri selezionati."

        catalog = self._infer_competence_catalog(gdl=gdl, technology=technology, profiles=profiles)
        lines = [
            f"## Competenze richieste per `{', '.join(selected_technologies)}`",
            f"- GDL di riferimento: `{', '.join(_normalize_selection(gdl)) or 'non selezionato'}`",
            f"- Soggetti analizzati: {profiles['ente'].nunique()}",
            "",
            "### Catalogo competenze tecnico-scientifiche",
            "_Riferimento: tassonomia ESCO / DigComp / e-CF in forma derivata e adattata al dominio tecnologico selezionato._",
            "",
            "| Area | Competenza | Riferimento EU | Livello richiesto (1-5) |",
            "|---|---|---|---|",
        ]
        for item in catalog:
            lines.append(
                f"| {item['area']} | {item['skill']} | {item['eu_reference']} | {item['required_level']} |"
            )

        lines.extend(
            [
                "",
                "### Mappatura competenze per soggetto",
                "| Soggetto | Area | Livello stimato (1-5) | Evidenze sintetiche |",
                "|---|---|---|---|",
            ]
        )
        for _, row in self._build_subject_competence_frame(profiles, catalog).iterrows():
            lines.append(
                f"| {row['subject']} | {row['area']} | {row['level']} | {row['rationale']} |"
            )

        return "\n".join(lines)

    def generate_subject_area_table(
        self,
        gdl: Any,
        technology: Any,
        subjects: Optional[List[str]] = None,
    ) -> str:
        """Generate the subject area table."""
        # COMMENTO: Genera subject area table.
        selected_technologies = _normalize_selection(technology)
        if not selected_technologies:
            return "Seleziona una tecnologia di interesse dal dropdown per generare questa tabella."
        profiles = self._filter_profiles(gdl=gdl, technology=technology, subjects=subjects)
        if profiles.empty:
            return "Nessun dato disponibile per i filtri selezionati."

        catalog = self._infer_competence_catalog(gdl=gdl, technology=technology, profiles=profiles)
        frame = self._build_subject_competence_frame(profiles, catalog)
        lines = [
            f"## Tabella unica soggetto-area-livello per `{', '.join(selected_technologies)}`",
            "| Soggetto | Area | Livello di competenza | Razionale |",
            "|---|---|---|---|",
        ]
        for _, row in frame.iterrows():
            lines.append(f"| {row['subject']} | {row['area']} | {row['level']} | {row['rationale']} |")
        return "\n".join(lines)

    def get_table_details(self, table_name: str) -> str:
        """Return the table details."""
        # COMMENTO: Restituisce table details.
        normalized = _slugify(table_name)
        for sheet_name, df in self._get_sheets().items():
            if _slugify(sheet_name) == normalized or sheet_name.lower() == table_name.lower():
                preview = df.head(5).fillna("").to_string(index=False)
                return (
                    f"Table Details: {sheet_name}\n"
                    f"{'=' * 60}\n\n"
                    f"Total Rows: {len(df):,}\n"
                    f"Total Columns: {len(df.columns)}\n\n"
                    f"Columns:\n- " + "\n- ".join(map(str, df.columns)) + "\n\n"
                    f"Sample Data (First 5 rows):\n{preview}"
                )
        return f"Table '{table_name}' not found in local workbook."

    def read_sql_data(self, query: Optional[str] = None, table_name: Optional[str] = None) -> str:
        """Read the sql data."""
        # COMMENTO: Legge sql data.
        conn = sqlite3.connect(self._ensure_sqlite())
        try:
            sql = query
            if table_name and not query:
                sql = f'SELECT * FROM "{_slugify(table_name)}" LIMIT 100'
            if not sql:
                tables = pd.read_sql("SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name", conn)
                return "Available local tables:\n\n" + tables.to_string(index=False)

            df = pd.read_sql(sql, conn)
            if df.empty:
                return "Query returned no results."
            output = [f"Query returned {len(df)} rows:\n"]
            if len(df) <= 10:
                output.append(df.fillna("").to_string(index=False))
            else:
                output.append("First 5 rows:\n" + df.head(5).fillna("").to_string(index=False))
                output.append("\nLast 5 rows:\n" + df.tail(5).fillna("").to_string(index=False))
                output.append("\nColumn info:\n" + df.dtypes.to_string())
            return "\n".join(output)
        except Exception as exc:
            return f"Local SQL error: {exc}"
        finally:
            conn.close()

    def read_sql_records(self, query: str, max_rows: int = 50) -> List[Dict[str, Any]]:
        """Execute a SQL query and return normalized row dictionaries for LLM-friendly use."""
        # COMMENTO: Restituisce record SQL strutturati.
        conn = sqlite3.connect(self._ensure_sqlite())
        try:
            df = pd.read_sql(query, conn)
            if df.empty:
                return []
            df = df.fillna("")
            records: List[Dict[str, Any]] = []
            for _, row in df.head(max_rows).iterrows():
                item: Dict[str, Any] = {}
                for key, value in row.to_dict().items():
                    if isinstance(value, (list, dict)):
                        item[str(key)] = value
                    else:
                        item[str(key)] = _clean_text(value)
                records.append(item)
            return records
        finally:
            conn.close()

    def get_catalog_rows(self, query_text: str = "", tipo: Optional[str] = None, limit: int = 50) -> List[Dict[str, Any]]:
        """Return the catalog rows."""
        # COMMENTO: Restituisce catalog rows.
        rows = list(self._get_catalog_rows())
        terms = _tokenize(query_text)
        tipo_lower = _clean_text(tipo).lower()

        def matches(row: Dict[str, Any]) -> bool:
            """Handle the matches logic for this module."""
            # COMMENTO: Gestisce matches.
            haystack = " ".join(
                [
                    _clean_text(row.get("Nome_file")),
                    _clean_text(row.get("Doc_Short_Descr")),
                    _clean_text(row.get("Doc_Long_Descr")),
                    _clean_text(row.get("Topic_prevalente")),
                    _clean_text(row.get("Area")),
                    _clean_text(row.get("Ente_emittente")),
                ]
            ).lower()
            if tipo_lower and tipo_lower not in _clean_text(row.get("Tipo_Documento")).lower():
                return False
            if not terms:
                return True
            return all(term in haystack for term in terms)

        filtered = [row for row in rows if matches(row)]
        return filtered[: max(1, int(limit or 50))]

    def semantic_search(self, query_text: str, filter_expression: Optional[str] = None, top_k: int = 10) -> List[Dict[str, Any]]:
        """Run semantic retrieval and return normalized results."""
        # COMMENTO: Esegue una ricerca semantica su search.
        chunks = self._get_doc_chunks()
        if not chunks:
            return []
        terms = set(_tokenize(query_text))
        filters = _parse_filter_expression(filter_expression)
        chunk_index = {chunk.id: chunk for chunk in chunks}

        def matches_filters(chunk: LocalChunk) -> bool:
            """Check whether the filters."""
            # COMMENTO: Gestisce matches filters.
            if not filters:
                return True
            values = {
                "document_name": chunk.document_name.lower(),
                "tipo": chunk.tipo.lower(),
                "area": chunk.area.lower(),
                "topic": chunk.topic.lower(),
                "ente": chunk.ente.lower(),
            }
            for field, allowed in filters.items():
                current = values.get(field, "")
                if current not in allowed:
                    return False
            return True

        query_lower = _clean_text(query_text).lower()
        persisted_hits = self._doc_index.search(
            index_name="qa_local_docs",
            signature=self._build_doc_signature(),
            query_text=query_text,
            top_k=max(top_k * 3, 18),
            predicate=lambda item: matches_filters(chunk_index.get(str(item.chunk_id), LocalChunk("", "", "", ""))),
        )
        scored: List[tuple[float, LocalChunk]] = []
        for vector_score, item in persisted_hits:
            chunk = chunk_index.get(str(item.chunk_id))
            if chunk is None:
                continue
            overlap = len(terms & chunk.token_set) if terms else 0
            title_text = " ".join([chunk.document_name, chunk.tipo, chunk.area, chunk.topic]).lower()
            title_bonus = sum(2 for token in terms if token in title_text)
            phrase_bonus = 3 if query_lower and query_lower in chunk.content.lower() else 0
            score = float(vector_score * 4.0) + overlap + title_bonus + phrase_bonus
            if score <= 0 and terms:
                continue
            scored.append((score, chunk))

        if not scored:
            # fallback: return first matching chunks for broad questions
            for chunk in chunks[: max(3, top_k)]:
                if matches_filters(chunk):
                    scored.append((0.1, chunk))

        scored.sort(key=lambda item: item[0], reverse=True)
        out: List[Dict[str, Any]] = []
        for rank, (score, chunk) in enumerate(scored[: max(1, top_k)], start=1):
            out.append(
                {
                    "content": chunk.content,
                    "document_name": chunk.document_name,
                    "source": chunk.source,
                    "id": chunk.id,
                    "tipo": chunk.tipo or None,
                    "area": chunk.area or None,
                    "topic": chunk.topic or None,
                    "relevance_score": round(score + (1.0 / rank), 4),
                }
            )
        return out

    def _get_sheets(self) -> Dict[str, pd.DataFrame]:
        """Return the sheets."""
        # COMMENTO: Restituisce sheets.
        if self._sheets is None:
            sheets: Dict[str, pd.DataFrame] = {}
            for workbook_path in self._candidate_workbooks():
                workbook = pd.ExcelFile(workbook_path)
                for sheet_name in workbook.sheet_names:
                    parsed = workbook.parse(sheet_name)
                    current = sheets.get(sheet_name)
                    if current is None or len(parsed) > len(current):
                        sheets[sheet_name] = parsed
            self._sheets = sheets
        return self._sheets

    def _get_questionnaire_profiles(self) -> pd.DataFrame:
        """Return the questionnaire profiles."""
        # COMMENTO: Restituisce questionnaire profiles.
        self._ensure_sqlite()
        with sqlite3.connect(self.sqlite_path) as conn:
            return pd.read_sql("SELECT * FROM questionnaire_profiles", conn)


    def _read_sql_table(self, table_name: str) -> pd.DataFrame:
        """Read the sql table."""
        # COMMENTO: Legge sql table.
        self._ensure_sqlite()
        with sqlite3.connect(self.sqlite_path) as conn:
            return pd.read_sql(f"SELECT * FROM {table_name}", conn)

    def _candidate_workbooks(self) -> List[Path]:
        """Handle the candidate workbooks logic for this module."""
        # COMMENTO: Gestisce candidate workbooks.
        if not self.docs_dir.exists():
            return []
        workbooks = []
        for path in sorted(self.docs_dir.glob('*.xlsx')):
            lower = path.name.lower()
            if 'sample_' in lower or 'tecnologie_raggruppate' in lower:
                continue
            workbooks.append(path)
        if self.excel_path.exists() and self.excel_path not in workbooks:
            workbooks.insert(0, self.excel_path)
        return workbooks

    def _source_files(self) -> List[Path]:
        """Handle the source files logic for this module."""
        # COMMENTO: Gestisce source files.
        files = self._candidate_workbooks()
        grouped = sorted(self.docs_dir.glob('*tecnologie_raggruppate*.xlsx'))
        files.extend(grouped)
        return [path for path in files if path.exists()]

    def _source_mtime(self) -> float:
        """Handle the source mtime logic for this module."""
        # COMMENTO: Gestisce source mtime.
        source_files = self._source_files()
        if not source_files:
            return 0.0
        return max(path.stat().st_mtime for path in source_files)

    def _filter_profiles(
        self,
        gdl: Any = None,
        technology: Any = None,
        subjects: Optional[List[str]] = None,
    ) -> pd.DataFrame:
        """Handle the filter profiles logic for this module."""
        # COMMENTO: Gestisce filter profiles.
        profiles = self._get_questionnaire_profiles()
        selected_gdls = {value for value in _normalize_selection(gdl)}
        selected_technologies = [value for value in _normalize_selection(technology)]
        if selected_gdls:
            profiles = profiles[profiles["gdl"].map(_clean_text).isin(selected_gdls)]
        if selected_technologies:
            profiles = profiles[profiles["tecnologia"].map(lambda value: self._technology_matches(value, selected_technologies))]
        if subjects:
            selected = {_clean_text(value) for value in subjects if _clean_text(value)}
            profiles = profiles[profiles["ente"].map(_clean_text).isin(selected)]
        return profiles.fillna("")

    def _explode_pipe_column(self, df: pd.DataFrame, column: str) -> pd.DataFrame:
        """Handle the explode pipe column logic for this module."""
        # COMMENTO: Gestisce explode pipe column.
        rows: List[Dict[str, Any]] = []
        if column not in df.columns:
            return pd.DataFrame(columns=["value"])
        for value in df[column].map(_clean_text):
            parts = [part.strip() for part in value.split("|") if part.strip()]
            for part in parts:
                rows.append({"value": part})
        return pd.DataFrame(rows)


    def _technology_matches(self, raw_value: Any, selected_technologies: List[str]) -> bool:
        """Handle the technology matches logic for this module."""
        # COMMENTO: Gestisce technology matches.
        candidate = _clean_text(raw_value).lower()
        if not candidate:
            return False
        candidate_tokens = {token for token in _tokenize(candidate) if len(token) > 3}
        for selected in selected_technologies:
            target = _clean_text(selected).lower()
            if not target:
                continue
            if target in candidate or candidate in target:
                return True
            target_tokens = {token for token in _tokenize(target) if len(token) > 3}
            if target_tokens and len(candidate_tokens & target_tokens) >= max(2, min(len(target_tokens), 3)):
                return True
        return False

    def _get_grouped_technologies_frame(self) -> pd.DataFrame:
        """Return the grouped technologies frame."""
        # COMMENTO: Restituisce grouped technologies frame.
        if self._grouped_tech_frame is not None:
            return self._grouped_tech_frame
        matches = sorted(self.docs_dir.glob('*tecnologie_raggruppate*.xlsx'))
        if not matches:
            self._grouped_tech_frame = pd.DataFrame(columns=['cluster_label', 'technology_label', 'description'])
            return self._grouped_tech_frame
        raw = pd.read_excel(matches[0]).fillna('')
        raw.columns = [_clean_text(col).lower() for col in raw.columns]
        cluster_col = next((col for col in raw.columns if 'cluster' in col), raw.columns[0])
        technology_col = next((col for col in raw.columns if 'tecnolog' in col and col != cluster_col), raw.columns[min(1, len(raw.columns)-1)])
        description_col = next((col for col in raw.columns if 'descr' in col), technology_col)
        self._grouped_tech_frame = pd.DataFrame(
            {
                'cluster_label': raw[cluster_col].map(_clean_text),
                'technology_label': raw[technology_col].map(_clean_text),
                'description': raw[description_col].map(_clean_text),
            }
        )
        self._grouped_tech_frame = self._grouped_tech_frame[self._grouped_tech_frame['cluster_label'] != ''].reset_index(drop=True)
        return self._grouped_tech_frame

    def _get_strategy_snippets(self, cluster_label: Optional[str], technologies: List[str], limit: int = 4) -> List[str]:
        """Return the strategy snippets."""
        # COMMENTO: Restituisce strategy snippets.
        query = ' '.join([_clean_text(cluster_label)] + technologies)
        snippets = []
        for item in self.semantic_search(query, top_k=max(limit, 6)):
            title = _clean_text(item.get('document_name'))
            content = _clean_text(item.get('content')).replace('\n', ' ')
            if title and content:
                snippets.append(f"{title}: {content[:240]}")
            if len(snippets) >= limit:
                break
        return snippets


    def _match_clusters_for_technology(self, technology_value: Any) -> List[str]:
        """Handle the match clusters for technology logic for this module."""
        # COMMENTO: Verifica la corrispondenza di clusters for technology.
        technology = _clean_text(technology_value)
        if not technology:
            return []
        grouped = self._get_grouped_technologies_frame()
        if grouped.empty:
            return []
        matches = []
        for _, row in grouped.iterrows():
            if self._technology_matches(technology, [_clean_text(row.get('technology_label'))]):
                matches.append(_clean_text(row.get('cluster_label')))
        return _dedupe_labels(matches)

    def _collect_text_samples(self, df: pd.DataFrame, column: str, limit: int = 3) -> List[str]:
        """Handle the collect text samples logic for this module."""
        # COMMENTO: Raccoglie text samples.
        samples: List[str] = []
        if column not in df.columns:
            return samples
        for value in df[column].map(_clean_text):
            if value and value not in samples:
                samples.append(value.replace("\n", " ")[:280])
            if len(samples) >= limit:
                break
        return samples

    def _infer_competence_catalog(
        self,
        gdl: Any,
        technology: Any,
        profiles: pd.DataFrame,
    ) -> List[Dict[str, Any]]:
        """Handle the infer competence catalog logic for this module."""
        # COMMENTO: Determina competence catalog.
        gdl_text = " ".join(_normalize_selection(gdl))
        technology_text = " ".join(_normalize_selection(technology))
        tech_text = " ".join(
            [
                gdl_text,
                technology_text,
                _join_unique(profiles.get("priority_notes", []), sep=" "),
                _join_unique(profiles.get("expected_results", []), sep=" "),
            ]
        ).lower()
        domain_text = " ".join([gdl_text, technology_text]).lower()
        items = [
            {
                "area": "Analisi di dominio e requisiti",
                "skill": "Definizione requisiti, casi d'uso e bisogni applicativi",
                "eu_reference": "ESCO / e-CF A.5 Architecture Design",
                "required_level": 4,
                "keywords": ["requisit", "bisog", "analisi", "progett", "use case", "dominio"],
            },
            {
                "area": "Ricerca sperimentale e validazione",
                "skill": "Disegno sperimentale, proof-of-concept, validazione e test",
                "eu_reference": "ESCO Research & Development",
                "required_level": 4,
                "keywords": ["laboratorio", "valid", "prototip", "proof", "speriment", "test"],
            },
            {
                "area": "Trasferimento tecnologico",
                "skill": "Industrializzazione, scale-up, time-to-market e partnership",
                "eu_reference": "ESCO Innovation Management",
                "required_level": 4,
                "keywords": ["mercato", "industrial", "scale", "partnership", "trasfer", "adozione"],
            },
            {
                "area": "Project e innovation management",
                "skill": "Governance di programma, KPI, portfolio e coordinamento multi-attore",
                "eu_reference": "e-CF E.2 Project and Portfolio Management",
                "required_level": 3,
                "keywords": ["kpi", "programma", "progetto", "governance", "coordin", "roadmap"],
            },
            {
                "area": "Regolatorio, IP e compliance",
                "skill": "Normativa, proprieta intellettuale, compliance e standard",
                "eu_reference": "ESCO Regulatory Affairs / IP Management",
                "required_level": 3,
                "keywords": ["regol", "norm", "ip", "brevet", "compliance", "certific"],
            },
        ]
        domain_items = [
            {
                "area": "AI, data e software",
                "skill": "Machine learning, analisi dati, software engineering e integrazione applicativa",
                "eu_reference": "ESCO Artificial Intelligence / Data Science",
                "required_level": 4,
                "keywords": ["intelligenza artificiale", "ai", "data", "algorit", "software", "digit"],
            },
            {
                "area": "Biotech e life sciences",
                "skill": "Biotecnologie, omiche, biomarcatori, biofabbricazione e tecnologie medicali",
                "eu_reference": "ESCO Biotechnology / Biomedical Engineering",
                "required_level": 4,
                "keywords": ["bio", "farmaco", "gen", "rna", "cell", "diagnost", "medic", "biotech"],
            },
            {
                "area": "Energia, materiali e sostenibilita",
                "skill": "Sistemi energetici, materiali avanzati, clean tech e circular economy",
                "eu_reference": "ESCO Energy Engineering / Green Skills",
                "required_level": 4,
                "keywords": ["energia", "batter", "idrogen", "eolic", "rifiut", "material", "ricicl", "sostenib"],
            },
            {
                "area": "Sistemi cyber-fisici e sensoristica",
                "skill": "Sensoristica, embedded systems, digital twin e sistemi cyber-fisici",
                "eu_reference": "ESCO Embedded Systems / IoT",
                "required_level": 4,
                "keywords": ["sensor", "digital twin", "radar", "embedded", "cyber", "iot", "robot"],
            },
        ]
        selected = list(items)
        matched_domains = []
        for item in domain_items:
            if any(_matches_keyword(domain_text, keyword) for keyword in item["keywords"]):
                matched_domains.append(item)
        if not matched_domains:
            if any(_matches_keyword(domain_text, keyword) for keyword in ["ai", "digit", "data", "software"]):
                matched_domains.append(domain_items[0])
            elif any(_matches_keyword(domain_text, keyword) for keyword in ["bio", "farmaco", "medic", "genom", "rna", "cell"]):
                matched_domains.append(domain_items[1])
            elif any(_matches_keyword(domain_text, keyword) for keyword in ["energia", "material", "batter", "idrogen", "rifiut"]):
                matched_domains.append(domain_items[2])
            elif any(_matches_keyword(domain_text, keyword) for keyword in ["radar", "sensor", "twin", "embedded", "robot", "cyber", "aerospazio"]):
                matched_domains.append(domain_items[3])
        selected.extend(matched_domains or [domain_items[0]])

        unique: List[Dict[str, Any]] = []
        seen = set()
        for item in selected:
            if item["area"] not in seen:
                seen.add(item["area"])
                unique.append({k: v for k, v in item.items() if k != "keywords"})
        return unique

    def _build_subject_competence_frame(self, profiles: pd.DataFrame, catalog: List[Dict[str, Any]]) -> pd.DataFrame:
        """Build the subject competence frame."""
        # COMMENTO: Costruisce subject competence frame.
        records: List[Dict[str, Any]] = []
        for subject, subject_df in profiles.groupby("ente", dropna=False):
            trl_values = []
            for raw_trl in subject_df.get("target_trl", []):
                for part in [segment.strip() for segment in _clean_text(raw_trl).split("|") if segment.strip()]:
                    if _extract_trl_number(part):
                        trl_values.append(part)

            evidence_blob = " ".join(
                [
                    _join_unique(subject_df.get("priority_notes", []), sep=" "),
                    _join_unique(subject_df.get("expected_results", []), sep=" "),
                    _join_unique(subject_df.get("collaboration_actions", []), sep=" "),
                    _join_unique(subject_df.get("priority_topics", []), sep=" "),
                ]
            ).lower()
            evidence_tokens = set(_tokenize(evidence_blob))
            project_bits = self._collect_text_samples(subject_df, "priority_notes", limit=2)
            outcome_bits = self._collect_text_samples(subject_df, "expected_results", limit=1)
            rationale_bits = project_bits + outcome_bits
            priority_count = float(pd.to_numeric(subject_df.get("priority_count"), errors="coerce").fillna(0).sum())
            expected_count = float(pd.to_numeric(subject_df.get("expected_result_count"), errors="coerce").fillna(0).sum())
            collaboration_count = float(pd.to_numeric(subject_df.get("collaboration_count"), errors="coerce").fillna(0).sum())

            for item in catalog:
                area_tokens = set(_tokenize(f"{item['area']} {item['skill']}"))
                token_hits = len(area_tokens & evidence_tokens)
                level = 1
                if token_hits >= 3:
                    level += 2
                elif token_hits >= 1:
                    level += 1
                if priority_count + expected_count >= 2:
                    level += 1
                if collaboration_count >= 1 or len(subject_df) >= 2:
                    level += 1
                level = min(5, level)

                rationale = []
                if token_hits:
                    rationale.append(f"coerenza lessicale con priorita o progetti: {token_hits} segnali")
                if priority_count or expected_count:
                    rationale.append(f"evidenze progettuali: priorita={int(priority_count)}, risultati attesi={int(expected_count)}")
                if collaboration_count:
                    rationale.append(f"collaborazione dichiarata: {int(collaboration_count)} evidenze")
                if trl_values:
                    rationale.append(f"TRL osservati: {', '.join(trl_values[:2])}")
                if rationale_bits:
                    rationale.append("Evidenze: " + " | ".join(rationale_bits)[:260])

                records.append(
                    {
                        "subject": _clean_text(subject),
                        "area": item["area"],
                        "level": level,
                        "rationale": _clean_text(" ; ".join(rationale))[:320],
                    }
                )
        frame = pd.DataFrame(records)
        if frame.empty:
            return pd.DataFrame(columns=["subject", "area", "level", "rationale"])
        return frame.sort_values(["subject", "level", "area"], ascending=[True, False, True]).reset_index(drop=True)

    def _ensure_sqlite(self) -> Path:
        """Handle the ensure sqlite logic for this module."""
        # COMMENTO: Garantisce sqlite.
        source_mtime = self._source_mtime()
        if self.sqlite_path.exists() and self.sqlite_path.stat().st_mtime >= source_mtime:
            try:
                with sqlite3.connect(self.sqlite_path) as conn:
                    existing = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
                required = {"questionnaire_profiles", "questionnaire_fact", "technology_landscape", "entity_landscape", "raw_questionnaire_responses", "technology_cluster_bridge", "cluster_landscape", "cluster_subject_profiles", "subject_cluster_interest"}
                if required.issubset(existing):
                    return self.sqlite_path
            except Exception:
                pass

        if self.sqlite_path.exists():
            self.sqlite_path.unlink()
        conn = sqlite3.connect(self.sqlite_path)
        try:
            sheets = self._get_sheets()
            for sheet_name, df in sheets.items():
                cleaned = _sanitize_dataframe_columns(df)
                if len(cleaned.columns) == 0:
                    continue
                for col in cleaned.columns:
                    cleaned[col] = cleaned[col].map(_clean_text)
                cleaned.to_sql(_slugify(sheet_name), conn, if_exists="replace", index=False)

            curated = self._build_curated_tables()
            for table_name, df in curated.items():
                df.to_sql(table_name, conn, if_exists="replace", index=False)
        finally:
            conn.close()
        return self.sqlite_path

    def _build_curated_tables(self) -> Dict[str, pd.DataFrame]:
        """Build the curated tables."""
        # COMMENTO: Costruisce curated tables.
        sheets = self._get_sheets()

        priority = sheets.get("priorita_tecnologiche", pd.DataFrame()).copy()
        expected = sheets.get("risultati_attesi", pd.DataFrame()).copy()
        collab = sheets.get("aree_collaborazione", sheets.get("aree_collab", pd.DataFrame())).copy()
        responses = sheets.get("Tabellone", sheets.get("RisposteRicerca", pd.DataFrame())).copy()
        grouped = self._get_grouped_technologies_frame().copy()

        if not priority.empty:
            priority["risposta_clean"] = priority["risposta"].map(_clean_text)
        if not expected.empty:
            expected["risposta_clean"] = expected["risposta"].map(_clean_text)
            expected["trl_clean"] = expected["trl"].map(_clean_text)
        if not collab.empty:
            collab["risposta_clean"] = collab["risposta"].map(_clean_text)
            collab["selected_flag"] = collab["stato registrazione"].map(lambda x: "1" if "selezionato" in _clean_text(x).lower() else "0")

        profiles: List[Dict[str, Any]] = []
        if not priority.empty:
            group_cols = ["ente", "email", "gdl", "tecnologia"]
            priority_grouped = priority.groupby(group_cols, dropna=False).agg(
                priority_topics=("topic", lambda s: _join_unique(s)),
                priority_notes=("risposta_clean", lambda s: _join_unique(s, sep="\n\n")),
                priority_count=("cd priorita", "count"),
            ).reset_index()

            if not expected.empty:
                expected_grouped = expected.groupby(group_cols, dropna=False).agg(
                    target_trl=("trl_clean", lambda s: _join_unique(s)),
                    expected_results=("risposta_clean", lambda s: _join_unique(s, sep="\n\n")),
                    expected_result_count=("cd risultati", "count"),
                ).reset_index()
                priority_grouped = priority_grouped.merge(expected_grouped, on=group_cols, how="outer")

            if not collab.empty:
                collab_selected = collab[collab["selected_flag"] == "1"].copy()
                collab_grouped = collab_selected.groupby(group_cols, dropna=False).agg(
                    collaboration_areas=("area collaborazione", lambda s: _join_unique(s)),
                    collaboration_actions=("risposta_clean", lambda s: _join_unique(s, sep="\n\n")),
                    collaboration_count=("cd areeColl", "count"),
                ).reset_index()
                priority_grouped = priority_grouped.merge(collab_grouped, on=group_cols, how="outer")

            priority_grouped = priority_grouped.fillna("")
            for _, row in priority_grouped.iterrows():
                profiles.append({col: _clean_text(row.get(col)) for col in priority_grouped.columns})

        profiles_df = pd.DataFrame(
            profiles,
            columns=[
                "ente",
                "email",
                "gdl",
                "tecnologia",
                "priority_topics",
                "priority_notes",
                "priority_count",
                "target_trl",
                "expected_results",
                "expected_result_count",
                "collaboration_areas",
                "collaboration_actions",
                "collaboration_count",
            ],
        )

        technology_landscape = pd.DataFrame(
            columns=["gdl", "tecnologia", "entities", "entity_count", "contributor_count", "priority_topics", "target_trl", "collaboration_areas"]
        )
        if not profiles_df.empty:
            technology_landscape = profiles_df.groupby(["gdl", "tecnologia"], dropna=False).agg(
                entities=("ente", lambda s: _join_unique(s)),
                entity_count=("ente", lambda s: len({v for v in map(_clean_text, s) if v})),
                contributor_count=("email", lambda s: len({v for v in map(_clean_text, s) if v})),
                priority_topics=("priority_topics", lambda s: _join_unique(s)),
                target_trl=("target_trl", lambda s: _join_unique(s)),
                collaboration_areas=("collaboration_areas", lambda s: _join_unique(s)),
            ).reset_index()

        entity_landscape = pd.DataFrame(
            columns=["ente", "gdls", "technologies", "capability_signals", "expected_outcomes", "collaboration_signals", "contributor_count"]
        )
        if not profiles_df.empty:
            entity_landscape = profiles_df.groupby(["ente"], dropna=False).agg(
                gdls=("gdl", lambda s: _join_unique(s)),
                technologies=("tecnologia", lambda s: _join_unique(s)),
                capability_signals=("priority_notes", lambda s: _join_unique(s, sep="\n\n")),
                expected_outcomes=("expected_results", lambda s: _join_unique(s, sep="\n\n")),
                collaboration_signals=("collaboration_actions", lambda s: _join_unique(s, sep="\n\n")),
                contributor_count=("email", lambda s: len({v for v in map(_clean_text, s) if v})),
            ).reset_index()

        if responses.empty:
            raw_frames = []
            if not priority.empty:
                raw_frames.append(priority.assign(response_type="priority", trl="", area_collaborazione="", stato_registrazione=""))
            if not expected.empty:
                raw_frames.append(expected.assign(response_type="expected", topic="", area_collaborazione="", stato_registrazione=""))
            if not collab.empty:
                raw_frames.append(collab.assign(response_type="collaboration", topic="", trl=""))
            responses = pd.concat(raw_frames, ignore_index=True, sort=False) if raw_frames else pd.DataFrame()

        cleaned_responses = pd.DataFrame(columns=["ente", "email", "gdl", "tecnologia", "risposta", "topic", "trl", "area collaborazione", "stato registrazione", "response_type"])
        if not responses.empty:
            cleaned_responses = responses.copy()
            for col in cleaned_responses.columns:
                cleaned_responses[col] = cleaned_responses[col].map(_clean_text)

        technology_cluster_bridge = pd.DataFrame(columns=["cluster_label", "technology_label", "description"])
        if not grouped.empty:
            technology_cluster_bridge = grouped.rename(columns={"description": "description"}).copy()

        if not profiles_df.empty:
            profiles_df["cluster_label"] = profiles_df["tecnologia"].map(lambda value: _join_unique(self._match_clusters_for_technology(value), sep=" | "))
        else:
            profiles_df["cluster_label"] = []

        questionnaire_fact = profiles_df.copy()

        cluster_landscape = pd.DataFrame(columns=["cluster_label", "technologies", "subjects", "subject_count", "record_count", "priority_topics", "target_trl", "collaboration_areas"])
        cluster_subject_profiles = pd.DataFrame(columns=["cluster_label", "ente", "email_count", "technologies", "priority_topics", "priority_notes", "expected_results", "target_trl", "collaboration_areas", "collaboration_actions", "priority_count", "expected_result_count", "collaboration_count"])
        subject_cluster_interest = pd.DataFrame(columns=["cluster_label", "ente", "interest_score", "interest_level", "priority_count", "expected_result_count", "collaboration_count", "max_trl", "rationale"])

        fact_rows: List[Dict[str, Any]] = []
        if not questionnaire_fact.empty:
            for _, row in questionnaire_fact.iterrows():
                clusters = [value for value in _clean_text(row.get("cluster_label")).split("|") if _clean_text(value)] or ["Non classificato"]
                for cluster in clusters:
                    item = row.to_dict()
                    item["cluster_label"] = _clean_text(cluster)
                    fact_rows.append(item)
        fact_df = pd.DataFrame(fact_rows) if fact_rows else questionnaire_fact.copy()

        if not fact_df.empty:
            cluster_landscape = fact_df.groupby(["cluster_label"], dropna=False).agg(
                technologies=("tecnologia", lambda s: _join_unique(s)),
                subjects=("ente", lambda s: _join_unique(s)),
                subject_count=("ente", lambda s: len({v for v in map(_clean_text, s) if v})),
                record_count=("tecnologia", "count"),
                priority_topics=("priority_topics", lambda s: _join_unique(s)),
                target_trl=("target_trl", lambda s: _join_unique(s)),
                collaboration_areas=("collaboration_areas", lambda s: _join_unique(s)),
            ).reset_index()
            cluster_subject_profiles = fact_df.groupby(["cluster_label", "ente"], dropna=False).agg(
                email_count=("email", lambda s: len({v for v in map(_clean_text, s) if v})),
                technologies=("tecnologia", lambda s: _join_unique(s)),
                priority_topics=("priority_topics", lambda s: _join_unique(s)),
                priority_notes=("priority_notes", lambda s: _join_unique(s, sep="\n\n")),
                expected_results=("expected_results", lambda s: _join_unique(s, sep="\n\n")),
                target_trl=("target_trl", lambda s: _join_unique(s)),
                collaboration_areas=("collaboration_areas", lambda s: _join_unique(s)),
                collaboration_actions=("collaboration_actions", lambda s: _join_unique(s, sep="\n\n")),
                priority_count=("priority_count", lambda s: sum(float(v or 0) for v in s)),
                expected_result_count=("expected_result_count", lambda s: sum(float(v or 0) for v in s)),
                collaboration_count=("collaboration_count", lambda s: sum(float(v or 0) for v in s)),
            ).reset_index()
            interest_rows = []
            for _, row in cluster_subject_profiles.iterrows():
                metrics = self._compute_interest_metrics(row.to_dict())
                fallback_rationale = _clean_text(row.get("priority_notes")) or _clean_text(row.get("expected_results")) or _clean_text(row.get("collaboration_actions"))
                interest_rows.append(
                    {
                        "cluster_label": _clean_text(row.get("cluster_label")),
                        "ente": _clean_text(row.get("ente")),
                        "interest_score": metrics["interest_score"],
                        "interest_level": metrics["interest_level"],
                        "priority_count": row.get("priority_count", 0),
                        "expected_result_count": row.get("expected_result_count", 0),
                        "collaboration_count": row.get("collaboration_count", 0),
                        "max_trl": metrics["max_trl"],
                        "rationale": (metrics["rationale"] or fallback_rationale)[:320],
                    }
                )
            subject_cluster_interest = pd.DataFrame(interest_rows)

        return {
            "questionnaire_profiles": profiles_df,
            "questionnaire_fact": fact_df,
            "technology_landscape": technology_landscape,
            "entity_landscape": entity_landscape,
            "technology_cluster_bridge": technology_cluster_bridge,
            "cluster_landscape": cluster_landscape,
            "cluster_subject_profiles": cluster_subject_profiles,
            "subject_cluster_interest": subject_cluster_interest,
            "subject_cluster_intent_ai": pd.DataFrame(columns=["cluster_label", "ente", "intent_score_ai", "intent_label_ai", "intent_rationale_ai", "signals_positive", "signals_caution", "source_excerpt", "evidence_hash", "prompt_version", "model_name"]),
            "subject_cluster_interest_final": pd.DataFrame(columns=["cluster_label", "ente", "interest_score", "interest_level", "priority_count", "expected_result_count", "collaboration_count", "max_trl", "rationale", "intent_score_ai", "intent_label_ai", "intent_rationale_ai", "signals_positive", "signals_caution", "source_excerpt", "evidence_hash", "prompt_version", "model_name", "interest_score_final", "interest_level_final", "interest_rationale_final"]),
            "raw_questionnaire_responses": cleaned_responses,
        }

    def _get_catalog_rows(self) -> List[Dict[str, Any]]:
        """Return the catalog rows."""
        # COMMENTO: Restituisce catalog rows.
        if self._catalog_rows is not None:
            return self._catalog_rows

        catalog = self._get_sheets().get("Document_Library_1", self._get_sheets().get("DocLibrary", pd.DataFrame())).copy()
        if catalog.empty:
            self._catalog_rows = []
            return self._catalog_rows

        rows: List[Dict[str, Any]] = []
        for _, row in catalog.iterrows():
            item = {col: _clean_text(row.get(col)) for col in catalog.columns}
            file_name = _safe_filename(item.get("Nome_file", ""))
            item["Nome_file"] = file_name
            item["path"] = str((self.docs_dir / file_name).resolve())
            rows.append(item)
        self._catalog_rows = rows
        self._metadata_by_name = {row["Nome_file"]: row for row in rows}
        return rows

    def _build_doc_signature(self) -> str:
        # COMMENTO: Costruisce doc signature.
        parts: List[str] = []
        for path in sorted(self.docs_dir.iterdir()):
            if not path.is_file() or path.suffix.lower() == ".xlsx":
                continue
            stat = path.stat()
            parts.append(f"{path.name}:{stat.st_mtime_ns}:{stat.st_size}")
        return "|".join(parts)

    def _get_doc_chunks(self) -> List[LocalChunk]:
        """Return the doc chunks."""
        # COMMENTO: Restituisce doc chunks.
        if self._doc_chunks is not None:
            return self._doc_chunks

        self._get_catalog_rows()
        metadata_by_name = self._metadata_by_name or {}
        chunks: List[LocalChunk] = []
        for path in sorted(self.docs_dir.iterdir()):
            if path.suffix.lower() == ".xlsx":
                continue
            meta = metadata_by_name.get(path.name, {})
            stat = path.stat()
            cache_key = f"{path.name}_{stat.st_mtime_ns}_{stat.st_size}"
            cached_chunks = self._doc_index.load_chunk_cache("qa_local_docs_source", cache_key)
            if cached_chunks is None:
                text = self._extract_text(path)
                if not text:
                    continue
                cached_chunks = []
                for idx, chunk in enumerate(self._chunk_text(text), start=1):
                    content = _clean_text(chunk)
                    if not content:
                        continue
                    cached_chunks.append(
                        PersistedChunk(
                            chunk_id=f"{path.stem}-{idx}",
                            content=content,
                            document_name=path.name,
                            source=str(path.resolve()),
                            metadata={
                                "tipo": _clean_text(meta.get("Tipo_Documento")),
                                "area": _clean_text(meta.get("Area")),
                                "topic": _clean_text(meta.get("Topic_prevalente")),
                                "ente": _clean_text(meta.get("Ente_emittente")),
                            },
                        )
                    )
                self._doc_index.save_chunk_cache("qa_local_docs_source", cache_key, cached_chunks)
            for item in cached_chunks:
                token_set = frozenset(_tokenize(" ".join([item.content, item.document_name, str(item.metadata.get("area") or ""), str(item.metadata.get("topic") or "")])))
                chunks.append(
                    LocalChunk(
                        content=item.content,
                        document_name=item.document_name,
                        source=item.source,
                        id=item.chunk_id,
                        tipo=_clean_text(item.metadata.get("tipo")),
                        area=_clean_text(item.metadata.get("area")),
                        topic=_clean_text(item.metadata.get("topic")),
                        ente=_clean_text(item.metadata.get("ente")),
                        token_set=token_set,
                    )
                )
        self._doc_chunks = chunks
        self._doc_index.ensure_index(
            index_name="qa_local_docs",
            signature=self._build_doc_signature(),
            chunks=[
                PersistedChunk(
                    chunk_id=item.id,
                    content=item.content,
                    document_name=item.document_name,
                    source=item.source,
                    metadata={
                        "tipo": item.tipo,
                        "area": item.area,
                        "topic": item.topic,
                        "ente": item.ente,
                    },
                )
                for item in chunks
            ],
        )
        return self._doc_chunks

    def _extract_text(self, path: Path) -> str:
        """Handle the extract text logic for this module."""
        # COMMENTO: Estrae text.
        if path.suffix.lower() == ".txt":
            try:
                return path.read_text(encoding="utf-8", errors="ignore")
            except Exception:
                return path.read_text(errors="ignore")

        if path.suffix.lower() == ".pdf" and PdfReader is not None:
            try:
                reader = PdfReader(str(path))
                pages = [page.extract_text() or "" for page in reader.pages]
                extracted = "\n".join(pages).strip()
                return extracted or extract_pdf_text_with_ocr(path)
            except Exception:
                return extract_pdf_text_with_ocr(path)

        return ""

    def _chunk_text(self, text: str, chunk_size: int = 1400, overlap: int = 220) -> Iterable[str]:
        """Handle the chunk text logic for this module."""
        # COMMENTO: Gestisce chunk text.
        cleaned = _clean_text(text)
        if len(cleaned) <= chunk_size:
            yield cleaned
            return

        start = 0
        while start < len(cleaned):
            end = min(len(cleaned), start + chunk_size)
            yield cleaned[start:end]
            if end >= len(cleaned):
                break
            start = max(0, end - overlap)


@lru_cache(maxsize=1)
def get_local_knowledge_base(docs_dir: str, excel_path: str, cache_dir: str) -> LocalKnowledgeBase:
    """Return the local knowledge base."""
    # COMMENTO: Restituisce local knowledge base.
    return LocalKnowledgeBase(docs_dir=docs_dir, excel_path=excel_path, cache_dir=cache_dir)





