from __future__ import annotations

from functools import lru_cache
from typing import Literal

from config import LOCAL_CACHE_DIR, LOCAL_DOCS_DIR, LOCAL_EXCEL_PATH
from local_knowledge import get_local_knowledge_base
from portal_store import PortalStore
from questionnaire_store import QuestionnaireStore
from user_library import UserLibraryStore


QueryMode = Literal["textual", "numeric", "hybrid"]


@lru_cache(maxsize=1)
def get_local_kb():
    """Reuse the local QA knowledge base across integrated retrieval calls."""
    # COMMENTO: Restituisce local kb.
    return get_local_knowledge_base(LOCAL_DOCS_DIR, LOCAL_EXCEL_PATH, LOCAL_CACHE_DIR)


@lru_cache(maxsize=1)
def get_user_library_store() -> UserLibraryStore:
    """Reuse the user-library store so retrieval does not rebuild it for each query."""
    # COMMENTO: Restituisce user library store.
    return UserLibraryStore()


@lru_cache(maxsize=1)
def get_portal_store() -> PortalStore:
    """Reuse the portal store for cross-app retrieval."""
    # COMMENTO: Restituisce portal store.
    return PortalStore()


@lru_cache(maxsize=1)
def get_questionnaire_store() -> QuestionnaireStore:
    """Reuse the questionnaire store for questionnaire-upload retrieval."""
    # COMMENTO: Restituisce questionnaire store.
    return QuestionnaireStore()


def _normalize_chunk(item: dict, origin: str) -> dict:
    """Normalize heterogeneous retrieval hits into one comparable payload."""
    # COMMENTO: Normalizza chunk.
    normalized = dict(item)
    normalized["origin"] = origin
    if origin == "qa_local":
        normalized["source_group"] = "qa_local_docs"
    elif origin == "portal_repository":
        normalized["source_group"] = "portal_repository"
    elif origin == "questionnaire_repository":
        normalized["source_group"] = "questionnaire_repository"
    else:
        normalized["source_group"] = "user_library"
    normalized["relevance_score"] = float(item.get("relevance_score", 0.0) or 0.0)
    return normalized


def _has_selected_library_document(relative_path: str | None) -> bool:
    """Return whether the caller explicitly selected one library document."""
    # COMMENTO: Verifica se contiene selected library document.
    return bool(str(relative_path or "").strip())


def _normalize_selected_paths(relative_path: str | None = None, relative_paths: list[str] | None = None) -> list[str]:
    """Normalize one or many scoped library paths."""
    # COMMENTO: Raccoglie i path selezionati dal chiamante in una lista unica.
    selected: list[str] = []
    # COMMENTO: Inserisce prima l'eventuale path singolo legacy.
    for raw in [relative_path, *(relative_paths or [])]:
        # COMMENTO: Normalizza valore e scarta vuoti o duplicati.
        value = str(raw or "").strip().replace("\\", "/").strip("/")
        if not value or value in selected:
            continue
        selected.append(value)
    # COMMENTO: Restituisce l'elenco dei documenti effettivamente selezionati.
    return selected


def search_integrated_context(
    question: str,
    top_k: int = 8,
    query_mode: QueryMode = "hybrid",
    relative_path: str | None = None,
    relative_paths: list[str] | None = None,
    include_local_docs: bool = True,
    include_user_library: bool = True,
    include_portal_docs: bool = False,
    include_questionnaire_docs: bool = False,
    lock_local_docs_on_selected_library: bool = True,
    retrieval_profile: Literal["library", "competenze"] = "library",
) -> list[dict]:
    """Search local QA docs and user-library chunks, then merge and rank the hits."""
    # COMMENTO: Cerca integrated context.
    merged: list[dict] = []
    selected_paths = _normalize_selected_paths(relative_path=relative_path, relative_paths=relative_paths)
    selected_library_doc = bool(selected_paths)

    # A document chosen in Q&A Libreria is an explicit scope constraint.
    # In that case the retrieval must stay inside that user-library file and
    # must not mix in the generic QA-local corpus.
    if selected_library_doc and lock_local_docs_on_selected_library:
        include_local_docs = False

    if include_local_docs and query_mode in {"textual", "hybrid"}:
        kb = get_local_kb()
        if kb.is_available():
            local_hits = kb.semantic_search(question, top_k=max(top_k, 4))
            merged.extend(_normalize_chunk(item, "qa_local") for item in local_hits)

    if include_user_library:
        store = get_user_library_store()
        enabled_paths = store.get_competenze_enabled_docs() if retrieval_profile == "competenze" else None
        user_hits = store.semantic_search(
            question,
            top_k=max(top_k, 6),
            analysis_mode=query_mode,
            relative_path=selected_paths[0] if len(selected_paths) == 1 else None,
            relative_paths=selected_paths if len(selected_paths) > 1 else None,
            enabled_paths=enabled_paths,
        )
        merged.extend(_normalize_chunk(item, "user_library") for item in user_hits)

    if include_portal_docs:
        portal_store = get_portal_store()
        document_ids: list[int] = []
        for selected_path in selected_paths:
            # COMMENTO: Estrae gli id dei documenti utenti selezionati nella libreria Hub.
            if not str(selected_path or "").startswith("portal::"):
                continue
            try:
                document_ids.append(int(str(selected_path).split("portal::", 1)[1]))
            except Exception:
                continue
        portal_hits = portal_store.semantic_search(
            question,
            top_k=max(top_k, 6),
            analysis_mode=query_mode,
            document_id=document_ids[0] if len(document_ids) == 1 else None,
            document_ids=document_ids if len(document_ids) > 1 else None,
            rag_profile=retrieval_profile,
        )
        merged.extend(_normalize_chunk(item, "portal_repository") for item in portal_hits)

    if include_questionnaire_docs:
        questionnaire_store = get_questionnaire_store()
        questionnaire_ids: list[int] = []
        for selected_path in selected_paths:
            if not str(selected_path or "").startswith("questionnaire::"):
                continue
            try:
                questionnaire_ids.append(int(str(selected_path).split("questionnaire::", 1)[1]))
            except Exception:
                continue
        questionnaire_hits = questionnaire_store.semantic_search(
            question,
            top_k=max(top_k, 4),
            document_ids=questionnaire_ids if questionnaire_ids else None,
            rag_profile=retrieval_profile,
        )
        merged.extend(_normalize_chunk(item, "questionnaire_repository") for item in questionnaire_hits)

    if not merged:
        return []

    deduped: dict[tuple[str, str], dict] = {}
    for item in merged:
        key = (str(item.get("document_name", "")).strip(), str(item.get("content", "")).strip()[:240])
        existing = deduped.get(key)
        if existing is None or float(item.get("relevance_score", 0.0)) > float(existing.get("relevance_score", 0.0)):
            deduped[key] = item

    ranked = sorted(
        deduped.values(),
        key=lambda item: (
            float(item.get("relevance_score", 0.0)),
            1 if item.get("origin") == "user_library" else 0,
        ),
        reverse=True,
    )
    return ranked[: max(1, top_k)]


def build_integrated_context(chunks: list[dict], max_chars: int = 1200) -> str:
    """Serialize ranked chunks into the context block consumed by the answer prompt."""
    # COMMENTO: Costruisce integrated context.
    parts: list[str] = []
    for idx, item in enumerate(chunks, start=1):
        excerpt = (item.get("content") or "")[:max_chars]
        kind = item.get("content_kind", "text")
        origin = item.get("source_group", item.get("origin", "unknown"))
        parts.append(
            f"[{idx}] {item.get('document_name', 'Unknown')} | tipo: {kind} | origine: {origin}\n{excerpt}"
        )
    return "\n\n".join(parts)
