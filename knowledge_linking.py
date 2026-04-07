from __future__ import annotations

from typing import Any

def _clean_text(value: Any) -> str:
    return " ".join(str(value or "").strip().split())


def _clean_list(value: Any) -> list[str]:
    if isinstance(value, list):
        items = value
    elif isinstance(value, tuple):
        items = list(value)
    elif isinstance(value, str):
        items = [part.strip() for part in value.split(",")]
    else:
        items = []
    seen: set[str] = set()
    cleaned: list[str] = []
    for item in items:
        text = _clean_text(item)
        if not text:
            continue
        lowered = text.lower()
        if lowered in seen:
            continue
        seen.add(lowered)
        cleaned.append(text)
    return cleaned


def normalize_document_metadata(payload: dict[str, Any] | None = None) -> dict[str, Any]:
    raw = dict(payload or {})
    visibility_level = _clean_text(raw.get("visibility_level")) or ""
    if visibility_level not in {"private", "hub_only", "ecosystem_shared", "public_open_access"}:
        visibility_level = "hub_only"
    version_number = int(raw.get("version_number") or 1)
    parent_document_id = int(raw.get("parent_document_id") or 0) or None
    origin_document_id = int(raw.get("origin_document_id") or 0) or None
    metadata = {
        "organization_actor": _clean_text(raw.get("organization_actor")),
        "topic": _clean_text(raw.get("topic")),
        "keywords": _clean_list(raw.get("keywords")),
        "competencies": _clean_list(raw.get("competencies")),
        "needs": _clean_list(raw.get("needs")),
        "related_projects": _clean_list(raw.get("related_projects")),
        "contributors": _clean_list(raw.get("contributors")),
        "related_documents": [int(item) for item in _clean_list(raw.get("related_documents")) if str(item).isdigit()],
        "visibility_level": visibility_level,
        "rights_declared": bool(raw.get("rights_declared")),
        "source_type": _clean_text(raw.get("source_type")) or "uploaded_file",
        "version_number": max(version_number, 1),
        "parent_document_id": parent_document_id,
        "origin_document_id": origin_document_id,
        "changelog": _clean_text(raw.get("changelog")),
        "current_version": bool(raw.get("current_version", True)),
    }
    return metadata


def build_actor_document_links(document: dict[str, Any]) -> dict[str, Any]:
    metadata = dict(document.get("metadata") or {})
    relation_tags = [
        *metadata.get("keywords", []),
        *metadata.get("competencies", []),
        *metadata.get("needs", []),
    ]
    return {
        "actor": {
            "user_id": document.get("owner_user_id"),
            "name": document.get("owner_name"),
            "organization": metadata.get("organization_actor") or document.get("owner_organization"),
            "role": document.get("owner_role"),
        },
        "document": {
            "document_id": document.get("id"),
            "title": document.get("title"),
            "document_kind": document.get("document_kind"),
            "topic": metadata.get("topic"),
            "visibility_level": metadata.get("visibility_level") or document.get("visibility_level"),
        },
        "relations": {
            "competencies": metadata.get("competencies", []),
            "needs": metadata.get("needs", []),
            "keywords": metadata.get("keywords", []),
            "related_projects": metadata.get("related_projects", []),
            "related_documents": metadata.get("related_documents", []),
            "tags": relation_tags[:18],
        },
    }


def build_analysis_reference_map(analysis: dict[str, Any]) -> dict[str, Any]:
    dataset_id = str(analysis.get("dataset_id") or "")
    file_name = str(analysis.get("file_name") or "")
    role_detection = analysis.get("role_detection") or {}
    active_filters = analysis.get("active_filters") or []
    entities = [str(item.get("entity_label") or "").strip() for item in (((analysis.get("advanced") or {}).get("scoring") or {}).get("entity_rollups") or [])[:5]]
    query_terms = [
        PathSafe(file_name).stem,
        *((role_detection.get("categorical_columns") or [])[:2]),
        *((role_detection.get("numeric_columns") or [])[:2]),
        *[item for item in entities if item],
    ]
    retrieval_query = ", ".join(item for item in query_terms if item)
    linked_documents: list[dict[str, Any]] = []
    return {
        "dataset": {
            "dataset_id": dataset_id,
            "file_name": file_name,
            "row_count": analysis.get("filtered_row_count") or analysis.get("row_count"),
        },
        "filters": [{"label": item.get("label"), "column": item.get("column")} for item in active_filters],
        "linked_documents": linked_documents,
        "linked_entities": [item for item in entities if item][:5],
        "query_summary": retrieval_query,
        "source_columns": {
            "numeric": role_detection.get("numeric_columns") or [],
            "categorical": role_detection.get("categorical_columns") or [],
            "temporal": role_detection.get("temporal_columns") or [],
        },
    }


def build_orchestration_suggestions(analysis: dict[str, Any], reference_map: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    suggestions: list[dict[str, Any]] = []
    reference_map = reference_map or {}
    scoring = ((analysis.get("advanced") or {}).get("scoring") or {}).get("entity_rollups") or []
    linked_documents = reference_map.get("linked_documents") or []
    insights = analysis.get("insights") or []
    if scoring:
        top = scoring[:3]
        labels = [str(item.get("entity_label") or "soggetto") for item in top]
        suggestions.append(
            {
                "kind": "risk_followup",
                "title": "Approfondisci i soggetti più esposti",
                "message": f"Potresti voler approfondire {', '.join(labels)}: sono i soggetti con indice di rischio più alto nel campione corrente.",
                "priority": "high",
            }
        )
    if linked_documents:
        suggestions.append(
            {
                "kind": "evidence_navigation",
                "title": "Apri le evidenze documentali collegate",
                "message": f"Questo dataset è supportato anche da {len(linked_documents)} contenuti correlati tra repository, libreria e questionari.",
                "priority": "medium",
            }
        )
    if insights:
        suggestions.append(
            {
                "kind": "survey_followup",
                "title": "Trasforma gli insight in domande di approfondimento",
                "message": "Vuoi generare domande opzionali per il questionario a partire dai gap o dai segnali emersi nell'analisi?",
                "priority": "medium",
            }
        )
    if not suggestions:
        suggestions.append(
            {
                "kind": "next_step",
                "title": "Prossimo passo suggerito",
                "message": "Puoi filtrare il dataset, aprire il Q&A sui dati o collegare documenti di supporto per rendere gli insight più tracciabili.",
                "priority": "low",
            }
        )
    return suggestions


class PathSafe:
    def __init__(self, raw: str) -> None:
        self.raw = str(raw or "")

    @property
    def stem(self) -> str:
        value = self.raw.rsplit("/", 1)[-1].rsplit("\\", 1)[-1]
        if "." in value:
            return value.rsplit(".", 1)[0]
        return value
