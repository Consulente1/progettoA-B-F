from __future__ import annotations

import asyncio
import hashlib
import importlib
import sqlite3
import sys
from functools import lru_cache
from pathlib import Path
from typing import Any

from config import LOCAL_CACHE_DIR
from portal_store import PortalStore
from questionnaire_store import QuestionnaireStore


REPORT_AGENT_ROOT = Path(__file__).resolve().parent / "reportAgentFRT_v01"

for _stream_name in ("stdout", "stderr"):
    _stream = getattr(sys, _stream_name, None)
    try:
        if _stream is not None and hasattr(_stream, "reconfigure"):
            _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


def _ensure_report_agent_on_path() -> None:
    """Ensure the bundled report-agent package is importable at runtime and in dev shells."""
    # COMMENTO: Garantisce report agent on path.
    root_str = str(REPORT_AGENT_ROOT)
    if root_str not in sys.path:
        sys.path.insert(0, root_str)


@lru_cache(maxsize=1)
def get_orchestrator():
    """Import and cache the report-agent orchestrator once per process."""
    # COMMENTO: Restituisce orchestrator.
    _ensure_report_agent_on_path()
    return importlib.import_module("backend.services.orchestrator").orchestrator


@lru_cache(maxsize=1)
def _get_qa_local_source_row() -> dict[str, str]:
    """Build the synthetic QA-local source row from the local SQLite mirror."""
    # COMMENTO: Restituisce qa local source row.
    sqlite_path = Path(LOCAL_CACHE_DIR) / "local_questionnaire.db"
    table_count = 0
    total_rows = 0
    if sqlite_path.exists():
        with sqlite3.connect(sqlite_path) as connection:
            tables = connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
            ).fetchall()
            table_count = len(tables)
            for (table_name,) in tables:
                safe_name = str(table_name).replace('"', '""')
                total_rows += int(connection.execute(f'SELECT COUNT(*) FROM "{safe_name}"').fetchone()[0] or 0)

    return {
        "table_name": "qa_local_all",
        "description": (
            f"database locale QA-FRT interrogabile nel suo complesso, "
            f"{table_count} tabelle curate disponibili, circa {total_rows} righe complessive"
        ),
        "source": "QA locale",
        "label": "DB locale QA-FRT [QA locale]",
    }


@lru_cache(maxsize=1)
def _get_user_library_store():
    """Reuse a single user-library store so page reruns do not rebuild it repeatedly."""
    # COMMENTO: Restituisce user library store.
    from user_library import UserLibraryStore

    return UserLibraryStore()


@lru_cache(maxsize=1)
def _get_portal_store() -> PortalStore:
    """Reuse a single portal store."""
    # COMMENTO: Restituisce portal store.
    return PortalStore()


@lru_cache(maxsize=1)
def _get_questionnaire_store() -> QuestionnaireStore:
    """Reuse a single questionnaire store."""
    # COMMENTO: Restituisce questionnaire store.
    return QuestionnaireStore()


def _safe_mtime_ns(path: Path) -> int:
    """Return a stable mtime value for cache versioning, falling back to zero when unavailable."""
    # COMMENTO: Gestisce safe mtime ns.
    try:
        return int(path.stat().st_mtime_ns)
    except Exception:
        return 0


def get_report_agent_sources_version() -> str:
    """Build a compact version token that changes whenever local report sources change on disk."""
    # COMMENTO: Restituisce report agent sources version.
    sqlite_path = Path(LOCAL_CACHE_DIR) / "local_questionnaire.db"
    store = _get_user_library_store()
    portal_store = _get_portal_store()
    questionnaire_store = _get_questionnaire_store()
    registry_path = getattr(store, "registry_path", None)

    signature = hashlib.sha1()
    signature.update(str(_safe_mtime_ns(sqlite_path)).encode("utf-8"))
    if isinstance(registry_path, Path):
        signature.update(str(_safe_mtime_ns(registry_path)).encode("utf-8"))
    signature.update(str(_safe_mtime_ns(portal_store.db_path)).encode("utf-8"))
    signature.update(str(_safe_mtime_ns(questionnaire_store.db_path)).encode("utf-8"))

    for row in store.list_files():
        signature.update(str(row.get("relative_path", "")).encode("utf-8"))
        signature.update(str(row.get("size_bytes", 0)).encode("utf-8"))
        target = store.root_dir / str(row.get("relative_path", "")).replace("/", "\\")
        signature.update(str(_safe_mtime_ns(target)).encode("utf-8"))

    return signature.hexdigest()


def clear_report_agent_source_caches() -> None:
    """Drop local bridge caches so the page can rescan the current sources immediately."""
    # COMMENTO: Azzera report agent source caches.
    _get_qa_local_source_row.cache_clear()
    _get_user_library_store.cache_clear()
    _get_portal_store.cache_clear()
    _get_questionnaire_store.cache_clear()


def list_report_agent_tables() -> list[dict[str, str]]:
    """Return the union of QA-local and user-library sources shown in the report page."""
    # COMMENTO: Elenca report agent tables.
    rows = [_get_qa_local_source_row()]

    store = _get_user_library_store()
    for row in store.list_files():
        table_name = f"library::{row['relative_path']}"
        rag_status = "abilitato RAG" if row.get("enabled_for_rag") else "non abilitato RAG"
        rows.append(
            {
                "table_name": table_name,
                "description": (
                    f"documento libreria, modalita {row.get('analysis_mode_label', row.get('analysis_mode', 'N/A'))}, "
                    f"file {row.get('name', row['relative_path'])}, {rag_status}"
                ),
                "source": "Libreria locale",
                "label": f"{row.get('name', row['relative_path'])} [Libreria locale]",
                "relative_path": row["relative_path"],
                "document_name": row.get("name", row["relative_path"]),
                "enabled_for_rag": bool(row.get("enabled_for_rag")),
            }
        )

    portal_store = _get_portal_store()
    for row in portal_store.list_hub_sources():
        rows.append(
            {
                "table_name": f"portal::{row['id']}",
                "description": (
                    f"repository utenti, autore {row.get('owner_name', 'N/A')}, "
                    f"visibilita {row.get('visibility', 'hub')}, modalita {row.get('analysis_mode', 'textual')}, "
                    f"file {row.get('file_name', row.get('title', 'documento'))}, "
                    f"{'abilitato RAG' if row.get('enabled_for_rag') else 'non abilitato RAG'}"
                ),
                "source": "Repository utenti",
                "label": f"{row.get('title', row.get('file_name', 'Documento'))} [Repository utenti]",
                "document_id": str(row["id"]),
                "document_name": row.get("title", row.get("file_name", "")),
                "owner_name": row.get("owner_name", ""),
                "visibility": row.get("visibility", "hub"),
                "enabled_for_rag": bool(row.get("enabled_for_rag")),
            }
        )

    questionnaire_store = _get_questionnaire_store()
    for row in questionnaire_store.list_library_documents():
        rows.append(
            {
                "table_name": str(row.get("source_key") or f"questionnaire::{row['id']}"),
                "description": (
                    f"documento questionario, questionario {row.get('questionnaire_title', 'Questionario')}, "
                    f"utente {row.get('user_id', 'N/A')}, file {row.get('file_name', 'documento')}, "
                    f"{'abilitato RAG' if row.get('enabled_for_rag') else 'non abilitato RAG'}"
                ),
                "source": "Questionari",
                "label": f"{row.get('file_name', 'Documento')} [Questionari]",
                "document_id": str(row["id"]),
                "document_name": row.get("file_name", ""),
                "questionnaire_id": str(row.get("questionnaire_id", "")),
                "questionnaire_title": row.get("questionnaire_title", ""),
                "owner_name": f"Utente {row.get('user_id', 'N/A')}",
                "enabled_for_rag": bool(row.get("enabled_for_rag")),
            }
        )

    items: list[dict[str, str]] = []
    seen: set[str] = set()
    for row in rows:
        table_name = str(row.get("table_name", "")).strip()
        if not table_name or table_name == "No tables":
            continue
        dedupe_key = f"{table_name}|{row.get('source', '')}"
        if dedupe_key in seen:
            continue
        seen.add(dedupe_key)
        items.append(row)
    return items


def run_report_agent_message(
    chat_id: str,
    user_message: str,
    use_default_prompt: bool = True,
) -> dict[str, Any]:
    """Delegate a chat turn to the bundled report-agent orchestrator."""
    # COMMENTO: Esegue report agent message.
    orchestrator = get_orchestrator()
    return asyncio.run(
        orchestrator.process_message(
            chat_id=chat_id,
            user_message=user_message,
            use_default_prompt=use_default_prompt,
        )
    )


def report_agent_should_generate_in_background(chat_id: str, user_message: str) -> bool:
    """Return whether the next turn should trigger long-running report generation."""
    # COMMENTO: Verifica se il prossimo turno richiede generazione report in background.
    normalized = str(user_message or "").strip().lower().replace("ì", "i")
    if normalized not in {"si", "sì", "s", "yes", "y", "confirm", "proceed"}:
        return False
    orchestrator = get_orchestrator()
    session = orchestrator.sessions.get(chat_id)
    return bool(session and session.awaiting_confirmation)


def run_report_agent_generation(
    chat_id: str,
    use_default_prompt: bool = True,
    progress_callback=None,
) -> dict[str, Any]:
    """Run final report generation with optional progress updates, avoiding request timeouts."""
    # COMMENTO: Esegue report generation finale con aggiornamenti di progresso opzionali.
    _ensure_report_agent_on_path()

    async def _runner() -> dict[str, Any]:
        orchestrator = get_orchestrator()
        session = orchestrator.get_session(chat_id)
        session.metadata["use_default_prompt"] = use_default_prompt

        from backend.models.schemas import AgentStatus

        scoping_agent = session.metadata.get("scoping_agent")
        if not session.awaiting_confirmation or not scoping_agent:
            return {
                "status": "error",
                "message": "La sessione non e pronta per la generazione finale del report.",
                "agent_status": "error",
            }

        session.awaiting_confirmation = False
        session.agent_status = AgentStatus.REPORTING

        final_structure = scoping_agent.finalize_structure()
        if final_structure.get("status") != "success":
            session.awaiting_confirmation = True
            session.agent_status = AgentStatus.STRUCTURING
            return {
                "status": "error",
                "message": final_structure.get("error_message", "Impossibile confermare la struttura del report."),
                "agent_status": "error",
            }

        session.metadata["final_structure"] = final_structure
        return await orchestrator._handle_report_generation(session, "yes", progress_callback=progress_callback)

    return asyncio.run(_runner())


def reset_report_agent_session(chat_id: str) -> None:
    """Clear the report-agent conversation state for the given chat session."""
    # COMMENTO: Reimposta report agent session.
    orchestrator = get_orchestrator()
    orchestrator.reset_session(chat_id)
