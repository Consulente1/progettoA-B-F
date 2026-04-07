from __future__ import annotations

import io
import json
import re
import sqlite3
import threading
import time
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Literal
from uuid import uuid4

import pandas as pd
from fastapi import FastAPI, File, Form, HTTPException, Query, Request, Response, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from docx import Document

from analytics_dataset import (
    get_dataset_analysis,
    get_uploaded_dataset,
    list_uploaded_datasets,
    save_uploaded_dataset,
)
from analytics_qa import answer_analytics_question
from config import BASE_DIR, LOCAL_CACHE_DIR, LOCAL_DOCS_DIR, LOCAL_EXCEL_PATH
from document_summary_engine import answer_document_question
from integrated_retrieval import build_integrated_context, search_integrated_context
from local_knowledge import get_local_knowledge_base
from local_runtime import build_local_fusion_executor
from llm import LLMClient, SystemMessageT as SystemMessage, UserMessageT as UserMessage
from ocr_fallback import is_ocr_available
from report_agent_bridge import (
    clear_report_agent_source_caches,
    get_report_agent_sources_version,
    list_report_agent_tables,
    report_agent_should_generate_in_background,
    reset_report_agent_session,
    run_report_agent_generation,
    run_report_agent_message,
)
from report_native_chart_bridge import (
    generate_configurable_chart,
    generate_native_report_agent_chart,
    get_chart_builder_metadata,
)
from semantic_layer import SemanticLayerStore
from portal_store import PortalStore
from questionnaire_store import QuestionnaireStore
from survey_ai import generate_survey_suggestions
from user_library import UserLibraryStore
from utils_debug import log_timing, now_ms


class FolderCreateRequest(BaseModel):
    name: str


class ToggleRagRequest(BaseModel):
    relative_path: str
    enabled: bool


class ToggleGalleryRequest(BaseModel):
    relative_path: str
    in_gallery: bool


class SetAnalysisModeRequest(BaseModel):
    relative_path: str
    analysis_mode: Literal["textual", "numeric", "hybrid"]


class QuestionRequest(BaseModel):
    question: str
    cluster: str | None = None
    document_scope: str = "local_docs"


class LibraryQuestionRequest(BaseModel):
    question: str
    query_mode: Literal["textual", "numeric", "hybrid"] = "hybrid"
    relative_path: str | None = None
    compare_mode: bool = False
    relative_paths: list[str] | None = None


class GuidedQuestionRequest(BaseModel):
    cluster: str
    document_scope: str = "local_docs"
    objective_key: Literal[
        "similarity",
        "collaboration",
        "competences",
        "competence_table",
        "interest",
        "overlap",
    ]


class LibraryAnswerResponse(BaseModel):
    answer: str
    meta: dict[str, object] | None = None


class ChatExportRequest(BaseModel):
    title: str = "Risposta QA-FRT"
    content: str
    source: str = "Q&A"


class SemanticLayerConfigRequest(BaseModel):
    source_key: str
    profile: Literal["library", "competenze"] = "competenze"
    source_kind: str = "document"
    primary_topic: str = ""
    secondary_topics: list[str] = []
    selected_sheet: str = ""
    grouping_column: str = ""
    item_column: str = ""
    entity_column: str = ""
    detail_column: str = ""
    notes: str = ""


class ReportAgentSessionResponse(BaseModel):
    chat_id: str


class ReportAgentSourceResponse(BaseModel):
    sources_version: str
    items: list[dict[str, object]]


class ReportAgentResetRequest(BaseModel):
    chat_id: str


class AnalyticsDatasetListResponse(BaseModel):
    items: list[dict[str, object]]


class AnalyticsDatasetDetailResponse(BaseModel):
    item: dict[str, object]


class AnalyticsDatasetAnalysisRequest(BaseModel):
    filters: list[dict[str, object]] = []
    page: int = 1
    page_size: int = 50


class AnalyticsDatasetAnalysisResponse(BaseModel):
    item: dict[str, object]


class AnalyticsQuestionRequest(BaseModel):
    question: str
    filters: list[dict[str, object]] = []


class AnalyticsQuestionResponse(BaseModel):
    answer: str
    suggestions: list[str] = []


class RagIndexStartRequest(BaseModel):
    item_ids: list[str] = []


class ReportAgentMessageRequest(BaseModel):
    chat_id: str
    user_message: str
    selected_table_meta: dict[str, str] | None = None
    use_default_prompt: bool = True
    auto_confirm_generation: bool = True


class ReportAgentTaskResponse(BaseModel):
    task_id: str
    status: str
    progress: int
    message: str
    result: dict[str, object] | None = None
    error: str | None = None
    created_at: str
    updated_at: str
    started_at: str | None = None
    completed_at: str | None = None


class ReportAgentChartRequest(BaseModel):
    resource_name: str
    prompt: str


class ReportAgentConfigurableChartRequest(BaseModel):
    resource_name: str
    chart_config: dict[str, object]


class PortalRegisterRequest(BaseModel):
    name: str
    email: str
    password: str
    organization: str = ""


class PortalLoginRequest(BaseModel):
    email: str
    password: str


class PortalBoardPostRequest(BaseModel):
    author_user_id: int
    title: str
    body: str
    visibility: Literal["public", "hub", "private"] = "public"
    rights_confirmed: bool = False
    document_id: int | None = None
    target_user_id: int | None = None


class PortalBoardCommentRequest(BaseModel):
    post_id: int
    author_user_id: int
    body: str


class PortalBoardCommentUpdateRequest(BaseModel):
    comment_id: int
    requester_user_id: int
    requester_role: Literal["user", "hub"] = "user"
    body: str


class PortalBoardCommentDeleteRequest(BaseModel):
    comment_id: int
    requester_user_id: int
    requester_role: Literal["user", "hub"] = "user"


class PortalMessageRequest(BaseModel):
    user_id: int
    sender_user_id: int
    sender_role: Literal["user", "hub"]
    body: str
    attachment_document_id: int | None = None
    attachment_title: str = ""
    attachment_url: str = ""
    library_relative_path: str = ""


class PortalConsentAcceptRequest(BaseModel):
    user_id: int
    consent_key: str = "portal_terms"


class QuestionnaireSaveRequest(BaseModel):
    id: int | None = None
    title: str
    description: str = ""
    status: str = "draft"
    max_user_submissions: int = 1
    max_completed_submission_edits: int = 0


class QuestionnaireSuggestionRequest(BaseModel):
    questionnaire: dict[str, Any]
    focus_prompt: str = ""
    sections: list[dict[str, object]]


class _UploadBuffer:
    def __init__(self, name: str, body: bytes):
        """Handle the init logic for this module."""
        # COMMENTO: Inizializza l'istanza.
        self.name = name
        self._body = body

    def getbuffer(self) -> bytes:
        """Handle the getbuffer logic for this module."""
        # COMMENTO: Restituisce il buffer associato.
        return self._body


app = FastAPI(title="QA-FRT API", version="0.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

_report_agent_tasks: dict[str, dict[str, object]] = {}
_report_agent_tasks_lock = threading.Lock()


def _now_iso() -> str:
    """Return the current timestamp in ISO format."""
    # COMMENTO: Restituisce timestamp ISO corrente.
    return datetime.now().isoformat()


def _create_report_task(chat_id: str) -> dict[str, object]:
    """Create a new in-memory task tracker for one report generation job."""
    # COMMENTO: Crea task di generazione report in memoria.
    task = {
        "task_id": str(uuid4()),
        "chat_id": chat_id,
        "status": "pending",
        "progress": 0,
        "message": "Generazione report in coda...",
        "result": None,
        "error": None,
        "created_at": _now_iso(),
        "updated_at": _now_iso(),
        "started_at": None,
        "completed_at": None,
    }
    with _report_agent_tasks_lock:
        _report_agent_tasks[str(task["task_id"])] = task
    return task


def _update_report_task(task_id: str, **changes: object) -> dict[str, object] | None:
    """Update one in-memory report task."""
    # COMMENTO: Aggiorna task di generazione report.
    with _report_agent_tasks_lock:
        task = _report_agent_tasks.get(task_id)
        if task is None:
            return None
        task.update(changes)
        task["updated_at"] = _now_iso()
        if changes.get("status") == "running" and not task.get("started_at"):
            task["started_at"] = task["updated_at"]
        if changes.get("status") in {"completed", "failed"}:
            task["completed_at"] = task["updated_at"]
        return dict(task)


def _get_report_task(task_id: str) -> dict[str, object] | None:
    """Return a snapshot of one in-memory report task."""
    # COMMENTO: Restituisce snapshot del task report.
    with _report_agent_tasks_lock:
        task = _report_agent_tasks.get(task_id)
        return dict(task) if task else None


@app.on_event("startup")
def startup_warm_rag_indexes() -> None:
    """Warm local RAG indexes in background when the backend starts."""
    # COMMENTO: Precarica gli indici dei documenti gia attivi al bootstrap del backend.
    _schedule_rag_index_warmup()


@lru_cache(maxsize=1)
def get_store() -> UserLibraryStore:
    """Return the store."""
    # COMMENTO: Restituisce store.
    return UserLibraryStore()


@lru_cache(maxsize=1)
def get_portal_store() -> PortalStore:
    """Return the portal store."""
    # COMMENTO: Restituisce portal store.
    return PortalStore()


@lru_cache(maxsize=1)
def get_questionnaire_store() -> QuestionnaireStore:
    """Return the questionnaire store."""
    # COMMENTO: Restituisce questionnaire store.
    return QuestionnaireStore()


def _client_ip(request: Request) -> str:
    """Return the client ip address."""
    # COMMENTO: Restituisce client ip.
    return str(request.client.host) if request.client is not None else ""


@lru_cache(maxsize=1)
def get_runtime_executor():
    """Return the runtime executor."""
    # COMMENTO: Restituisce runtime executor.
    return build_local_fusion_executor()


@lru_cache(maxsize=1)
def get_local_kb():
    """Return the local kb."""
    # COMMENTO: Restituisce local kb.
    return get_local_knowledge_base(LOCAL_DOCS_DIR, LOCAL_EXCEL_PATH, LOCAL_CACHE_DIR)


def _warm_local_rag_indexes() -> None:
    """Warm persistent local indexes after uploads or RAG toggles."""
    # COMMENTO: Precarica gli indici RAG locali persistenti.
    try:
        get_local_kb()._get_doc_chunks()
    except Exception:
        pass
    try:
        get_store().warm_search_index("library")
        get_store().warm_search_index("competenze")
    except Exception:
        pass
    try:
        get_portal_store().warm_search_index("library")
        get_portal_store().warm_search_index("competenze")
    except Exception:
        pass
    try:
        get_questionnaire_store().warm_search_index("library")
        get_questionnaire_store().warm_search_index("competenze")
    except Exception:
        pass


def _schedule_rag_index_warmup() -> None:
    """Schedule asynchronous local-index warmup on backend startup."""
    # COMMENTO: Avvia il warmup degli indici in background.
    threading.Thread(target=_warm_local_rag_indexes, name="rag-index-warmup", daemon=True).start()


_rag_index_lock = threading.Lock()
_rag_index_state: dict[str, object] = {
    "running": False,
    "job_id": "",
    "started_at": 0.0,
    "finished_at": 0.0,
    "active_item_id": "",
    "active_item_label": "",
    "selected_item_ids": [],
    "completed_item_ids": [],
    "warning_items": [],
    "failed_items": [],
    "total_items": 0,
    "durations": [],
}


def _rag_item_registry_path() -> Path:
    """Return the local registry path for per-item indexing outcomes."""
    # COMMENTO: Restituisce il registro locale degli esiti per documento.
    return Path(LOCAL_CACHE_DIR) / "rag_index_item_registry.json"


def _load_rag_item_registry() -> dict[str, dict[str, object]]:
    """Load the per-item indexing registry from disk."""
    # COMMENTO: Carica il registro locale degli esiti di indicizzazione.
    path = _rag_item_registry_path()
    if not path.exists():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    return {str(key): dict(value or {}) for key, value in dict(payload or {}).items()}


def _save_rag_item_registry(payload: dict[str, dict[str, object]]) -> None:
    """Persist the per-item indexing registry to disk."""
    # COMMENTO: Salva su disco il registro degli esiti per documento.
    path = _rag_item_registry_path()
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def _set_rag_item_registry_entry(item_id: str, chunk_count: int, state: str = "indexed", note: str = "") -> None:
    """Update one item outcome in the indexing registry."""
    # COMMENTO: Aggiorna l'esito indicizzazione del singolo documento.
    registry = _load_rag_item_registry()
    registry[str(item_id or "")] = {
        "chunk_count": max(int(chunk_count or 0), 0),
        "state": str(state or "indexed"),
        "note": str(note or ""),
        "updated_at": time.time(),
    }
    _save_rag_item_registry(registry)


def _list_local_docs_index_items() -> list[dict[str, object]]:
    """Return local corpus documents as individually indexable items."""
    # COMMENTO: Elenca i documenti locali del corpus interrogabile.
    items: list[dict[str, object]] = []
    docs_dir = Path(LOCAL_DOCS_DIR)
    if not docs_dir.exists():
        return items
    for path in sorted(docs_dir.iterdir()):
        if not path.is_file() or path.suffix.lower() == ".xlsx":
            continue
        stat = path.stat()
        items.append(
            {
                "item_id": f"localdoc::{path.name}",
                "name": path.name,
                "folder": "Corpus locale / docs",
                "relative_path": path.name,
                "source_origin": "local_docs",
                "size_bytes": int(stat.st_size),
                "size_kb": round(stat.st_size / 1024, 1),
                "enabled_for_rag": True,
                "enabled_for_competenze_rag": True,
                "semantic_configured": True,
            }
        )
    return items


def _build_rag_index_catalog() -> list[dict[str, object]]:
    """Return the manual-indexing catalog for hub settings."""
    # COMMENTO: Costruisce il catalogo unificato dei documenti indicizzabili.
    items = list(_list_local_docs_index_items())

    library_root = Path(BASE_DIR) / "user_library"
    registry_path = Path(LOCAL_CACHE_DIR) / "user_library_registry.json"
    registry: dict[str, object] = {}
    try:
        if registry_path.exists():
            registry = json.loads(registry_path.read_text(encoding="utf-8"))
    except Exception:
        registry = {}
    enabled_docs = {str(item) for item in (registry.get("enabled") or [])}
    competenze_enabled_docs = {str(item) for item in (registry.get("competenze_enabled") or [])}
    analysis_modes = {str(key): str(value) for key, value in dict(registry.get("analysis_modes") or {}).items()}
    if library_root.exists():
        for path in sorted(library_root.rglob("*")):
            if not path.is_file() or path.suffix.lower() not in {".pdf", ".txt", ".xlsx"}:
                continue
            rel = path.relative_to(library_root).as_posix()
            stat = path.stat()
            mode = analysis_modes.get(rel, analysis_modes.get(path.name, "textual"))
            items.append(
                {
                    "item_id": f"catalog::{rel}",
                    "relative_path": rel,
                    "folder": str(path.parent.relative_to(library_root)).replace("\\", "/") if path.parent != library_root else "/",
                    "name": path.name,
                    "extension": path.suffix.lower(),
                    "size_bytes": int(stat.st_size),
                    "size_kb": round(stat.st_size / 1024, 1),
                    "enabled_for_rag": rel in enabled_docs or path.name in enabled_docs,
                    "enabled_for_competenze_rag": rel in competenze_enabled_docs or path.name in competenze_enabled_docs,
                    "source_origin": "hub_library",
                }
            )

    portal_db = Path(LOCAL_CACHE_DIR) / "user_portal.db"
    if portal_db.exists():
        try:
            with sqlite3.connect(portal_db) as connection:
                connection.row_factory = sqlite3.Row
                rows = connection.execute(
                    """
                    SELECT d.id, d.title, d.file_name, d.size_bytes, d.analysis_mode,
                           d.enabled_for_hub_rag, d.enabled_for_competenze_rag,
                           d.visibility, d.document_kind, d.bundle_name, u.name AS owner_name
                    FROM portal_documents d
                    LEFT JOIN portal_users u ON u.id = d.owner_user_id
                    ORDER BY d.updated_at DESC, d.id DESC
                    """
                ).fetchall()
            for row in rows:
                items.append(
                    {
                        "item_id": f"catalog::portal::{int(row['id'])}",
                        "relative_path": f"portal::{int(row['id'])}",
                        "folder": f"Utenti/{str(row['owner_name'] or 'N/A')}",
                        "name": str(row["title"] or row["file_name"] or f"Documento {row['id']}"),
                        "extension": Path(str(row["file_name"] or "")).suffix.lower(),
                        "size_bytes": int(row["size_bytes"] or 0),
                        "size_kb": round(int(row["size_bytes"] or 0) / 1024, 1),
                        "enabled_for_rag": bool(row["enabled_for_hub_rag"]),
                        "enabled_for_competenze_rag": bool(row["enabled_for_competenze_rag"]),
                        "source_origin": "portal_users",
                    }
                )
        except Exception:
            pass

    questionnaire_db = Path(LOCAL_CACHE_DIR) / "user_questionnaires.db"
    if questionnaire_db.exists():
        try:
            with sqlite3.connect(questionnaire_db) as connection:
                connection.row_factory = sqlite3.Row
                rows = connection.execute(
                    """
                    SELECT d.id, d.file_name, d.size_bytes, d.user_id,
                           d.enabled_for_hub_rag, d.enabled_for_competenze_rag,
                           q.title AS questionnaire_title
                    FROM questionnaire_documents d
                    LEFT JOIN questionnaires q ON q.id = d.questionnaire_id
                    ORDER BY d.created_at DESC, d.id DESC
                    """
                ).fetchall()
            for row in rows:
                items.append(
                    {
                        "item_id": f"catalog::questionnaire::{int(row['id'])}",
                        "relative_path": f"questionnaire::{int(row['id'])}",
                        "folder": f"Questionari/{str(row['questionnaire_title'] or 'Questionario')}",
                        "name": str(row["file_name"] or f"Documento {row['id']}"),
                        "extension": Path(str(row["file_name"] or "")).suffix.lower(),
                        "size_bytes": int(row["size_bytes"] or 0),
                        "size_kb": round(int(row["size_bytes"] or 0) / 1024, 1),
                        "enabled_for_rag": bool(row["enabled_for_hub_rag"]),
                        "enabled_for_competenze_rag": bool(row["enabled_for_competenze_rag"]),
                        "source_origin": "questionnaire_docs",
                    }
                )
        except Exception:
            pass
    return items


def _build_rag_chunk_count_map() -> dict[str, int]:
    """Return chunk counts for all indexable items."""
    # COMMENTO: Calcola il numero di chunk per ogni documento indicizzabile.
    registry = _load_rag_item_registry()
    counts: dict[str, int] = {
        item_id: max(int(entry.get("chunk_count") or 0), 0)
        for item_id, entry in registry.items()
    }
    rag_root = Path(LOCAL_CACHE_DIR) / "rag_indexes"
    local_cache_dir = rag_root / "qa_local_docs_source_chunks"
    for item in _list_local_docs_index_items():
        relative_name = str(item.get("relative_path") or "")
        source_path = Path(LOCAL_DOCS_DIR) / relative_name
        if not source_path.exists():
            continue
        try:
            stat = source_path.stat()
            cache_key = f"{source_path.name}_{stat.st_mtime_ns}_{stat.st_size}".lower()
            safe_key = "".join(char if char.isalnum() or char in "._-" else "_" for char in cache_key) or "entry"
            chunk_file = local_cache_dir / f"{safe_key}.json"
            if chunk_file.exists():
                counts[str(item.get("item_id") or "")] = len(json.loads(chunk_file.read_text(encoding="utf-8")))
            else:
                counts[str(item.get("item_id") or "")] = 0
        except Exception:
            continue

    def merge_record_counts(index_name: str) -> None:
        records_path = rag_root / index_name / "records.json"
        if not records_path.exists():
            return
        try:
            records = json.loads(records_path.read_text(encoding="utf-8"))
        except Exception:
            return
        local_map: dict[str, int] = {}
        for record in records:
            relative_path = str((record.get("metadata") or {}).get("relative_path") or "")
            if not relative_path:
                continue
            key = f"catalog::{relative_path}"
            local_map[key] = local_map.get(key, 0) + 1
        for key, value in local_map.items():
            counts[key] = max(counts.get(key, 0), value)

    for index_name in ("user_library", "portal_library", "portal_competenze", "questionnaire_library", "questionnaire_competenze"):
        merge_record_counts(index_name)
    return counts


def _build_rag_chunk_rows(item_id: str, limit: int = 120) -> list[dict[str, object]]:
    """Return persisted chunk rows for one selected item."""
    # COMMENTO: Restituisce i chunk del documento scelto per la vista tabellare.
    normalized = str(item_id or "").strip()
    rows: list[dict[str, object]] = []
    if normalized.startswith("localdoc::"):
        file_name = normalized.split("localdoc::", 1)[1]
        for chunk in get_local_kb()._get_doc_chunks():
            if chunk.document_name != file_name:
                continue
            rows.append(
                {
                    "chunk_id": chunk.id,
                    "document_name": chunk.document_name,
                    "content_preview": chunk.content[:320],
                    "source": chunk.source,
                    "metadata": {
                        "tipo": chunk.tipo,
                        "area": chunk.area,
                        "topic": chunk.topic,
                        "ente": chunk.ente,
                    },
                }
            )
            if len(rows) >= max(1, int(limit)):
                break
        return rows
    if not normalized.startswith("catalog::"):
        return rows
    relative_path = normalized.split("catalog::", 1)[1]
    if relative_path.startswith("portal::"):
        try:
            document_id = int(relative_path.split("portal::", 1)[1])
        except Exception:
            return rows
        doc = next((item for item in get_portal_store().list_hub_sources() if int(item["id"]) == document_id), None)
        if doc is None:
            return rows
        rows.append(
            {
                "chunk_id": str(doc["id"]),
                "document_name": str(doc.get("title") or doc.get("file_name") or "Documento"),
                "content_preview": get_portal_store().read_document_preview(document_id, max_chars=700),
                "source": str(doc.get("source_key") or ""),
                "metadata": {
                    "analysis_mode": str(doc.get("analysis_mode") or "textual"),
                    "owner": str(doc.get("owner_name") or ""),
                },
            }
        )
        return rows
    if relative_path.startswith("questionnaire::"):
        try:
            document_id = int(relative_path.split("questionnaire::", 1)[1])
        except Exception:
            return rows
        doc = next((item for item in get_questionnaire_store().list_library_documents() if int(item["id"]) == document_id), None)
        if doc is None:
            return rows
        rows.append(
            {
                "chunk_id": str(doc["id"]),
                "document_name": str(doc.get("file_name") or "Documento"),
                "content_preview": get_questionnaire_store().read_document_preview(document_id, max_chars=700),
                "source": str(doc.get("source_key") or ""),
                "metadata": {
                    "questionnaire_title": str(doc.get("questionnaire_title") or ""),
                    "user_id": int(doc.get("user_id") or 0),
                },
            }
        )
        return rows
    chunks = get_store()._get_doc_chunks(analysis_mode="hybrid", enabled_paths={relative_path})
    for chunk in chunks:
        if chunk.relative_path != relative_path:
            continue
        rows.append(
            {
                "chunk_id": chunk.id,
                "document_name": chunk.document_name,
                "content_preview": chunk.content[:320],
                "source": chunk.source,
                "metadata": {
                    "analysis_mode": chunk.analysis_mode,
                    "content_kind": chunk.content_kind,
                    "relative_path": chunk.relative_path,
                },
            }
        )
        if len(rows) >= max(1, int(limit)):
            break
    return rows


def _count_local_doc_chunks(file_name: str) -> int:
    """Return cached chunk count for one local-doc file."""
    # COMMENTO: Conta i chunk persistiti di un documento locale.
    docs_dir = Path(LOCAL_DOCS_DIR)
    source_path = docs_dir / str(file_name or "")
    if not source_path.exists():
        return 0
    try:
        stat = source_path.stat()
        cache_key = f"{source_path.name}_{stat.st_mtime_ns}_{stat.st_size}".lower()
        safe_key = "".join(char if char.isalnum() or char in "._-" else "_" for char in cache_key) or "entry"
        chunk_file = (Path(LOCAL_CACHE_DIR) / "rag_indexes" / "qa_local_docs_source_chunks" / f"{safe_key}.json")
        if not chunk_file.exists():
            return 0
        return len(json.loads(chunk_file.read_text(encoding="utf-8")))
    except Exception:
        return 0


def _run_rag_index_item(item_id: str) -> tuple[int, str]:
    """Index one selected item and return the resulting chunk count."""
    # COMMENTO: Esegue l'indicizzazione della singola voce selezionata.
    normalized = str(item_id or "").strip()
    if normalized.startswith("localdoc::"):
        file_name = normalized.split("localdoc::", 1)[1]
        get_local_kb()._get_doc_chunks()
        count = _count_local_doc_chunks(file_name)
        note = ""
        if count <= 0:
            note = (
                "Nessun testo estraibile dal documento locale. OCR disponibile ma senza testo utile."
                if is_ocr_available()
                else "Nessun testo estraibile dal documento locale. OCR non disponibile nel runtime attuale."
            )
        _set_rag_item_registry_entry(normalized, count, state="indexed" if count > 0 else "empty", note=note)
        return count, note
    if not normalized.startswith("catalog::"):
        raise ValueError("Voce di indicizzazione non valida")
    relative_path = normalized.split("catalog::", 1)[1]
    if relative_path.startswith("portal::"):
        document_id = int(relative_path.split("portal::", 1)[1])
        docs = [item for item in get_portal_store().list_hub_sources() if int(item["id"]) == document_id]
        if not docs:
            raise ValueError("Documento portal non trovato")
        get_portal_store()._ensure_search_index(docs, rag_profile="library")
        get_portal_store()._ensure_search_index(docs, rag_profile="competenze")
        _set_rag_item_registry_entry(normalized, 1, state="indexed")
        return 1, ""
    if relative_path.startswith("questionnaire::"):
        document_id = int(relative_path.split("questionnaire::", 1)[1])
        docs = [item for item in get_questionnaire_store().list_library_documents() if int(item["id"]) == document_id]
        if not docs:
            raise ValueError("Documento questionario non trovato")
        get_questionnaire_store()._ensure_search_index(docs, rag_profile="library")
        get_questionnaire_store()._ensure_search_index(docs, rag_profile="competenze")
        _set_rag_item_registry_entry(normalized, 1, state="indexed")
        return 1, ""
    rel = str(relative_path or "").strip()
    chunks = [chunk for chunk in get_store()._get_doc_chunks(analysis_mode="hybrid", enabled_paths={rel}) if chunk.relative_path == rel]
    count = len(chunks)
    note = ""
    if count <= 0:
        note = (
            "Nessun contenuto utile estratto dal documento. OCR disponibile ma senza testo utile."
            if is_ocr_available()
            else "Nessun contenuto utile estratto dal documento. OCR non disponibile nel runtime attuale."
        )
    _set_rag_item_registry_entry(normalized, count, state="indexed" if count > 0 else "empty", note=note)
    return count, note


def _run_rag_index_job(job_id: str, selected_items: list[dict[str, object]]) -> None:
    """Execute a background indexing job and update its progress state."""
    # COMMENTO: Processa il job in background aggiornando avanzamento ed ETA.
    completed_item_ids: list[str] = []
    warning_items: list[dict[str, str]] = []
    failed_items: list[dict[str, str]] = []
    durations: list[float] = []
    try:
        for item in selected_items:
            item_id = str(item.get("item_id") or "")
            item_label = str(item.get("name") or item_id)
            started = time.perf_counter()
            with _rag_index_lock:
                if _rag_index_state.get("job_id") != job_id:
                    return
                _rag_index_state["active_item_id"] = item_id
                _rag_index_state["active_item_label"] = item_label
            try:
                chunk_count, note = _run_rag_index_item(item_id)
                completed_item_ids.append(item_id)
                if int(chunk_count or 0) <= 0:
                    warning_items.append({"item_id": item_id, "message": note or "Indicizzazione completata senza chunk."})
            except Exception as exc:
                failed_items.append({"item_id": item_id, "message": str(exc)})
            durations.append(max(time.perf_counter() - started, 0.01))
            with _rag_index_lock:
                if _rag_index_state.get("job_id") != job_id:
                    return
                _rag_index_state["completed_item_ids"] = list(completed_item_ids)
                _rag_index_state["warning_items"] = list(warning_items)
                _rag_index_state["failed_items"] = list(failed_items)
                _rag_index_state["durations"] = list(durations)
    finally:
        with _rag_index_lock:
            if _rag_index_state.get("job_id") == job_id:
                _rag_index_state["running"] = False
                _rag_index_state["finished_at"] = time.time()
                _rag_index_state["active_item_id"] = ""
                _rag_index_state["active_item_label"] = ""
                _rag_index_state["completed_item_ids"] = list(completed_item_ids)
                _rag_index_state["warning_items"] = list(warning_items)
                _rag_index_state["failed_items"] = list(failed_items)
                _rag_index_state["durations"] = list(durations)


def _serialize_rag_index_status() -> dict[str, object]:
    """Return the current indexing status with a lightweight ETA estimate."""
    # COMMENTO: Serializza lo stato del job corrente per la UI Hub.
    with _rag_index_lock:
        running = bool(_rag_index_state.get("running"))
        started_at = float(_rag_index_state.get("started_at") or 0.0)
        finished_at = float(_rag_index_state.get("finished_at") or 0.0)
        completed_item_ids = list(_rag_index_state.get("completed_item_ids") or [])
        warning_items = list(_rag_index_state.get("warning_items") or [])
        failed_items = list(_rag_index_state.get("failed_items") or [])
        durations = [float(value) for value in (_rag_index_state.get("durations") or [])]
        total_items = int(_rag_index_state.get("total_items") or 0)
        active_item_id = str(_rag_index_state.get("active_item_id") or "")
        active_item_label = str(_rag_index_state.get("active_item_label") or "")
        selected_item_ids = list(_rag_index_state.get("selected_item_ids") or [])
        job_id = str(_rag_index_state.get("job_id") or "")
    elapsed_seconds = max((time.time() - started_at) if running and started_at else 0.0, 0.0)
    completed_count = len(completed_item_ids) + len(failed_items)
    average_duration = (sum(durations) / len(durations)) if durations else 0.0
    if running and not average_duration and elapsed_seconds:
        average_duration = elapsed_seconds
    remaining_items = max(total_items - completed_count, 0)
    eta_seconds = int(round(max(average_duration * remaining_items, 0.0))) if running and remaining_items else 0
    progress_ratio = (completed_count / total_items) if total_items else 0.0
    return {
        "running": running,
        "job_id": job_id,
        "started_at": started_at,
        "finished_at": finished_at,
        "elapsed_seconds": int(round(elapsed_seconds)) if running else 0,
        "eta_seconds": eta_seconds,
        "active_item_id": active_item_id,
        "active_item_label": active_item_label,
        "selected_item_ids": selected_item_ids,
        "completed_item_ids": completed_item_ids,
        "warning_items": warning_items,
        "failed_items": failed_items,
        "completed_count": completed_count,
        "total_items": total_items,
        "progress_ratio": progress_ratio,
    }


@lru_cache(maxsize=1)
def get_llm() -> LLMClient | None:
    """Return the llm."""
    # COMMENTO: Restituisce llm.
    try:
        return LLMClient(temperature=0.0)
    except Exception:
        return None
    """why temperature =0.0? Risposte più tecniche vs risposte più irrazionali, anche se basate su dati espliciti="""


@lru_cache(maxsize=1)
def get_semantic_layer_store() -> SemanticLayerStore:
    """Return semantic layer store."""
    # COMMENTO: Restituisce semantic layer store.
    return SemanticLayerStore(cache_dir=LOCAL_CACHE_DIR)


def _normalize_compare_paths(relative_paths: list[str] | None) -> list[str]:
    """Normalize and deduplicate two selected library paths."""
    # COMMENTO: Normalizza i path di confronto passati dal frontend.
    cleaned: list[str] = []
    # COMMENTO: Itera sui valori ricevuti.
    for raw in relative_paths or []:
        # COMMENTO: Uniforma slash e spazi.
        value = str(raw or "").strip().replace("\\", "/").strip("/")
        # COMMENTO: Scarta valori vuoti o duplicati.
        if not value or value in cleaned:
            continue
        cleaned.append(value)
    # COMMENTO: Restituisce al massimo due documenti distinti.
    return cleaned[:2]


def _normalize_library_paths(relative_path: str | None = None, relative_paths: list[str] | None = None) -> list[str]:
    """Normalize one or many selected library paths."""
    # COMMENTO: Normalizza i path usati per interrogazione singola o multipla.
    cleaned: list[str] = []
    # COMMENTO: Preserva il path singolo legacy e aggiunge eventuali path multipli.
    for raw in [relative_path, *(relative_paths or [])]:
        # COMMENTO: Uniforma slash e rimuove spazi inutili.
        value = str(raw or "").strip().replace("\\", "/").strip("/")
        # COMMENTO: Scarta valori vuoti o duplicati.
        if not value or value in cleaned:
            continue
        cleaned.append(value)
    # COMMENTO: Restituisce l'elenco completo di documenti selezionati.
    return cleaned


def _select_primary_sheet(store: UserLibraryStore, rel_path: str) -> tuple[str | None, pd.DataFrame | None]:
    """Pick the most informative Excel sheet for comparison."""
    # COMMENTO: Risolve il path del file nella libreria.
    target = store._resolve_rel_path(rel_path)
    # COMMENTO: Se il file non e valido, interrompe.
    if target is None or not target.exists() or not target.is_file():
        return None, None
    # COMMENTO: Legge il workbook.
    sheets = store._read_excel_book(target)
    # COMMENTO: Se non ci sono fogli leggibili, interrompe.
    if not sheets:
        return None, None
    # COMMENTO: Seleziona il foglio con piu righe e colonne.
    best_name, best_df = max(sheets.items(), key=lambda item: (len(item[1]), len(item[1].columns)))
    return best_name, best_df


def _build_yearly_series(store: UserLibraryStore, df: pd.DataFrame) -> tuple[str | None, str | None, pd.Series]:
    """Build a yearly aggregate series from one dataframe."""
    # COMMENTO: Cerca colonne data.
    date_columns = store._infer_date_columns(df)
    # COMMENTO: Cerca colonne numeriche.
    numeric_columns = store._infer_numeric_columns(df, excluded=set(date_columns))
    # COMMENTO: Se manca una delle due famiglie, non possiamo costruire la serie.
    if not date_columns or not numeric_columns:
        return None, None, pd.Series(dtype="float64")
    # COMMENTO: Seleziona la colonna tempo principale.
    time_column = date_columns[0]
    # COMMENTO: Seleziona la metrica principale.
    metric_column = (store._pick_preferred_numeric_columns(numeric_columns, limit=1) or [numeric_columns[0]])[0]
    # COMMENTO: Converte tempo e valori.
    parsed_dates = store._parse_date_series(df[time_column])
    metric_values = store._series_to_numeric(df[metric_column])
    # COMMENTO: Costruisce il frame di lavoro.
    frame = pd.DataFrame({"__date__": parsed_dates, "__value__": metric_values}).dropna()
    # COMMENTO: Se non ci sono righe valide, restituisce serie vuota.
    if frame.empty:
        return time_column, metric_column, pd.Series(dtype="float64")
    # COMMENTO: Aggrega per anno.
    yearly = frame.groupby(frame["__date__"].dt.year)["__value__"].sum().sort_index()
    return time_column, metric_column, yearly


def _summarize_yearly_changes(series: pd.Series) -> str:
    """Summarize year-over-year changes."""
    # COMMENTO: Se la serie e troppo corta, nessuna variazione utile.
    if len(series) < 2:
        return "Serie troppo corta per variazioni anno su anno."
    # COMMENTO: Calcola la differenza anno su anno.
    diffs = series.diff().dropna()
    # COMMENTO: Restituisce le differenze in forma testuale.
    return "; ".join(f"{int(year)}: {value:,.2f}" for year, value in diffs.items())


def _compare_excel_documents(question: str, relative_paths: list[str]) -> str:
    """Compare two Excel documents through direct yearly aggregation."""
    total_start = now_ms()
    # COMMENTO: Recupera lo store.
    store = get_store()
    # COMMENTO: Normalizza i path.
    compare_paths = _normalize_compare_paths(relative_paths)
    # COMMENTO: Se non sono due, interrompe.
    if len(compare_paths) != 2:
        return "Per il confronto tabellare servono esattamente due file Excel distinti."
    # COMMENTO: Seleziona il foglio principale del primo Excel.
    compute_start = now_ms()
    sheet_a_name, df_a = _select_primary_sheet(store, compare_paths[0])
    # COMMENTO: Seleziona il foglio principale del secondo Excel.
    sheet_b_name, df_b = _select_primary_sheet(store, compare_paths[1])
    # COMMENTO: Se uno dei due non e leggibile, interrompe.
    if df_a is None or df_b is None:
        return "Non riesco a leggere in modo affidabile uno dei due file Excel selezionati."
    # COMMENTO: Costruisce la serie annuale A.
    time_a, metric_a, yearly_a = _build_yearly_series(store, df_a)
    # COMMENTO: Costruisce la serie annuale B.
    time_b, metric_b, yearly_b = _build_yearly_series(store, df_b)
    # COMMENTO: Se una serie e vuota, il confronto non e possibile.
    if yearly_a.empty or yearly_b.empty or metric_a is None or metric_b is None:
        return (
            "Non sono riuscito a rilevare in entrambi i file una combinazione affidabile di colonna tempo e metrica numerica "
            "per un confronto annuale."
        )
    # COMMENTO: Trova gli anni in comune.
    common_years = sorted(set(int(year) for year in yearly_a.index.tolist()) & set(int(year) for year in yearly_b.index.tolist()))
    # COMMENTO: Se non ci sono anni comuni, interrompe.
    if not common_years:
        return "I due Excel non hanno anni in comune nelle serie temporali rilevate, quindi non posso confrontarli per anno."
    # COMMENTO: Allinea la serie A sugli anni comuni.
    aligned_a = yearly_a.loc[common_years]
    # COMMENTO: Allinea la serie B sugli anni comuni.
    aligned_b = yearly_b.loc[common_years]
    # COMMENTO: Calcola la correlazione semplice.
    correlation = aligned_a.corr(aligned_b) if len(common_years) >= 2 else float("nan")
    # COMMENTO: Converte la correlazione in testo.
    correlation_text = f"{correlation:.3f}" if pd.notna(correlation) else "non calcolabile"
    # COMMENTO: Costruisce la base fattuale del confronto.
    factual_lines = [
        f"Confronto tabellare tra {Path(compare_paths[0]).name} e {Path(compare_paths[1]).name}.",
        f"Documento A: foglio {sheet_a_name}; colonna tempo = {time_a}; metrica principale = {metric_a}.",
        f"Documento B: foglio {sheet_b_name}; colonna tempo = {time_b}; metrica principale = {metric_b}.",
        f"Anni comuni rilevati: {', '.join(str(year) for year in common_years)}.",
        "Serie annuale documento A: " + "; ".join(f"{int(year)}: {value:,.2f}" for year, value in aligned_a.items()) + ".",
        "Serie annuale documento B: " + "; ".join(f"{int(year)}: {value:,.2f}" for year, value in aligned_b.items()) + ".",
        f"Variazioni anno su anno documento A: {_summarize_yearly_changes(aligned_a)}.",
        f"Variazioni anno su anno documento B: {_summarize_yearly_changes(aligned_b)}.",
        f"Correlazione lineare semplice sugli anni comuni: {correlation_text}.",
        "Nota metodologica: questa analisi evidenzia associazioni e co-movimenti, non prova causalita.",
    ]
    log_timing("library.compare_excel.compute", compute_start, years=len(common_years))
    # COMMENTO: Serializza il blocco fattuale.
    factual_block = "\n".join(f"- {line}" for line in factual_lines)
    # COMMENTO: Recupera il modello.
    llm = get_llm()
    # COMMENTO: Se manca il modello, restituisce i risultati calcolati.
    if llm is None:
        log_timing("library.compare_excel.total", total_start, mode="no_llm", years=len(common_years))
        return "Confronto tabellare calcolato\n\n" + factual_block
    # COMMENTO: Costruisce il prompt di sintesi.
    prompt = (
        "Sei un analista dati. Devi confrontare due documenti Excel usando solo i risultati gia calcolati qui sotto.\n"
        "Spiega allineamento temporale, trend, possibili associazioni e limiti. Non affermare causalita forte.\n"
        "Rispondi in italiano con sezioni brevi: Allineamento, Trend, Lettura prudente, Limiti.\n\n"
        f"Domanda utente:\n{question}\n\n"
        f"Output calcolato:\n{factual_block}"
    )
    # COMMENTO: Restituisce la sintesi del modello.
    llm_start = now_ms()
    result = llm.complete_chat([SystemMessage(content="Sintetizza solo sui dati calcolati."), UserMessage(content=prompt)]).choices[0].message.content
    log_timing("library.compare_excel.llm", llm_start, years=len(common_years))
    log_timing("library.compare_excel.total", total_start, mode="llm", years=len(common_years))
    return result


def _compare_text_documents(question: str, query_mode: Literal["textual", "numeric", "hybrid"], relative_paths: list[str]) -> str:
    """Compare two textual documents through scoped retrieval."""
    total_start = now_ms()
    # COMMENTO: Recupera lo store.
    store = get_store()
    # COMMENTO: Normalizza i path.
    compare_paths = _normalize_compare_paths(relative_paths)
    # COMMENTO: Se non sono due, interrompe.
    if len(compare_paths) != 2:
        return "Per il confronto testuale servono esattamente due documenti distinti."
    # COMMENTO: Per documenti testuali evitiamo una modalita puramente numerica che filtrerebbe via i chunk utili.
    effective_mode = "textual" if query_mode == "numeric" else query_mode
    # COMMENTO: Recupera evidenze dal documento A.
    retrieval_a_start = now_ms()
    hits_a = store.semantic_search(question, top_k=5, analysis_mode=effective_mode, relative_path=compare_paths[0])
    log_timing("library.compare_text.retrieval_a", retrieval_a_start, hits=len(hits_a))
    # COMMENTO: Recupera evidenze dal documento B.
    retrieval_b_start = now_ms()
    hits_b = store.semantic_search(question, top_k=5, analysis_mode=effective_mode, relative_path=compare_paths[1])
    log_timing("library.compare_text.retrieval_b", retrieval_b_start, hits=len(hits_b))
    # COMMENTO: Se non ci sono evidenze utili, interrompe.
    if not hits_a and not hits_b:
        return "Non ho trovato evidenze sufficienti nei due documenti selezionati per un confronto testuale."
    # COMMENTO: Serializza il contesto del documento A.
    context_a = build_integrated_context(hits_a, max_chars=900) if hits_a else "Nessuna evidenza recuperata."
    # COMMENTO: Serializza il contesto del documento B.
    context_b = build_integrated_context(hits_b, max_chars=900) if hits_b else "Nessuna evidenza recuperata."
    # COMMENTO: Recupera il modello.
    llm = get_llm()
    # COMMENTO: Se manca il modello, restituisce le evidenze grezze.
    if llm is None:
        log_timing("library.compare_text.total", total_start, mode="no_llm", hits_a=len(hits_a), hits_b=len(hits_b))
        return (
            f"Confronto documentale tra {Path(compare_paths[0]).name} e {Path(compare_paths[1]).name}\n\n"
            f"Documento A\n{context_a}\n\nDocumento B\n{context_b}"
        )
    # COMMENTO: Costruisce il prompt di confronto testuale.
    prompt = (
        "Confronta due documenti usando solo le evidenze riportate sotto.\n"
        "Rispondi in italiano con sezioni brevi: Similarita, Differenze, Elementi distintivi, Limiti.\n"
        "Non inventare informazioni mancanti.\n\n"
        f"Domanda utente:\n{question}\n\n"
        f"Documento A: {Path(compare_paths[0]).name}\n{context_a}\n\n"
        f"Documento B: {Path(compare_paths[1]).name}\n{context_b}"
    )
    # COMMENTO: Restituisce la sintesi del modello.
    llm_start = now_ms()
    result = llm.complete_chat([SystemMessage(content="Confronta i documenti usando solo le evidenze fornite."), UserMessage(content=prompt)]).choices[0].message.content
    log_timing("library.compare_text.llm", llm_start, hits_a=len(hits_a), hits_b=len(hits_b))
    log_timing("library.compare_text.total", total_start, mode="llm", hits_a=len(hits_a), hits_b=len(hits_b))
    return result


def _answer_library_comparison(
    question: str,
    query_mode: Literal["textual", "numeric", "hybrid"],
    relative_paths: list[str] | None,
) -> str:
    """Route comparison requests to textual or tabular comparison."""
    # COMMENTO: Normalizza i path selezionati.
    compare_paths = _normalize_compare_paths(relative_paths)
    # COMMENTO: Se non abbiamo due file, interrompiamo.
    if len(compare_paths) != 2:
        return "Per confrontare due documenti devi selezionare esattamente due file distinti."
    # COMMENTO: Costruisce la mappa dei file in libreria.
    file_map = {item["relative_path"]: item for item in get_store().list_files()}
    # COMMENTO: Ricava i metadati del file A.
    file_a = file_map.get(compare_paths[0], {})
    # COMMENTO: Ricava i metadati del file B.
    file_b = file_map.get(compare_paths[1], {})
    # COMMENTO: Determina le estensioni.
    ext_a = str(file_a.get("extension") or Path(compare_paths[0]).suffix.lower()).lower()
    ext_b = str(file_b.get("extension") or Path(compare_paths[1]).suffix.lower()).lower()
    # COMMENTO: Se sono entrambi Excel, usa il confronto tabellare.
    if ext_a == ".xlsx" and ext_b == ".xlsx":
        return _compare_excel_documents(question, compare_paths)
    # COMMENTO: Se sono entrambi documenti testuali, usa il confronto RAG testuale.
    if ext_a in {".pdf", ".txt"} and ext_b in {".pdf", ".txt"}:
        return _compare_text_documents(question, query_mode, compare_paths)
    # COMMENTO: I confronti misti sono esclusi in questa prima versione.
    return (
        "In questa prima versione il confronto supporta solo coppie omogenee: PDF/TXT con PDF/TXT oppure XLSX con XLSX. "
        "Per confronti misti serve una logica dedicata."
    )


def _answer_library_question(
    question: str,
    query_mode: Literal["textual", "numeric", "hybrid"] = "hybrid",
    relative_path: str | None = None,
    compare_mode: bool = False,
    relative_paths: list[str] | None = None,
) -> dict[str, object]:
    """Handle the answer library question logic for this module."""
    # COMMENTO: Fornisce una risposta per library question.
    total_start = now_ms()
    fallback_used = False
    if compare_mode:
        result = _answer_library_comparison(question, query_mode, relative_paths)
        log_timing("library.ask.total", total_start, mode="comparison", query_mode=query_mode)
        return {
            "answer": result,
            "meta": {
                "mode": "comparison",
                "fallback_used": False,
                "elapsed_ms": round(now_ms() - total_start, 1),
                "estimated_seconds": 35 if query_mode == "hybrid" else 26,
            },
        }
    selected_docs = _normalize_library_paths(relative_path=relative_path, relative_paths=relative_paths)
    selected_doc = selected_docs[0] if len(selected_docs) == 1 else None
    selected_portal_docs = [item for item in selected_docs if str(item).startswith("portal::")]
    selected_questionnaire_docs = [item for item in selected_docs if str(item).startswith("questionnaire::")]
    selected_hub_docs = [item for item in selected_docs if not str(item).startswith("portal::") and not str(item).startswith("questionnaire::")]
    retrieval_start = now_ms()
    docs = search_integrated_context(
        question,
        top_k=6,
        query_mode=query_mode,
        relative_path=selected_doc,
        relative_paths=selected_docs if len(selected_docs) > 1 else None,
        include_local_docs=True,
        include_user_library=not selected_docs or bool(selected_hub_docs),
        include_portal_docs=not selected_docs or bool(selected_portal_docs),
        include_questionnaire_docs=not selected_docs or bool(selected_questionnaire_docs),
    )
    log_timing("library.ask.retrieval", retrieval_start, hits=len(docs), query_mode=query_mode, scoped=len(selected_docs))
    if not docs:
        return {
            "answer": (
                "Nessun documento interrogabile nella modalita selezionata. "
                "Carica file in Libreria, assegna la categoria corretta, abilita il flag RAG e seleziona un documento compatibile."
            ),
            "meta": {
                "mode": "empty",
                "fallback_used": False,
                "retrieval_hits": 0,
                "elapsed_ms": round(now_ms() - total_start, 1),
                "estimated_seconds": 8,
            },
        }

    context = build_integrated_context(docs, max_chars=850)
    llm = get_llm()
    semantic_store = get_semantic_layer_store()
    semantic_notes = [
        _serialize_semantic_config_for_prompt(
            semantic_store.get_document_config(source_key, profile="library"),
            label=f"Libreria | {Path(source_key).name if '::' not in source_key else source_key}",
        )
        for source_key in selected_docs[:4]
    ]
    semantic_block = "\n\n".join(note for note in semantic_notes if note)
    context_scope = (
        (
            "Documenti selezionati dall'utente:\n"
            + "\n".join(f"- {item}" for item in selected_docs)
            + "\n\n"
            + (f"Semantic layer delle fonti selezionate:\n{semantic_block}\n\n" if semantic_block else "")
            + "Contesto documentale dei soli documenti selezionati:\n"
        )
        if selected_docs
        else (
            (f"Semantic layer delle fonti selezionate:\n{semantic_block}\n\n" if semantic_block else "")
            + "Contesto documentale integrato (corpus locale QA-FRT + Libreria utente):\n"
        )
    )
    if llm is None:
        result = answer_document_question(question, query_mode, docs, None, context_scope + context)
        log_timing("library.ask.total", total_start, mode="no_llm", hits=len(docs), query_mode=query_mode)
        return {
            "answer": result,
            "meta": {
                "mode": "no_llm",
                "fallback_used": True,
                "retrieval_hits": len(docs),
                "elapsed_ms": round(now_ms() - total_start, 1),
                "estimated_seconds": 12,
            },
        }
    answer_start = now_ms()
    result = answer_document_question(question, query_mode, docs, llm, context_scope + context)
    fallback_used = "[fallback locale]" in str(result).lower()
    log_timing("library.ask.answer", answer_start, hits=len(docs), query_mode=query_mode)
    log_timing("library.ask.total", total_start, mode="llm", hits=len(docs), query_mode=query_mode)
    estimated_seconds = 18
    if query_mode == "numeric":
        estimated_seconds = 26
    elif query_mode == "hybrid":
        estimated_seconds = 32
    if len(selected_docs) > 1:
        estimated_seconds += min(16, len(selected_docs) * 3)
    return {
        "answer": result,
        "meta": {
            "mode": "llm",
            "fallback_used": fallback_used,
            "retrieval_hits": len(docs),
            "elapsed_ms": round(now_ms() - total_start, 1),
            "estimated_seconds": estimated_seconds,
        },
    }


def _sanitize_chat_output(text: str) -> str:
    """Remove internal technical appendices before exposing answers in chat UIs."""
    # COMMENTO: Rimuove appendici tecniche dall'output chat.
    raw = str(text or "").replace("\r\n", "\n").strip()
    if not raw:
        return ""
    markers = [
        "\n## Evidenze principali",
        "\n## Evidence",
        "\n## Analisi dati",
        "\n## Dati usati",
        "\nSQL usata:",
        "\nSintesi dei dati usati per la risposta:",
        "\n```sql",
        "\nQuery returned ",
    ]
    cut_positions = [raw.find(marker) for marker in markers if raw.find(marker) >= 0]
    if cut_positions:
        raw = raw[: min(cut_positions)].rstrip()
    return raw.strip()


def _safe_export_filename(value: str) -> str:
    """Convert a title into a filesystem-safe DOCX filename stem."""
    raw = re.sub(r"[^\w\- ]+", "", str(value or "").strip(), flags=re.UNICODE)
    compact = re.sub(r"\s+", "_", raw).strip("._")
    return compact[:80] or "risposta_qa_frt"


@app.post("/api/chat/export-docx")
def export_chat_answer_docx(payload: ChatExportRequest):
    """Export one chat answer as a DOCX attachment."""
    content = str(payload.content or "").strip()
    if not content:
        raise HTTPException(status_code=400, detail="Contenuto vuoto: impossibile generare il file Word.")

    document = Document()
    document.add_heading(str(payload.title or "Risposta QA-FRT"), level=1)
    document.add_paragraph(f"Origine: {str(payload.source or 'Q&A')}")

    for block in re.split(r"\n{2,}", content):
        cleaned = str(block or "").strip()
        if not cleaned:
            continue
        paragraph = document.add_paragraph()
        for line_index, line in enumerate(cleaned.splitlines()):
            text = str(line).strip()
            if not text:
                continue
            if line_index > 0:
                paragraph.add_run("\n")
            paragraph.add_run(text)

    output = io.BytesIO()
    document.save(output)
    output.seek(0)

    filename = f"{_safe_export_filename(payload.title)}.docx"
    return StreamingResponse(
        output,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def _is_report_control_command(prompt: str) -> bool:
    """Return whether the prompt is one of the built-in scoping flow commands."""
    # COMMENTO: Verifica se report control command.
    normalized = str(prompt or "").strip().lower()
    return normalized in {"1", "2", "3", "4", "yes", "y", "no", "n", "proceed", "confirm", "cancel"}


def _build_effective_report_prompt(prompt: str, selected_table_meta: dict[str, str] | None) -> str:
    """Attach selected-source context to natural-language report requests only."""
    # COMMENTO: Costruisce effective report prompt.
    meta = selected_table_meta or {}
    if _is_report_control_command(prompt) or not meta.get("table_name"):
        return prompt
    source_scope = (
        "Vincoli obbligatori:\n"
        "- Usa solo i dati del questionario locale QA-FRT e i documenti della Libreria locale.\n"
        "- Non usare tabelle enterprise esterne, data dictionary SQL Server, o tabelle Txx.\n"
        "- Se la sorgente e `qa_local_all`, lavora solo sulle tabelle curate del questionario locale.\n"
        "- Non introdurre anni, periodi o trend temporali se non esistono davvero nei dati selezionati.\n"
        "- Se servono evidenze documentali, usa solo il corpus QA locale e la Libreria locale.\n\n"
    )
    return (
        "Usa come sorgente primaria del report la seguente risorsa gia selezionata in interfaccia.\n"
        f"{source_scope}"
        f"Resource: {meta['table_name']}\n"
        f"Source: {meta.get('source', 'N/A')}\n"
        f"Description: {meta.get('description', '')}\n\n"
        f"Richiesta utente:\n{prompt}"
    )


def _resolve_project_artifact(path_value: str) -> Path:
    """Resolve a generated artifact path and reject anything outside the project root."""
    # COMMENTO: Gestisce resolve project artifact.
    raw_path = Path(str(path_value or "").strip())
    if not raw_path:
        raise HTTPException(status_code=400, detail="Percorso artefatto mancante")
    target = raw_path if raw_path.is_absolute() else Path.cwd() / raw_path
    try:
        resolved = target.resolve(strict=True)
        resolved.relative_to(Path.cwd().resolve())
    except Exception as exc:
        raise HTTPException(status_code=400, detail="Percorso artefatto non valido") from exc
    if not resolved.is_file():
        raise HTTPException(status_code=404, detail="Artefatto non trovato")
    return resolved


def _artifact_payload(path_value: str | None, file_name: str | None = None) -> dict[str, str] | None:
    """Return frontend-friendly metadata for a generated chart or report artifact."""
    # COMMENTO: Gestisce artifact payload.
    if not path_value:
        return None
    resolved = _resolve_project_artifact(path_value)
    name = str(file_name or resolved.name)
    return {
        "path": str(resolved),
        "filename": name,
        "url": f"/api/report-agent/artifact?path={resolved.as_posix()}",
    }


def _read_library_source_bytes(relative_path: str) -> tuple[bytes | None, str]:
    """Read one library source payload and return bytes plus file name."""
    # COMMENTO: Legge library source bytes.
    clean_path = str(relative_path or "").strip()
    if clean_path.startswith("portal::"):
        try:
            document_id = int(clean_path.split("portal::", 1)[1])
            body, payload = get_portal_store().get_document_bytes(document_id)
            return body, str(payload.get("file_name") or f"{document_id}.bin")
        except Exception:
            return None, ""
    if clean_path.startswith("questionnaire::"):
        try:
            document_id = int(clean_path.split("questionnaire::", 1)[1])
            body, payload = get_questionnaire_store().get_document_bytes(document_id)
            return body, str(payload.get("file_name") or f"{document_id}.bin")
        except Exception:
            return None, ""
    body = get_store().read_file_bytes(clean_path)
    return body, Path(clean_path).name if body is not None else ""


def _build_competenze_semantic_suggestions(relative_path: str) -> dict[str, object]:
    """Build lightweight semantic-layer suggestions from the selected source."""
    # COMMENTO: Costruisce semantic suggestions.
    body, file_name = _read_library_source_bytes(relative_path)
    suffix = Path(file_name or relative_path).suffix.lower()
    if body is None:
        return {"source_kind": "document", "sheets": [], "columns": {}, "preview_columns": []}
    if suffix != ".xlsx":
        return {"source_kind": "document", "sheets": [], "columns": {}, "preview_columns": []}
    try:
        workbook = pd.read_excel(io.BytesIO(body), sheet_name=None, nrows=30)
    except Exception:
        return {"source_kind": "tabular", "sheets": [], "columns": {}, "preview_columns": []}
    sheets = list(workbook.keys())
    columns_by_sheet: dict[str, list[str]] = {}
    for sheet_name, frame in workbook.items():
        columns_by_sheet[str(sheet_name)] = [str(column) for column in frame.columns]
    return {
        "source_kind": "tabular",
        "sheets": sheets,
        "columns": columns_by_sheet,
        "preview_columns": columns_by_sheet.get(sheets[0], []) if sheets else [],
    }


def _semantic_text(value: object) -> str:
    """Normalize one semantic-layer text value."""
    # COMMENTO: Normalizza testo semantic layer.
    return " ".join(str(value or "").replace("\r", " ").replace("\n", " ").split()).strip()


def _semantic_distinct_strings(values: object, limit: int = 60) -> list[str]:
    """Collect distinct normalized strings from one iterable."""
    # COMMENTO: Estrae stringhe distinte normalizzate.
    cleaned: list[str] = []
    if values is None:
        return cleaned
    try:
        iterator = list(values)
    except Exception:
        iterator = [values]
    for raw in iterator:
        value = _semantic_text(raw)
        if not value or value.lower() == "nan" or value in cleaned:
            continue
        cleaned.append(value)
        if len(cleaned) >= limit:
            break
    return cleaned


def _load_semantic_frame(source_key: str, selected_sheet: str = "") -> pd.DataFrame | None:
    """Load one Excel sheet for semantic-layer inspection."""
    # COMMENTO: Carica il foglio Excel configurato per semantic layer.
    body, file_name = _read_library_source_bytes(source_key)
    if body is None:
        return None
    suffix = Path(file_name or source_key).suffix.lower()
    if suffix != ".xlsx":
        return None
    try:
        workbook = pd.read_excel(io.BytesIO(body), sheet_name=None)
    except Exception:
        return None
    if not workbook:
        return None
    target_sheet = selected_sheet if selected_sheet in workbook else next(iter(workbook.keys()))
    frame = workbook.get(target_sheet)
    if frame is None:
        return None
    return frame.fillna("")


def _serialize_semantic_config_for_prompt(config: dict[str, object] | None, label: str) -> str:
    """Serialize a semantic-layer profile into a compact prompt note."""
    cfg = config or {}
    if not cfg or not cfg.get("configured"):
        return ""
    parts = [
        f"Profilo semantic layer: {label}",
        f"Tipo sorgente: {cfg.get('source_kind') or 'document'}",
    ]
    if cfg.get("primary_topic"):
        parts.append(f"Tema principale: {cfg.get('primary_topic')}")
    secondary = cfg.get("secondary_topics") or []
    if isinstance(secondary, list) and secondary:
        parts.append("Temi secondari: " + ", ".join(str(item) for item in secondary[:8]))
    if cfg.get("selected_sheet"):
        parts.append(f"Foglio principale: {cfg.get('selected_sheet')}")
    if cfg.get("grouping_column"):
        parts.append(f"Colonna raggruppamento: {cfg.get('grouping_column')}")
    if cfg.get("item_column"):
        parts.append(f"Colonna tema/oggetto: {cfg.get('item_column')}")
    if cfg.get("entity_column"):
        parts.append(f"Colonna ente/soggetto: {cfg.get('entity_column')}")
    if cfg.get("detail_column"):
        parts.append(f"Colonna dettaglio/testo: {cfg.get('detail_column')}")
    if cfg.get("notes"):
        parts.append(f"Istruzioni utili: {cfg.get('notes')}")
    return "\n".join(parts)


def _build_competenze_source_clusters(document_scope: str) -> dict[str, object]:
    """Build cluster/topic options for one competenze source."""
    # COMMENTO: Costruisce opzioni cluster/topic per la fonte competenze selezionata.
    raw_scope = str(document_scope or "local_docs").strip()
    if raw_scope == "local_docs":
        kb = get_local_kb()
        options = kb.get_cluster_options() if kb.is_available() else []
        return {
            "items": options,
            "label": "Cluster tecnologico",
            "helper": "Cluster della tassonomia locale QA-FRT derivata dal DB questionario 2025.",
            "summary_title": "Tecnologie associate",
            "mode": "local_docs",
        }
    if not raw_scope.startswith("doc::"):
        return {"items": [], "label": "Cluster o tema", "helper": "", "summary_title": "Dettagli associati", "mode": "external"}
    source_key = raw_scope.split("doc::", 1)[1].strip()
    config = get_semantic_layer_store().get_document_config(source_key, profile="competenze") or {}
    topics = _semantic_distinct_strings([config.get("primary_topic"), *(config.get("secondary_topics") or [])], limit=20)
    grouping_values: list[str] = []
    grouping_column = _semantic_text(config.get("grouping_column"))
    if grouping_column:
        frame = _load_semantic_frame(source_key, _semantic_text(config.get("selected_sheet")))
        if frame is not None and grouping_column in frame.columns:
            grouping_values = _semantic_distinct_strings(frame[grouping_column].tolist(), limit=80)
    items = grouping_values or topics
    if not items:
        fallback_label = Path(source_key).name if "::" not in source_key else source_key
        items = [fallback_label]
    return {
        "items": items,
        "label": "Cluster o dimensione del documento",
        "helper": (
            "Valori letti dal semantic layer del documento selezionato."
            if grouping_values
            else "Tema fallback della fonte selezionata."
        ),
        "summary_title": "Dettagli associati al documento",
        "mode": "external",
    }


def _build_competenze_source_descriptions(document_scope: str, cluster_label: str) -> dict[str, object]:
    """Build descriptions/details for one selected competenze source cluster."""
    # COMMENTO: Costruisce dettagli associati alla selezione corrente.
    raw_scope = str(document_scope or "local_docs").strip()
    safe_label = str(cluster_label or "").strip()
    if raw_scope == "local_docs":
        kb = get_local_kb()
        if not kb.is_available():
            return {"items": [], "summary": "", "summary_title": "Tecnologie associate"}
        items = kb.get_cluster_descriptions(safe_label)
        return {
            "items": items,
            "summary": " | ".join(str(item.get("technology") or "").strip() for item in items if str(item.get("technology") or "").strip()),
            "summary_title": "Tecnologie associate",
        }
    if not raw_scope.startswith("doc::"):
        return {"items": [], "summary": "", "summary_title": "Dettagli associati"}
    source_key = raw_scope.split("doc::", 1)[1].strip()
    config = get_semantic_layer_store().get_document_config(source_key, profile="competenze") or {}
    primary_topic = _semantic_text(config.get("primary_topic"))
    secondary_topics = _semantic_distinct_strings(config.get("secondary_topics") or [], limit=20)
    frame = _load_semantic_frame(source_key, _semantic_text(config.get("selected_sheet")))
    grouping_column = _semantic_text(config.get("grouping_column"))
    item_column = _semantic_text(config.get("item_column"))
    entity_column = _semantic_text(config.get("entity_column"))
    detail_column = _semantic_text(config.get("detail_column"))
    if frame is not None and grouping_column and grouping_column in frame.columns and safe_label:
        scoped = frame[frame[grouping_column].astype(str).map(_semantic_text) == safe_label]
        item_values = _semantic_distinct_strings(scoped[item_column].tolist(), limit=8) if item_column and item_column in scoped.columns else []
        entity_values = _semantic_distinct_strings(scoped[entity_column].tolist(), limit=8) if entity_column and entity_column in scoped.columns else []
        detail_values = _semantic_distinct_strings(scoped[detail_column].tolist(), limit=4) if detail_column and detail_column in scoped.columns else []
        summary = " | ".join(item_values or entity_values or [safe_label])
        items: list[dict[str, str]] = []
        for value in item_values:
            items.append({"technology": value, "description": ""})
        for value in detail_values:
            items.append({"technology": safe_label or "Dettaglio", "description": value})
        for value in entity_values:
            items.append({"technology": "Soggetto", "description": value})
        return {
            "items": items[:8],
            "summary": summary,
            "summary_title": "Dettagli associati al documento",
        }
    summary_parts = [part for part in [primary_topic, *secondary_topics] if part]
    items = []
    if primary_topic:
        items.append({"technology": primary_topic, "description": config.get("notes") or ""})
    for value in secondary_topics:
        items.append({"technology": value, "description": ""})
    if not items:
        fallback_name = Path(source_key).name if "::" not in source_key else source_key
        items.append({"technology": safe_label or fallback_name, "description": "Analisi diretta della fonte selezionata."})
        summary_parts = [safe_label or fallback_name]
    return {
        "items": items[:8],
        "summary": " | ".join(summary_parts),
        "summary_title": "Dettagli associati al documento",
    }


def _build_hub_library_catalog() -> list[dict[str, object]]:
    """Merge hub-local library files with user-portal repository documents."""
    # COMMENTO: Costruisce hub library catalog.
    competenze_configs = get_semantic_layer_store().list_document_configs(profile="competenze")
    library_configs = get_semantic_layer_store().list_document_configs(profile="library")
    items = []
    for row in get_store().list_files():
        source_key = str(row.get("relative_path") or "")
        competenze_config = competenze_configs.get(source_key)
        library_config = library_configs.get(source_key)
        items.append(
            dict(
                row,
                source_origin="hub_library",
                read_only=False,
                semantic_config=competenze_config or None,
                semantic_configured=bool(competenze_config and competenze_config.get("configured")),
                semantic_config_competenze=competenze_config or None,
                semantic_config_library=library_config or None,
                semantic_configured_competenze=bool(competenze_config and competenze_config.get("configured")),
                semantic_configured_library=bool(library_config and library_config.get("configured")),
            )
        )
    for row in get_portal_store().list_hub_sources():
        file_name = str(row.get("file_name") or row.get("title") or "documento")
        extension = Path(file_name).suffix.lower()
        analysis_mode = str(row.get("analysis_mode") or "textual")
        source_key = str(row.get("source_key") or f"portal::{row['id']}")
        competenze_config = competenze_configs.get(source_key)
        library_config = library_configs.get(source_key)
        items.append(
            {
                "relative_path": source_key,
                "folder": f"Utenti/{row.get('owner_name', 'N/A')}",
                "name": str(row.get("title") or file_name),
                "extension": extension,
                "size_bytes": int(row.get("size_bytes") or 0),
                "size_kb": float(row.get("size_kb") or 0),
                "enabled_for_rag": bool(row.get("enabled_for_rag", True)),
                "enabled_for_competenze_rag": bool(row.get("enabled_for_competenze_rag", False)),
                "in_gallery": False,
                "analysis_mode": analysis_mode,
                "analysis_mode_label": UserLibraryStore.get_analysis_label(analysis_mode),
                "source_origin": "portal_users",
                "read_only": True,
                "owner_name": str(row.get("owner_name") or ""),
                "owner_organization": str(row.get("owner_organization") or ""),
                "visibility": str(row.get("visibility") or "hub"),
                "document_kind": str(row.get("document_kind") or "document"),
                "bundle_name": str(row.get("bundle_name") or ""),
                "bundle_key": str(row.get("bundle_key") or ""),
                "file_family": str(row.get("file_family") or ""),
                "semantic_config": competenze_config or None,
                "semantic_configured": bool(competenze_config and competenze_config.get("configured")),
                "semantic_config_competenze": competenze_config or None,
                "semantic_config_library": library_config or None,
                "semantic_configured_competenze": bool(competenze_config and competenze_config.get("configured")),
                "semantic_configured_library": bool(library_config and library_config.get("configured")),
            }
        )
    for row in get_questionnaire_store().list_library_documents():
        file_name = str(row.get("file_name") or "documento")
        extension = Path(file_name).suffix.lower()
        source_key = str(row.get("source_key") or f"questionnaire::{row['id']}")
        competenze_config = competenze_configs.get(source_key)
        library_config = library_configs.get(source_key)
        items.append(
            {
                "relative_path": source_key,
                "folder": f"Questionari/{row.get('questionnaire_title', 'Questionario')}",
                "name": file_name,
                "extension": extension,
                "size_bytes": int(row.get("size_bytes") or 0),
                "size_kb": float(row.get("size_kb") or 0),
                "enabled_for_rag": bool(row.get("enabled_for_rag", True)),
                "enabled_for_competenze_rag": bool(row.get("enabled_for_competenze_rag", False)),
                "in_gallery": False,
                "analysis_mode": "textual",
                "analysis_mode_label": UserLibraryStore.get_analysis_label("textual"),
                "source_origin": "questionnaire_docs",
                "read_only": True,
                "owner_name": f"Utente {row.get('user_id')}",
                "owner_organization": str(row.get("questionnaire_title") or "Questionario"),
                "visibility": "hub",
                "document_kind": "questionnaire_upload",
                "bundle_name": "",
                "bundle_key": "",
                "file_family": "",
                "semantic_config": competenze_config or None,
                "semantic_configured": bool(competenze_config and competenze_config.get("configured")),
                "semantic_config_competenze": competenze_config or None,
                "semantic_config_library": library_config or None,
                "semantic_configured_competenze": bool(competenze_config and competenze_config.get("configured")),
                "semantic_configured_library": bool(library_config and library_config.get("configured")),
            }
        )
    return items


@app.get("/api/health")
def healthcheck() -> dict[str, str]:
    """Return a lightweight health status for the current service."""
    # COMMENTO: Gestisce healthcheck.
    return {"status": "ok"}


@app.get("/api/rag-index/items")
def list_rag_index_items() -> dict[str, object]:
    """List all manually indexable items for the hub settings page."""
    # COMMENTO: Restituisce l'elenco documenti indicizzabili manualmente.
    chunk_counts = _build_rag_chunk_count_map()
    registry = _load_rag_item_registry()
    items = [
        {
            **item,
            "chunk_count": int(chunk_counts.get(str(item.get("item_id") or ""), 0)),
            "index_state": str((registry.get(str(item.get("item_id") or ""), {}) or {}).get("state") or "pending"),
            "index_note": str((registry.get(str(item.get("item_id") or ""), {}) or {}).get("note") or ""),
        }
        for item in _build_rag_index_catalog()
    ]
    return {"items": items, "status": _serialize_rag_index_status()}


@app.get("/api/rag-index/status")
def get_rag_index_status() -> dict[str, object]:
    """Return the current manual indexing job status."""
    # COMMENTO: Restituisce lo stato corrente dell'indicizzazione manuale.
    return _serialize_rag_index_status()


@app.get("/api/rag-index/chunks")
def get_rag_index_chunks(
    item_id: str = Query(...),
    limit: int = Query(default=120, ge=1, le=400),
) -> dict[str, object]:
    """Return chunk rows for one selected indexable item."""
    # COMMENTO: Restituisce la tabella dei chunk per il documento selezionato.
    rows = _build_rag_chunk_rows(item_id=item_id, limit=limit)
    return {"item_id": item_id, "chunks": rows, "chunk_count": len(rows)}


@app.post("/api/rag-index/jobs")
def start_rag_index_job(payload: RagIndexStartRequest) -> dict[str, object]:
    """Start a background indexing job for selected or all items."""
    # COMMENTO: Avvia un job di indicizzazione manuale in background.
    available_items = _build_rag_index_catalog()
    available_map = {str(item.get("item_id") or ""): item for item in available_items}
    requested_ids = [str(item_id or "").strip() for item_id in (payload.item_ids or []) if str(item_id or "").strip()]
    selected_items = [available_map[item_id] for item_id in requested_ids if item_id in available_map]
    if not requested_ids:
        selected_items = list(available_items)
    if not selected_items:
        raise HTTPException(status_code=400, detail="Nessun documento selezionato per l'indicizzazione")
    with _rag_index_lock:
        running = bool(_rag_index_state.get("running"))
        started_at = float(_rag_index_state.get("started_at") or 0.0)
        if running and (time.time() - started_at) < 20:
            raise HTTPException(status_code=409, detail="Indicizzazione gia in corso")
        job_id = uuid4().hex
        _rag_index_state["running"] = True
        _rag_index_state["job_id"] = job_id
        _rag_index_state["started_at"] = time.time()
        _rag_index_state["finished_at"] = 0.0
        _rag_index_state["active_item_id"] = ""
        _rag_index_state["active_item_label"] = ""
        _rag_index_state["selected_item_ids"] = [str(item.get("item_id") or "") for item in selected_items]
        _rag_index_state["completed_item_ids"] = []
        _rag_index_state["warning_items"] = []
        _rag_index_state["failed_items"] = []
        _rag_index_state["total_items"] = len(selected_items)
        _rag_index_state["durations"] = []
    threading.Thread(
        target=_run_rag_index_job,
        args=(job_id, selected_items),
        name=f"rag-index-job-{job_id[:8]}",
        daemon=True,
    ).start()
    return _serialize_rag_index_status()


@app.get("/api/competenze/clusters")
def get_clusters() -> dict[str, list[str]]:
    """Return the clusters."""
    # COMMENTO: Restituisce clusters.
    try:
        kb = get_local_kb()
        options = kb.get_cluster_options() if kb.is_available() else []
        return {"items": options}
    except Exception as exc:
        raise HTTPException(
            status_code=500, detail=f"Errore nel caricamento cluster: {exc}"
        ) from exc


@app.get("/api/competenze/source-clusters")
def get_competenze_source_clusters(document_scope: str = Query(default="local_docs")) -> dict[str, object]:
    """Return cluster/topic options for the selected competenze source."""
    # COMMENTO: Restituisce opzioni cluster/topic per la fonte selezionata.
    try:
        return _build_competenze_source_clusters(document_scope)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Errore nel caricamento opzioni sorgente: {exc}") from exc


@app.get("/api/competenze/clusters/{cluster_label}/descriptions")
def get_cluster_descriptions(cluster_label: str) -> dict[str, list[dict[str, str]]]:
    """Return the cluster descriptions."""
    # COMMENTO: Restituisce cluster descriptions.
    try:
        kb = get_local_kb()
        if not kb.is_available():
            return {"items": []}
        return {"items": kb.get_cluster_descriptions(cluster_label)}
    except Exception as exc:
        raise HTTPException(
            status_code=500, detail=f"Errore nel caricamento descrizioni cluster: {exc}"
        ) from exc


@app.get("/api/competenze/source-clusters/details")
def get_competenze_source_cluster_descriptions(
    document_scope: str = Query(default="local_docs"),
    cluster_label: str = Query(default=""),
) -> dict[str, object]:
    """Return details for one selected competenze source cluster/topic."""
    # COMMENTO: Restituisce dettagli per la selezione corrente della fonte competenze.
    try:
        return _build_competenze_source_descriptions(document_scope, cluster_label)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Errore nel caricamento dettagli sorgente: {exc}") from exc


@app.post("/api/competenze/ask")
def ask_competenze(payload: QuestionRequest) -> dict[str, object]:
    """Handle the competenze."""
    # COMMENTO: Gestisce la richiesta per competenze.
    total_start = now_ms()
    result = get_runtime_executor().invoke({"input": payload.question, "cluster": payload.cluster, "document_scope": payload.document_scope})
    answer = _sanitize_chat_output(result.get("output", "") if isinstance(result, dict) else str(result))
    estimated_seconds = 18 if payload.document_scope == "local_docs" else 28
    return {
        "answer": answer,
        "meta": {
            "fallback_used": "[fallback locale]" in answer.lower(),
            "elapsed_ms": round(now_ms() - total_start, 1),
            "estimated_seconds": estimated_seconds,
        },
    }


@app.post("/api/competenze/guided")
def ask_guided_competenze(payload: GuidedQuestionRequest) -> dict[str, object]:
    """Handle the guided competenze."""
    # COMMENTO: Gestisce la richiesta per guided competenze.
    total_start = now_ms()
    runtime = get_runtime_executor().runtime
    answer = runtime.guided_answer(payload.cluster, payload.objective_key, document_scope=payload.document_scope)
    clean_answer = _sanitize_chat_output(answer)
    estimated_seconds = 28 if payload.document_scope == "local_docs" else 38
    return {
        "answer": clean_answer,
        "meta": {
            "fallback_used": "[fallback locale]" in clean_answer.lower(),
            "elapsed_ms": round(now_ms() - total_start, 1),
            "estimated_seconds": estimated_seconds,
        },
    }


@app.get("/api/library/folders")
def list_library_folders() -> dict[str, list[str]]:
    """List the library folders."""
    # COMMENTO: Elenca library folders.
    return {"items": get_store().list_folders()}


@app.post("/api/library/folders")
def create_library_folder(payload: FolderCreateRequest) -> dict[str, bool | str]:
    """Create the library folder."""
    # COMMENTO: Crea library folder.
    created = get_store().create_folder(payload.name)
    if not created:
        raise HTTPException(status_code=400, detail="Nome cartella non valido")
    return {"ok": True, "name": payload.name}


@app.get("/api/library/files")
def list_library_files() -> dict[str, list[dict[str, object]]]:
    """List the library files."""
    # COMMENTO: Elenca library files.
    return {"items": _build_hub_library_catalog()}


@app.get("/api/analytics/datasets", response_model=AnalyticsDatasetListResponse)
def list_analytics_datasets() -> AnalyticsDatasetListResponse:
    """List uploaded analytics datasets."""
    # COMMENTO: Elenca i dataset caricati nell'area analitica.
    return AnalyticsDatasetListResponse(items=list_uploaded_datasets())


@app.post("/api/analytics/datasets/upload", response_model=AnalyticsDatasetDetailResponse)
async def upload_analytics_dataset(file: UploadFile = File(...)) -> AnalyticsDatasetDetailResponse:
    """Upload one analytics dataset and return preview plus descriptive statistics."""
    # COMMENTO: Carica un dataset analitico e restituisce preview e statistiche descrittive.
    body = await file.read()
    try:
        item = save_uploaded_dataset(file.filename or "dataset.bin", body)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return AnalyticsDatasetDetailResponse(item=item)


@app.get("/api/analytics/datasets/{dataset_id}", response_model=AnalyticsDatasetDetailResponse)
def analytics_dataset_detail(dataset_id: str) -> AnalyticsDatasetDetailResponse:
    """Return the full payload for one uploaded analytics dataset."""
    # COMMENTO: Restituisce il payload completo di un dataset analitico.
    try:
        item = get_uploaded_dataset(dataset_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return AnalyticsDatasetDetailResponse(item=item)


@app.post("/api/analytics/datasets/{dataset_id}/analysis", response_model=AnalyticsDatasetAnalysisResponse)
def analytics_dataset_analysis(dataset_id: str, payload: AnalyticsDatasetAnalysisRequest) -> AnalyticsDatasetAnalysisResponse:
    """Return filtered analytics, KPIs, insights, and paginated rows for one dataset."""
    # COMMENTO: Restituisce analisi KPI, insight e tabella filtrata per il dataset richiesto.
    try:
        item = get_dataset_analysis(
            dataset_id,
            filters=payload.filters,
            page=payload.page,
            page_size=payload.page_size,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return AnalyticsDatasetAnalysisResponse(item=item)


@app.post("/api/analytics/datasets/{dataset_id}/ask", response_model=AnalyticsQuestionResponse)
def analytics_dataset_qa(dataset_id: str, payload: AnalyticsQuestionRequest) -> AnalyticsQuestionResponse:
    """Return a grounded answer about the selected dataset and active filters."""
    try:
        analysis = get_dataset_analysis(
            dataset_id,
            filters=payload.filters,
            page=1,
            page_size=25,
            include_advanced=False,
            include_linking=False,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    result = answer_analytics_question(payload.question, analysis)
    return AnalyticsQuestionResponse(
        answer=str(result.get("answer") or ""),
        suggestions=[str(item) for item in (result.get("suggestions") or []) if str(item).strip()],
    )


@app.post("/api/library/upload")
async def upload_library_files(
    folder: str = Form("/"),
    analysis_mode: Literal["textual", "numeric", "hybrid"] = Form("textual"),
    files: list[UploadFile] = File(...),
) -> dict[str, list[str]]:
    """Upload the library files."""
    # COMMENTO: Carica library files.
    store = get_store()
    payloads: list[_UploadBuffer] = []
    for item in files:
        body = await item.read()
        payloads.append(_UploadBuffer(item.filename or "upload.bin", body))
    saved = store.save_uploads(payloads, folder=folder, analysis_mode=analysis_mode)
    _warm_local_rag_indexes()
    return {"items": saved}


@app.post("/api/library/file/rag")
def toggle_library_rag(payload: ToggleRagRequest) -> dict[str, bool]:
    """Toggle the library rag."""
    # COMMENTO: Attiva o disattiva library rag.
    if str(payload.relative_path or "").startswith("portal::"):
        try:
            document_id = int(str(payload.relative_path).split("portal::", 1)[1])
        except Exception as exc:
            raise HTTPException(status_code=400, detail="Documento portale non valido") from exc
        get_portal_store().set_hub_rag_enabled(document_id, payload.enabled)
        get_portal_store().audit_event("portal_document_rag_permission_change", None, "hub", outcome="success", subject_type="document", subject_id=document_id, metadata={"enabled_for_hub_rag": payload.enabled})  # Registra il cambio di permesso operativo sul documento utente lato Hub.
        clear_report_agent_source_caches()
        _warm_local_rag_indexes()
        return {"ok": True}
    if str(payload.relative_path or "").startswith("questionnaire::"):
        try:
            document_id = int(str(payload.relative_path).split("questionnaire::", 1)[1])
        except Exception as exc:
            raise HTTPException(status_code=400, detail="Documento questionario non valido") from exc
        get_questionnaire_store().set_library_rag_enabled(document_id, payload.enabled)
        _warm_local_rag_indexes()
        return {"ok": True}
    get_store().set_doc_enabled(payload.relative_path, payload.enabled)
    _warm_local_rag_indexes()
    return {"ok": True}


@app.post("/api/library/file/competenze-rag")
def toggle_library_competenze_rag(payload: ToggleRagRequest) -> dict[str, bool]:
    """Toggle the competenze rag."""
    # COMMENTO: Attiva o disattiva competenze rag.
    if str(payload.relative_path or "").startswith("portal::"):
        try:
            document_id = int(str(payload.relative_path).split("portal::", 1)[1])
        except Exception as exc:
            raise HTTPException(status_code=400, detail="Documento portale non valido") from exc
        get_portal_store().set_competenze_rag_enabled(document_id, payload.enabled)
        _warm_local_rag_indexes()
        return {"ok": True}
    if str(payload.relative_path or "").startswith("questionnaire::"):
        try:
            document_id = int(str(payload.relative_path).split("questionnaire::", 1)[1])
        except Exception as exc:
            raise HTTPException(status_code=400, detail="Documento questionario non valido") from exc
        get_questionnaire_store().set_competenze_rag_enabled(document_id, payload.enabled)
        _warm_local_rag_indexes()
        return {"ok": True}
    get_store().set_doc_competenze_enabled(payload.relative_path, payload.enabled)
    _warm_local_rag_indexes()
    return {"ok": True}


@app.post("/api/library/file/semantic-config")
def save_library_semantic_config(payload: SemanticLayerConfigRequest) -> dict[str, object]:
    """Save semantic-layer configuration for one selected source and profile."""
    config = get_semantic_layer_store().save_document_config(
        payload.source_key,
        {
            "source_key": payload.source_key,
            "profile": payload.profile,
            "source_kind": payload.source_kind,
            "primary_topic": payload.primary_topic,
            "secondary_topics": payload.secondary_topics,
            "selected_sheet": payload.selected_sheet,
            "grouping_column": payload.grouping_column,
            "item_column": payload.item_column,
            "entity_column": payload.entity_column,
            "detail_column": payload.detail_column,
            "notes": payload.notes,
        },
        profile=payload.profile,
    )
    return {"ok": True, "config": config}


@app.get("/api/library/file/semantic-config/suggestions")
def get_library_semantic_config_suggestions(
    relative_path: str = Query(...),
    profile: Literal["library", "competenze"] = Query(default="competenze"),
) -> dict[str, object]:
    """Return semantic-layer suggestions and the stored profile config for one source."""
    return {
        "item": _build_competenze_semantic_suggestions(relative_path),
        "config": get_semantic_layer_store().get_document_config(relative_path, profile=profile),
        "profile": profile,
    }


@app.post("/api/library/file/competenze-config")
def save_library_competenze_config(payload: SemanticLayerConfigRequest) -> dict[str, object]:
    """Save semantic-layer configuration for one competenze source."""
    # COMMENTO: Salva competenze config.
    config = get_semantic_layer_store().save_document_config(
        payload.source_key,
        {
            "source_key": payload.source_key,
            "profile": "competenze",
            "source_kind": payload.source_kind,
            "primary_topic": payload.primary_topic,
            "secondary_topics": payload.secondary_topics,
            "selected_sheet": payload.selected_sheet,
            "grouping_column": payload.grouping_column,
            "item_column": payload.item_column,
            "entity_column": payload.entity_column,
            "detail_column": payload.detail_column,
            "notes": payload.notes,
        },
        profile="competenze",
    )
    return {"ok": True, "config": config}


@app.get("/api/library/file/competenze-config/suggestions")
def get_library_competenze_config_suggestions(relative_path: str = Query(...)) -> dict[str, object]:
    """Return semantic-layer suggestions for one selected source."""
    # COMMENTO: Restituisce competenze config suggestions.
    return {
        "item": _build_competenze_semantic_suggestions(relative_path),
        "config": get_semantic_layer_store().get_document_config(relative_path, profile="competenze"),
        "profile": "competenze",
    }


@app.post("/api/library/file/gallery")
def toggle_library_gallery(payload: ToggleGalleryRequest) -> dict[str, bool]:
    """Toggle the library gallery."""
    # COMMENTO: Attiva o disattiva library gallery.
    if str(payload.relative_path or "").startswith("portal::"):
        raise HTTPException(status_code=403, detail="I documenti utenti non usano la gallery Hub")
    get_store().set_doc_in_gallery(payload.relative_path, payload.in_gallery)
    return {"ok": True}


@app.post("/api/library/file/mode")
def set_library_file_mode(payload: SetAnalysisModeRequest) -> dict[str, bool]:
    """Set the library file mode."""
    # COMMENTO: Imposta library file mode.
    if str(payload.relative_path or "").startswith("portal::"):
        raise HTTPException(status_code=403, detail="La categoria analitica dei documenti utenti si modifica nel portale")
    get_store().set_doc_mode(payload.relative_path, payload.analysis_mode)
    return {"ok": True}


@app.get("/api/library/file/preview")
def preview_library_file(relative_path: str = Query(...)) -> dict[str, str]:
    """Preview the library file."""
    # COMMENTO: Mostra un'anteprima di library file.
    if str(relative_path or "").startswith("portal::"):
        try:
            document_id = int(str(relative_path).split("portal::", 1)[1])
        except Exception as exc:
            raise HTTPException(status_code=400, detail="Documento portale non valido") from exc
        preview = get_portal_store().read_document_preview(document_id, max_chars=3500)
        return {"preview": preview}
    if str(relative_path or "").startswith("questionnaire::"):
        try:
            document_id = int(str(relative_path).split("questionnaire::", 1)[1])
        except Exception as exc:
            raise HTTPException(status_code=400, detail="Documento questionario non valido") from exc
        preview = get_questionnaire_store().read_document_preview(document_id, max_chars=3500)
        return {"preview": preview}
    preview = get_store().read_preview_text(relative_path, max_chars=3500)
    return {"preview": preview}


@app.get("/api/library/file/download")
def download_library_file(relative_path: str = Query(...)):
    """Download the library file."""
    # COMMENTO: Scarica library file.
    if str(relative_path or "").startswith("portal::"):
        try:
            document_id = int(str(relative_path).split("portal::", 1)[1])
        except Exception as exc:
            raise HTTPException(status_code=400, detail="Documento portale non valido") from exc
        payload_bytes, payload = get_portal_store().get_document_bytes(document_id)  # Legge e decifra in memoria il file utente referenziato dalla libreria Hub.
        return Response(content=payload_bytes, media_type=str(payload.get("mime_type") or "application/octet-stream"), headers={"Content-Disposition": f"attachment; filename={payload['file_name']}"})  # Restituisce il contenuto senza esporre direttamente il file cifrato a riposo.
    if str(relative_path or "").startswith("questionnaire::"):
        try:
            document_id = int(str(relative_path).split("questionnaire::", 1)[1])
        except Exception as exc:
            raise HTTPException(status_code=400, detail="Documento questionario non valido") from exc
        payload_bytes, payload = get_questionnaire_store().get_document_bytes(document_id)
        return Response(content=payload_bytes, media_type=str(payload.get("mime_type") or "application/octet-stream"), headers={"Content-Disposition": f"attachment; filename={payload['file_name']}"})
    target = get_store()._resolve_rel_path(relative_path)
    if target is None or not target.exists() or not target.is_file():
        raise HTTPException(status_code=404, detail="File non trovato")
    return FileResponse(path=target, filename=target.name)


@app.get("/api/library/bundle/download")
def download_library_bundle(bundle_key: str = Query(...)):
    """Download one user bundle as a zip archive."""
    # COMMENTO: Scarica un fascicolo utenti della libreria Hub come archivio ZIP.
    try:
        payload_bytes, file_name = get_portal_store().build_bundle_zip(bundle_key)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    # COMMENTO: Restituisce lo ZIP generato in memoria.
    return Response(
        content=payload_bytes,
        media_type="application/zip",
        headers={"Content-Disposition": f"attachment; filename={file_name}"},
    )


@app.delete("/api/library/file")
def delete_library_file(relative_path: str = Query(...)) -> dict[str, bool]:
    """Delete the library file."""
    # COMMENTO: Elimina library file.
    if str(relative_path or "").startswith("portal::"):
        raise HTTPException(status_code=403, detail="I documenti utenti sono di sola lettura nel lato Hub")
    deleted = get_store().delete_file(relative_path)
    if not deleted:
        raise HTTPException(
            status_code=404, detail="File non trovato o eliminazione fallita"
        )
    return {"ok": True}


@app.post("/api/library/ask", response_model=LibraryAnswerResponse)
def ask_library(payload: LibraryQuestionRequest) -> LibraryAnswerResponse:
    """Handle the library."""
    # COMMENTO: Gestisce la richiesta per library.
    result = _answer_library_question(
        payload.question,
        payload.query_mode,
        payload.relative_path,
        payload.compare_mode,
        payload.relative_paths,
    )
    return LibraryAnswerResponse(
        answer=_sanitize_chat_output(str(result.get("answer") or "")),
        meta=result.get("meta") if isinstance(result, dict) else None,
    )


@app.get("/api/report-agent/sources", response_model=ReportAgentSourceResponse)
def get_report_agent_sources() -> ReportAgentSourceResponse:
    """Return local QA and library sources exposed to the report agent."""
    # COMMENTO: Restituisce report agent sources.
    return ReportAgentSourceResponse(
        sources_version=get_report_agent_sources_version(),
        items=list_report_agent_tables(),
    )


@app.post("/api/report-agent/sources/refresh")
def refresh_report_agent_sources() -> dict[str, str]:
    """Clear cached source snapshots so the next fetch sees current files and tables."""
    # COMMENTO: Aggiorna report agent sources.
    clear_report_agent_source_caches()
    return {"status": "ok", "sources_version": get_report_agent_sources_version()}


@app.get("/api/report-agent/session/new", response_model=ReportAgentSessionResponse)
@app.post("/api/report-agent/session/new", response_model=ReportAgentSessionResponse)
def create_report_agent_session() -> ReportAgentSessionResponse:
    """Create a fresh report-agent session id for the React client."""
    # COMMENTO: Crea report agent session.
    return ReportAgentSessionResponse(chat_id=str(uuid4()))


@app.post("/api/report-agent/session/reset")
def clear_report_session(payload: ReportAgentResetRequest) -> dict[str, bool]:
    """Reset the orchestrator state for the given report-agent session."""
    # COMMENTO: Azzera report session.
    reset_report_agent_session(payload.chat_id)
    return {"ok": True}


@app.post("/api/report-agent/message")
def post_report_agent_message(payload: ReportAgentMessageRequest) -> dict[str, object]:
    """Handle one report-agent turn and return chat-safe artifact metadata."""
    # COMMENTO: Invia report agent message.
    prompt = str(payload.user_message or "").strip()
    if not prompt:
        raise HTTPException(status_code=400, detail="Messaggio report vuoto")

    effective_prompt = _build_effective_report_prompt(prompt, payload.selected_table_meta)
    if report_agent_should_generate_in_background(payload.chat_id, prompt):
        task = _create_report_task(payload.chat_id)
        task_id = str(task["task_id"])

        def _run_report_job() -> None:
            _update_report_task(task_id, status="running", progress=5, message="Generazione del report avviata...")
            try:
                result = run_report_agent_generation(
                    chat_id=payload.chat_id,
                    use_default_prompt=payload.use_default_prompt,
                    progress_callback=lambda progress, message: _update_report_task(
                        task_id,
                        status="running",
                        progress=int(progress),
                        message=str(message),
                    ),
                )
                report_artifact = _artifact_payload(
                    str(result.get("report_path") or "").strip() or None,
                    str(result.get("report_filename") or "").strip() or None,
                )
                if result.get("status") == "success":
                    _update_report_task(
                        task_id,
                        status="completed",
                        progress=100,
                        message="Report generato correttamente.",
                        result={
                            "message": _sanitize_chat_output(str(result.get("message") or "Report completato.")),
                            "agent_status": str(result.get("agent_status") or "completed"),
                            "report": report_artifact,
                        },
                        error=None,
                    )
                else:
                    _update_report_task(
                        task_id,
                        status="failed",
                        progress=100,
                        message=str(result.get("message") or "Generazione del report non riuscita."),
                        error=str(result.get("message") or "Generazione del report non riuscita."),
                    )
            except Exception as exc:
                _update_report_task(
                    task_id,
                    status="failed",
                    progress=100,
                    message=f"Errore durante la generazione del report: {exc}",
                    error=str(exc),
                )

        threading.Thread(target=_run_report_job, name=f"report-agent-{task_id}", daemon=True).start()
        return {
            "message": (
                "## Generazione Del Report Avviata\n\n"
                "Il report finale e in elaborazione in background. "
                "Puoi restare su questa conversazione: il progresso verra aggiornato automaticamente."
            ),
            "agent_status": "generating",
            "report": None,
            "task_id": task_id,
            "task_status": "pending",
        }

    result = run_report_agent_message(
        chat_id=payload.chat_id,
        user_message=effective_prompt,
        use_default_prompt=payload.use_default_prompt,
    )
    if (
        payload.auto_confirm_generation
        and prompt == "4"
        and result.get("agent_status") == "awaiting_confirmation"
    ):
        result = run_report_agent_message(
            chat_id=payload.chat_id,
            user_message="yes",
            use_default_prompt=payload.use_default_prompt,
        )

    report_artifact = _artifact_payload(
        str(result.get("report_path") or "").strip() or None,
        str(result.get("report_filename") or "").strip() or None,
    )
    return {
        "message": _sanitize_chat_output(str(result.get("message") or "Nessuna risposta restituita.")),
        "agent_status": str(result.get("agent_status") or "idle"),
        "report": report_artifact,
    }


@app.get("/api/report-agent/tasks/{task_id}", response_model=ReportAgentTaskResponse)
def get_report_agent_task(task_id: str) -> ReportAgentTaskResponse:
    """Return the current status of one background report generation task."""
    # COMMENTO: Restituisce stato task report agent.
    task = _get_report_task(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Task report non trovato")
    return ReportAgentTaskResponse(**task)


@app.get("/api/report-agent/chart-builder")
def fetch_chart_builder_metadata(resource_name: str = Query(...)) -> dict[str, object]:
    """Return datasets and inferred roles for the selected report-agent source."""
    # COMMENTO: Recupera chart builder metadata.
    return get_chart_builder_metadata(resource_name)


@app.post("/api/report-agent/chart/quick")
def create_quick_report_chart(payload: ReportAgentChartRequest) -> dict[str, object]:
    """Generate a prompt-driven local chart for the selected report source."""
    # COMMENTO: Crea quick report chart.
    result = generate_native_report_agent_chart(payload.resource_name, payload.prompt)
    chart_artifact = _artifact_payload(
        str(result.get("path") or "").strip() or None,
        str(result.get("file_name") or "").strip() or None,
    ) if result.get("status") == "success" else None
    return {
        **result,
        "chart": chart_artifact,
    }


@app.post("/api/report-agent/chart/configurable")
def create_configurable_report_chart(payload: ReportAgentConfigurableChartRequest) -> dict[str, object]:
    """Generate a deterministic chart from the explicit builder configuration."""
    # COMMENTO: Crea configurable report chart.
    result = generate_configurable_chart(payload.resource_name, payload.chart_config)
    chart_artifact = _artifact_payload(
        str(result.get("path") or "").strip() or None,
        str(result.get("file_name") or "").strip() or None,
    ) if result.get("status") == "success" else None
    return {
        **result,
        "chart": chart_artifact,
    }


@app.get("/api/report-agent/artifact")
def download_report_agent_artifact(path: str = Query(...)):
    """Serve a generated chart or report artifact inside the project workspace."""
    # COMMENTO: Scarica report agent artifact.
    resolved = _resolve_project_artifact(path)
    return FileResponse(path=resolved, filename=resolved.name)


@app.get("/api/questionnaires")
def questionnaires(requester_role: Literal["hub", "user"] = Query(default="hub"), requester_user_id: int | None = Query(default=None)) -> dict[str, object]:
    """List questionnaires for hub or portal users."""
    # COMMENTO: Elenca questionari per Hub o utente.
    return {"items": get_questionnaire_store().list_questionnaires(requester_role=requester_role, user_id=requester_user_id)}


@app.get("/api/questionnaires/{questionnaire_id}")
def questionnaire_detail(questionnaire_id: int, requester_user_id: int | None = Query(default=None)) -> dict[str, object]:
    """Return one questionnaire and current user submission if available."""
    # COMMENTO: Restituisce dettaglio questionario con eventuale submission utente.
    store = get_questionnaire_store()
    item = store.get_questionnaire(questionnaire_id)
    if item is None:
        raise HTTPException(status_code=404, detail="Questionario non trovato")
    submission = store.get_submission(questionnaire_id, requester_user_id) if requester_user_id is not None else None
    return {"item": item, "submission": submission}


@app.post("/api/questionnaires/{questionnaire_id}/support-documents")
async def questionnaire_support_documents_upload(questionnaire_id: int, request: Request) -> dict[str, object]:
    """Upload support documents linked to one questionnaire."""
    # COMMENTO: Carica documenti di supporto per la compilazione del questionario.
    form = await request.form()
    uploaded_files: list[dict[str, object]] = []
    for _, value in form.multi_items():
        if not hasattr(value, "filename"):
            continue
        body = await value.read()
        uploaded_files.append(
            {
                "file_name": value.filename or "support.bin",
                "mime_type": getattr(value, "content_type", "") or "",
                "size_bytes": len(body),
                "body": body,
            }
        )
    try:
        documents = get_questionnaire_store().add_support_documents(questionnaire_id, uploaded_files)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"items": documents}


@app.delete("/api/questionnaires/{questionnaire_id}/support-documents/{document_id}")
def questionnaire_support_document_delete(questionnaire_id: int, document_id: int) -> dict[str, bool]:
    """Delete one questionnaire support document."""
    # COMMENTO: Elimina un documento di supporto del questionario.
    deleted = get_questionnaire_store().delete_support_document(questionnaire_id, document_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Documento di supporto non trovato")
    return {"ok": True}


@app.get("/api/questionnaires/{questionnaire_id}/support-documents/{document_id}/download")
def questionnaire_support_document_download(questionnaire_id: int, document_id: int) -> Response:
    """Download one questionnaire support document."""
    # COMMENTO: Scarica un documento di supporto collegato al questionario.
    try:
        payload_bytes, payload = get_questionnaire_store().get_support_document_bytes(questionnaire_id, document_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    filename = str(payload.get("file_name") or f"questionnaire_support_{document_id}")
    mime_type = str(payload.get("mime_type") or "application/octet-stream")
    return Response(content=payload_bytes, media_type=mime_type, headers={"Content-Disposition": f'attachment; filename="{filename}"'})


@app.post("/api/questionnaires")
def questionnaire_save(payload: QuestionnaireSaveRequest) -> dict[str, object]:
    """Create or update one questionnaire."""
    # COMMENTO: Salva una bozza o aggiorna un questionario.
    try:
        item = get_questionnaire_store().save_questionnaire(payload.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"item": item}


@app.post("/api/questionnaires/ai-suggestions")
def questionnaire_ai_suggestions(payload: QuestionnaireSuggestionRequest) -> dict[str, object]:
    """Generate optional AI follow-up suggestions for one questionnaire draft."""
    questionnaire = dict(payload.questionnaire or {})
    if not questionnaire.get("sections"):
        raise HTTPException(status_code=400, detail="Aggiungi almeno una sezione prima di chiedere suggerimenti AI.")
    item = generate_survey_suggestions(questionnaire, focus_prompt=payload.focus_prompt, llm=get_llm())
    return {"item": item}


@app.post("/api/questionnaires/{questionnaire_id}/publish")
def questionnaire_publish(questionnaire_id: int) -> dict[str, object]:
    """Publish one questionnaire."""
    # COMMENTO: Pubblica il questionario rendendolo visibile agli utenti.
    try:
        item = get_questionnaire_store().set_status(questionnaire_id, "published")
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"item": item}


@app.delete("/api/questionnaires/{questionnaire_id}")
def questionnaire_delete(questionnaire_id: int) -> dict[str, bool]:
    """Delete one questionnaire and related data."""
    # COMMENTO: Elimina il questionario e tutti i dati collegati.
    deleted = get_questionnaire_store().delete_questionnaire(questionnaire_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Questionario non trovato")
    return {"ok": True}


@app.get("/api/questionnaires/{questionnaire_id}/stats")
def questionnaire_stats(questionnaire_id: int) -> dict[str, object]:
    """Return questionnaire statistics."""
    # COMMENTO: Restituisce statistiche base stile forms.
    try:
        return {"item": get_questionnaire_store().get_stats(questionnaire_id)}
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.get("/api/questionnaires/{questionnaire_id}/responses/export")
def questionnaire_export(questionnaire_id: int) -> Response:
    """Export questionnaire responses as csv."""
    # COMMENTO: Esporta le risposte del questionario in CSV.
    try:
        questionnaire = get_questionnaire_store().get_questionnaire(questionnaire_id)
        if questionnaire is None:
            raise ValueError("Questionario non trovato.")
        payload = get_questionnaire_store().export_responses_csv(questionnaire_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    raw_title = str(questionnaire.get("title") or f"questionnaire_{questionnaire_id}").strip()
    safe_title = "".join(char if char.isalnum() or char in {" ", "-", "_"} else "_" for char in raw_title).strip()
    safe_title = "_".join(safe_title.split()) or f"questionnaire_{questionnaire_id}"
    return Response(content=payload, media_type="text/csv", headers={"Content-Disposition": f'attachment; filename="{safe_title}.csv"'})


@app.post("/api/questionnaires/{questionnaire_id}/submit")
async def questionnaire_submit(questionnaire_id: int, request: Request) -> dict[str, object]:
    """Save one draft or completed questionnaire submission."""
    # COMMENTO: Salva una bozza o completa la compilazione utente.
    form = await request.form()
    user_id = int(str(form.get("user_id") or "0") or 0)
    status = str(form.get("status") or "draft")
    answers = {}
    try:
        answers = json.loads(str(form.get("answers_json") or "{}"))
    except Exception:
        answers = {}
    uploaded_files: dict[str, list[dict[str, object]]] = {}
    for key, value in form.multi_items():
        if not key.startswith("question_"):
            continue
        question_key = key.split("question_", 1)[1]
        if not hasattr(value, "filename"):
            continue
        body = await value.read()
        uploaded_files.setdefault(question_key, []).append(
            {
                "file_name": value.filename or "upload.bin",
                "mime_type": getattr(value, "content_type", "") or "",
                "size_bytes": len(body),
                "body": body,
            }
        )
    try:
        submission = get_questionnaire_store().save_submission(questionnaire_id, user_id, status, answers, uploaded_files)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    clear_report_agent_source_caches()
    _warm_local_rag_indexes()
    return {"item": submission}


@app.get("/api/portal/bootstrap")
def portal_bootstrap() -> dict[str, object]:
    """Return static bootstrap data for the user portal shell."""
    # COMMENTO: Gestisce portal bootstrap.
    store = get_portal_store()
    return {
        "hub_user": store.get_hub_user(),
        "users": store.list_users(include_hub=False),
    }


@app.post("/api/portal/register")
def portal_register(payload: PortalRegisterRequest, request: Request) -> dict[str, object]:
    """Register one local portal user."""
    # COMMENTO: Gestisce portal register.
    store = get_portal_store()  # Recupera lo store condiviso del portale per usare registrazione e audit.
    try:
        user = store.register_user(
            payload.name,
            payload.email,
            payload.password,
            payload.organization,
        )
    except ValueError as exc:
        store.audit_event("portal_register", None, "anonymous", outcome="failure", subject_type="user", subject_id=payload.email, ip_address=_client_ip(request), metadata={"email": payload.email, "reason": str(exc)})  # Registra il fallimento senza loggare password o segreti.
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    store.audit_event("portal_register", int(user["id"]), str(user["role"]), outcome="success", subject_type="user", subject_id=user["id"], ip_address=_client_ip(request), metadata={"email": user["email"]})  # Registra chi ha creato l'account e quando.
    return {"user": user}


@app.post("/api/portal/login")
def portal_login(payload: PortalLoginRequest, request: Request) -> dict[str, object]:
    """Authenticate a local portal user."""
    # COMMENTO: Gestisce portal login.
    store = get_portal_store()  # Recupera lo store condiviso del portale per login e audit.
    try:
        user = store.login_user(payload.email, payload.password)
    except ValueError as exc:
        store.audit_event("portal_login", None, "anonymous", outcome="failure", subject_type="user", subject_id=payload.email, ip_address=_client_ip(request), metadata={"email": payload.email, "reason": str(exc)})  # Registra il tentativo di autenticazione fallito.
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    store.audit_event("portal_login", int(user["id"]), str(user["role"]), outcome="success", subject_type="user", subject_id=user["id"], ip_address=_client_ip(request), metadata={"email": user["email"]})  # Registra il login riuscito per audit e accountability.
    return {"user": user}


@app.get("/api/portal/users")
def portal_users() -> dict[str, object]:
    """List user accounts known to the local portal."""
    # COMMENTO: Gestisce portal users.
    return {"items": get_portal_store().list_users(include_hub=False)}


@app.get("/api/portal/compliance")
def portal_compliance_status(user_id: int = Query(...), consent_key: str = Query(default="portal_terms")) -> dict[str, object]:
    """Return the current compliance-consent status for one portal user."""
    # COMMENTO: Gestisce portal compliance status.
    return {"item": get_portal_store().get_consent_status(user_id=user_id, consent_key=consent_key)}


@app.post("/api/portal/compliance/accept")
def portal_compliance_accept(payload: PortalConsentAcceptRequest, request: Request) -> dict[str, object]:
    """Persist one compliance consent acceptance for the current portal user."""
    # COMMENTO: Gestisce portal compliance accept.
    store = get_portal_store()  # Recupera lo store condiviso per persistenza consenso e audit.
    item = store.accept_consent(user_id=payload.user_id, consent_key=payload.consent_key, ip_address=_client_ip(request), user_agent=str(request.headers.get("user-agent") or ""))  # Salva la versione di consenso accettata con metadati minimi di compliance.
    user = store.get_user(payload.user_id) or {"role": "user"}  # Recupera il ruolo associato all'utente per il log di audit.
    store.audit_event("portal_compliance_accept", payload.user_id, str(user.get("role") or "user"), outcome="success", subject_type="consent", subject_id=payload.consent_key, ip_address=_client_ip(request), metadata={"consent_version": item.get("consent_version", "")})  # Registra chi ha accettato quale consenso e quando.
    return {"item": item}


@app.get("/api/portal/audit/export")
def portal_audit_export(requester_role: Literal["user", "hub"] = Query(default="user"), requester_user_id: int | None = Query(default=None)) -> Response:
    """Export audit events as CSV with basic role filtering."""
    # COMMENTO: Gestisce portal audit export.
    if requester_role != "hub" and requester_user_id is None:  # Impedisce export audit non filtrati a utenti non Hub.
        raise HTTPException(status_code=400, detail="requester_user_id obbligatorio per export utente")  # Forza un filtro server-side sull'identita del richiedente.
    store = get_portal_store()  # Recupera lo store condiviso per leggere i log server-side.
    csv_payload = store.export_audit_csv(actor_user_id=requester_user_id, actor_role=requester_role)  # Esporta i soli eventi visibili al richiedente corrente.
    store.audit_event("portal_audit_export", requester_user_id, requester_role, outcome="success", subject_type="audit_log", subject_id="portal_audit.jsonl", metadata={"requester_role": requester_role})  # Registra l'operazione di export dei log.
    return Response(content=csv_payload, media_type="text/csv", headers={"Content-Disposition": "attachment; filename=portal_audit_export.csv"})  # Restituisce il CSV senza creare file temporanei sul server.


@app.get("/api/portal/documents")
def portal_documents(
    requester_user_id: int | None = Query(default=None),
    requester_role: Literal["user", "hub"] = Query(default="user"),
    owner_only: bool = Query(default=False),
) -> dict[str, object]:
    """List portal documents visible to the current caller."""
    # COMMENTO: Gestisce portal documents.
    store = get_portal_store()
    if owner_only:
        if requester_user_id is None:
            raise HTTPException(status_code=400, detail="requester_user_id obbligatorio")
        items = store.list_owner_documents(requester_user_id)
    else:
        items = store.list_documents(requester_user_id=requester_user_id, requester_role=requester_role)
    return {"items": items}


@app.post("/api/portal/documents/upload")
async def portal_upload_document(
    request: Request,
    owner_user_id: int = Form(...),
    title: str = Form(""),
    description: str = Form(""),
    category: str = Form("Pubblicazione"),
    document_kind: Literal["document", "bundle_item"] = Form("document"),
    bundle_name: str = Form(""),
    visibility: Literal["public", "hub"] = Form("hub"),
    access_right: Literal["open_access", "embargoed", "restricted"] = Form("restricted"),
    license_name: str = Form(""),
    custom_license: str = Form(""),
    rights_holder: str = Form(""),
    embargo_until: str = Form(""),
    rights_notes: str = Form(""),
    public_share_confirmed: bool = Form(False),
    analysis_mode: Literal["textual", "numeric", "hybrid"] = Form("textual"),
    visibility_level: str = Form(""),
    organization_actor: str = Form(""),
    topic: str = Form(""),
    keywords: str = Form(""),
    competencies: str = Form(""),
    needs: str = Form(""),
    related_projects: str = Form(""),
    contributors: str = Form(""),
    related_document_ids: str = Form(""),
    version_number: int = Form(1),
    parent_document_id: int | None = Form(default=None),
    origin_document_id: int | None = Form(default=None),
    changelog: str = Form(""),
    current_version: bool = Form(True),
    rights_declared: bool = Form(False),
    source_type: str = Form("uploaded_file"),
    files: list[UploadFile] = File(...),
) -> dict[str, object]:
    """Upload one document into the user portal repository."""
    # COMMENTO: Gestisce portal upload document.
    store = get_portal_store()  # Recupera lo store condiviso per upload, cifratura a riposo e audit.
    if not files:
        raise HTTPException(status_code=400, detail="Seleziona almeno un file.")
    upload_many = len(files) > 1 or document_kind == "bundle_item"
    clean_bundle_name = str(bundle_name or "").strip()
    if upload_many and not clean_bundle_name:
        raise HTTPException(status_code=400, detail="Specifica il nome del fascicolo per caricare piu file insieme.")
    bundle_key = f"bundle_{uuid4().hex}" if upload_many else ""
    items: list[dict[str, object]] = []
    try:
        for index, file in enumerate(files, start=1):
            body = await file.read()
            item_title = title or file.filename or f"documento_{index}"
            if upload_many and title:
                item_title = f"{title} | {file.filename or f'file_{index}'}"
            document = store.upload_document(
                owner_user_id=owner_user_id,
                file_name=file.filename or "documento.bin",
                body=body,
                title=item_title,
                description=description,
                category=category,
                visibility=visibility,
                access_right=access_right,
                license_name=license_name,
                custom_license=custom_license,
                rights_holder=rights_holder,
                embargo_until=embargo_until,
                rights_notes=rights_notes,
                public_share_confirmed=public_share_confirmed,
                analysis_mode=analysis_mode,
                mime_type=file.content_type or "",
                document_kind="bundle_item" if upload_many else "document",
                bundle_key=bundle_key,
                bundle_name=clean_bundle_name,
                visibility_level=visibility_level,
                organization_actor=organization_actor,
                topic=topic,
                keywords=[item.strip() for item in str(keywords or "").split(",") if item.strip()],
                competencies=[item.strip() for item in str(competencies or "").split(",") if item.strip()],
                needs=[item.strip() for item in str(needs or "").split(",") if item.strip()],
                related_projects=[item.strip() for item in str(related_projects or "").split(",") if item.strip()],
                contributors=[item.strip() for item in str(contributors or "").split(",") if item.strip()],
                related_document_ids=[int(item.strip()) for item in str(related_document_ids or "").split(",") if item.strip().isdigit()],
                version_number=version_number,
                parent_document_id=parent_document_id,
                origin_document_id=origin_document_id,
                changelog=changelog,
                current_version=current_version,
                rights_declared=rights_declared,
                source_type=source_type,
            )
            items.append(document)
    except ValueError as exc:
        failed_name = files[0].filename if files else "documento.bin"
        store.audit_event("portal_document_upload", owner_user_id, "user", outcome="failure", subject_type="document", subject_id=failed_name or "documento.bin", ip_address=_client_ip(request), metadata={"reason": str(exc), "bundle_name": clean_bundle_name, "file_count": len(files)})  # Registra il fallimento dell'upload senza salvare il contenuto del file.
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    store.audit_event("portal_document_upload", owner_user_id, "user", outcome="success", subject_type="document_bundle" if upload_many else "document", subject_id=clean_bundle_name or items[0]["id"], ip_address=_client_ip(request), metadata={"file_count": len(items), "bundle_name": clean_bundle_name, "visibility": visibility})  # Registra chi ha caricato quale documento o fascicolo e con quale visibilita.
    clear_report_agent_source_caches()
    _warm_local_rag_indexes()
    return {"item": items[0], "items": items, "bundle_name": clean_bundle_name}


@app.get("/api/portal/documents/{document_id}/preview")
def portal_document_preview(
    document_id: int,
    requester_user_id: int | None = Query(default=None),
    requester_role: Literal["user", "hub"] = Query(default="user"),
) -> dict[str, object]:
    """Return a text preview for one portal document."""
    # COMMENTO: Gestisce portal document preview.
    store = get_portal_store()
    document = store.get_document(document_id, requester_user_id=requester_user_id, requester_role=requester_role)
    if document is None:
        raise HTTPException(status_code=404, detail="Documento non trovato")
    return {"preview": store.read_document_preview(document_id)}


@app.get("/api/portal/documents/{document_id}/download")
def portal_document_download(
    document_id: int,
    request: Request,
    requester_user_id: int | None = Query(default=None),
    requester_role: Literal["user", "hub"] = Query(default="user"),
):
    """Download one portal document if visible to the caller."""
    # COMMENTO: Gestisce portal document download.
    store = get_portal_store()
    document = store.get_document(document_id, requester_user_id=requester_user_id, requester_role=requester_role)
    if document is None:
        raise HTTPException(status_code=404, detail="Documento non trovato")
    payload_bytes, payload = store.get_document_bytes(document_id)  # Legge e decifra in memoria il documento quando la cifratura a riposo e attiva.
    store.audit_event("portal_document_download", requester_user_id, requester_role, outcome="success", subject_type="document", subject_id=document_id, ip_address=_client_ip(request), metadata={"file_name": payload["file_name"]})  # Registra il download server-side per accountability.
    return Response(content=payload_bytes, media_type=str(payload.get("mime_type") or "application/octet-stream"), headers={"Content-Disposition": f"attachment; filename={payload['file_name']}"})  # Restituisce il contenuto senza esporre URL pubblici diretti al file.


@app.delete("/api/portal/documents/{document_id}")
def portal_document_delete(
    document_id: int,
    request: Request,
    requester_user_id: int = Query(...),
    requester_role: Literal["user", "hub"] = Query(default="user"),
) -> dict[str, bool]:
    """Delete a portal document."""
    # COMMENTO: Gestisce portal document delete.
    deleted = get_portal_store().delete_document(
        document_id=document_id,
        requester_user_id=requester_user_id,
        requester_role=requester_role,
    )
    if not deleted:
        get_portal_store().audit_event("portal_document_delete", requester_user_id, requester_role, outcome="failure", subject_type="document", subject_id=document_id, ip_address=_client_ip(request), metadata={"reason": "Documento non trovato o non eliminabile"})  # Registra i tentativi di eliminazione negati o falliti.
        raise HTTPException(status_code=404, detail="Documento non trovato o non eliminabile")
    get_portal_store().audit_event("portal_document_delete", requester_user_id, requester_role, outcome="success", subject_type="document", subject_id=document_id, ip_address=_client_ip(request))  # Registra chi ha eliminato il documento e quando.
    clear_report_agent_source_caches()
    return {"ok": True}


@app.get("/api/portal/board")
def portal_board(
    requester_user_id: int | None = Query(default=None),
    requester_role: Literal["user", "hub"] = Query(default="user"),
) -> dict[str, object]:
    """Return board posts visible to the caller."""
    # COMMENTO: Gestisce portal board.
    return {"items": get_portal_store().get_board_posts(requester_user_id=requester_user_id, requester_role=requester_role)}


@app.post("/api/portal/board/posts")
def portal_board_create_post(payload: PortalBoardPostRequest) -> dict[str, object]:
    """Create one board post."""
    # COMMENTO: Gestisce portal board create post.
    try:
        item = get_portal_store().create_board_post(
            author_user_id=payload.author_user_id,
            title=payload.title,
            body=payload.body,
            visibility=payload.visibility,
            rights_confirmed=payload.rights_confirmed,
            document_id=payload.document_id,
            target_user_id=payload.target_user_id,
        )
    except ValueError as exc:
        get_portal_store().audit_event("portal_board_publish", payload.author_user_id, "user", outcome="failure", subject_type="board_post", subject_id=payload.title[:80], metadata={"reason": str(exc), "visibility": payload.visibility})  # Registra il fallimento di una pubblicazione o condivisione in bacheca.
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    get_portal_store().audit_event("portal_board_publish", payload.author_user_id, "user", outcome="success", subject_type="board_post", subject_id=item.get("id", ""), metadata={"visibility": item.get("visibility", ""), "document_id": item.get("document_id", "")})  # Registra la pubblicazione riuscita del post.
    return {"item": item}


@app.delete("/api/portal/board/posts")
def portal_board_delete_post(
    post_id: int = Query(...),
    requester_user_id: int = Query(...),
    requester_role: Literal["user", "hub"] = Query(default="user"),
) -> dict[str, bool]:
    """Delete one board post."""
    # COMMENTO: Gestisce portal board delete post.
    try:
        deleted = get_portal_store().delete_board_post(post_id, requester_user_id, requester_role)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not deleted:
        raise HTTPException(status_code=404, detail="Post non trovato")
    return {"ok": True}


@app.post("/api/portal/board/comments")
def portal_board_create_comment(payload: PortalBoardCommentRequest) -> dict[str, object]:
    """Add one comment to a board post."""
    # COMMENTO: Gestisce portal board create comment.
    try:
        item = get_portal_store().add_board_comment(payload.post_id, payload.author_user_id, payload.body)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"item": item}


@app.put("/api/portal/board/comments")
def portal_board_update_comment(payload: PortalBoardCommentUpdateRequest) -> dict[str, object]:
    """Update one board comment."""
    # COMMENTO: Gestisce portal board update comment.
    try:
        item = get_portal_store().update_board_comment(
            payload.comment_id,
            payload.requester_user_id,
            payload.requester_role,
            payload.body,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"item": item}


@app.delete("/api/portal/board/comments")
def portal_board_delete_comment(
    comment_id: int = Query(...),
    requester_user_id: int = Query(...),
    requester_role: Literal["user", "hub"] = Query(default="user"),
) -> dict[str, bool]:
    """Delete one board comment."""
    # COMMENTO: Gestisce portal board delete comment.
    try:
        deleted = get_portal_store().delete_board_comment(comment_id, requester_user_id, requester_role)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not deleted:
        raise HTTPException(status_code=404, detail="Commento non trovato")
    return {"ok": True}


@app.get("/api/portal/dialogue")
def portal_dialogue(
    user_id: int = Query(...),
    requester_role: Literal["user", "hub"] = Query(default="user"),
    requester_user_id: int | None = Query(default=None),
) -> dict[str, object]:
    """Return the current dialogue thread between one user and the Hub."""
    # COMMENTO: Gestisce portal dialogue.
    try:
        return get_portal_store().get_dialogue(
            user_id=user_id,
            requester_role=requester_role,
            requester_user_id=requester_user_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


@app.post("/api/portal/dialogue/messages")
def portal_dialogue_send(payload: PortalMessageRequest) -> dict[str, object]:
    """Append one message to a user-Hub conversation."""
    # COMMENTO: Gestisce portal dialogue send.
    try:
        item = get_portal_store().send_message(
            user_id=payload.user_id,
            sender_user_id=payload.sender_user_id,
            sender_role=payload.sender_role,
            body=payload.body,
            attachment_document_id=payload.attachment_document_id,
            attachment_title=payload.attachment_title,
            attachment_url=payload.attachment_url,
            library_relative_path=payload.library_relative_path,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"item": item}


@app.post("/api/portal/dialogue/messages/upload")
async def portal_dialogue_send_upload(
    user_id: int = Form(...),
    sender_user_id: int = Form(...),
    sender_role: Literal["user", "hub"] = Form(...),
    body: str = Form(...),
    attachment_document_id: int | None = Form(default=None),
    library_relative_path: str = Form(default=""),
    files: list[UploadFile] = File(default=[]),
) -> dict[str, object]:
    """Append one message with optional uploaded or library attachments."""
    # COMMENTO: Gestisce portal dialogue send upload.
    uploaded_files: list[dict[str, object]] = []
    for item in files or []:
        payload = await item.read()
        uploaded_files.append(
            {
                "file_name": item.filename or "allegato.bin",
                "body": payload,
                "mime_type": item.content_type or "application/octet-stream",
                "size_bytes": len(payload),
            }
        )
    try:
        message = get_portal_store().send_message(
            user_id=user_id,
            sender_user_id=sender_user_id,
            sender_role=sender_role,
            body=body,
            attachment_document_id=attachment_document_id,
            library_relative_path=library_relative_path,
            uploaded_files=uploaded_files,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"item": message}


@app.get("/api/portal/dialogue/attachments/{attachment_id}/download")
def portal_dialogue_attachment_download(
    attachment_id: int,
    requester_role: Literal["user", "hub"] = Query(default="user"),
    requester_user_id: int | None = Query(default=None),
):
    """Download one dialogue attachment."""
    # COMMENTO: Gestisce portal dialogue attachment download.
    try:
        payload_bytes, payload = get_portal_store().get_message_attachment_bytes(
            attachment_id=attachment_id,
            requester_role=requester_role,
            requester_user_id=requester_user_id,
        )
    except ValueError as exc:
        detail = str(exc)
        status_code = 403 if "autorizzato" in detail.lower() else 404
        raise HTTPException(status_code=status_code, detail=detail) from exc
    return Response(
        content=payload_bytes,
        media_type=str(payload.get("mime_type") or "application/octet-stream"),
        headers={"Content-Disposition": f"attachment; filename={payload['file_name']}"},
    )


@app.get("/api/portal/hub/conversations")
def portal_hub_conversations() -> dict[str, object]:
    """List all user conversations for the Hub operator."""
    # COMMENTO: Gestisce portal hub conversations.
    return {"items": get_portal_store().list_conversations_for_hub()}


frontend_dist = Path("frontend/dist")
if frontend_dist.exists():
    @app.get("/portal")
    def serve_portal_shell():
        """Serve the React SPA entrypoint for the dedicated portal app path."""
        # COMMENTO: Espone portal shell.
        return FileResponse(frontend_dist / "index.html")

    @app.get("/portal/{path:path}")
    def serve_portal_nested_shell(path: str):
        """Serve the React SPA entrypoint for nested portal routes."""
        # COMMENTO: Espone portal nested shell.
        return FileResponse(frontend_dist / "index.html")

    app.mount("/", StaticFiles(directory=frontend_dist, html=True), name="frontend")
