# search.py
from __future__ import annotations
from typing import Optional, Any, Dict, List
from urllib.parse import urlparse

from azure.core.credentials import AzureKeyCredential
from azure.search.documents import SearchClient
from azure.search.documents.models import QueryType

try:
    # langchain community retriever (opzionale)
    from langchain_community.retrievers import AzureAISearchRetriever
    _LC_AVAILABLE = True
except Exception:
    AzureAISearchRetriever = None  # type: ignore
    _LC_AVAILABLE = False

from utils_debug import dprint
from config import (
    AZURE_AI_SEARCH_ENDPOINT, AZURE_AI_SEARCH_INDEX, AZURE_AI_SEARCH_API_KEY,
    AZURE_AI_SEARCH_SERVICE, AZURE_AI_SEARCH_SEMCONF,
    LOCAL_CACHE_DIR, LOCAL_DOCS_DIR, LOCAL_EXCEL_PATH, LOCAL_MODE
)
from local_knowledge import get_local_knowledge_base

# ---------------------------------------------------------------------
# Utility
# ---------------------------------------------------------------------

def _derive_service_name_from_endpoint(endpoint: str) -> Optional[str]:
    """Deriva il service name dall'endpoint Azure Search, es: https://<service>.search.windows.net"""
    # COMMENTO: Deriva service name from endpoint.
    try:
        host = urlparse(endpoint).hostname or ""
        return host.split(".")[0] if host else None
    except Exception:
        return None


def _escape_odata_literal(value: str) -> str:
    """Raddoppia gli apici per uso in OData: ' -> '' """
    # COMMENTO: Effettua l'escape di odata literal.
    return (value or "").replace("'", "''")


# ---------------------------------------------------------------------
# Wrapper
# ---------------------------------------------------------------------

class SearchClientWrapper:
    """
    Wrapper unico per Azure Cognitive Search con due backend:
    - LangChain retriever (se disponibile e abilitato)
    - SDK ufficiale (fallback o scelta esplicita)

    In entrambi i rami restituisce una lista di dict con CHIAVI COERENTI:
      {
        "content": str,
        "document_name": str,   # normalizzato (usa metadata_storage_name/title)
        "source": str,          # path/url se presente, altrimenti ""
        "id": str | None,       # id doc se disponibile
        "tipo": str | None,     # eventuale campo custom
      }
    """

    def __init__(
        self,
        use_langchain: bool = True,
        content_key: str = "content",
        top_k_default: int = 10,
    ):
        """Initialize the object state used by this component."""
        # COMMENTO: Inizializza l'istanza.
        self.content_key = content_key
        self.top_k_default = int(top_k_default) if top_k_default else 10
        self.local_kb = get_local_knowledge_base(LOCAL_DOCS_DIR, LOCAL_EXCEL_PATH, LOCAL_CACHE_DIR) if LOCAL_MODE else None

        if self.local_kb and self.local_kb.is_available():
            self.use_langchain = False
            self._service_name = None
            self.client = None
            self.retriever = None
            self._retriever = None
            dprint("[SearchWrapper.__init__] local knowledge base attiva")
            return

        if not (AZURE_AI_SEARCH_INDEX and AZURE_AI_SEARCH_API_KEY):
            raise ValueError("Config Azure AI Search mancante (INDEX/API KEY).")

        # se LC non disponibile, forza SDK
        self.use_langchain = bool(use_langchain and _LC_AVAILABLE)

        self._service_name = AZURE_AI_SEARCH_SERVICE or _derive_service_name_from_endpoint(
            AZURE_AI_SEARCH_ENDPOINT or ""
        )

        dprint(f"[SearchWrapper.__init__] use_langchain={self.use_langchain} index={AZURE_AI_SEARCH_INDEX}")

        # backends
        self.client: Optional[SearchClient] = None
        self.retriever: Optional[AzureAISearchRetriever] = None  # LC retriever
        self._retriever: Optional[AzureAISearchRetriever] = None  # alias compat

        if self.use_langchain:
            if not self._service_name:
                # se manca il service name, ripiega su SDK
                dprint("[SearchWrapper.__init__] service_name assente → fallback SDK")
                self.use_langchain = False

        if self.use_langchain:
            # LangChain retriever (senza filtro; i filtri si gestiscono creando un retriever ad-hoc)
            self.retriever = AzureAISearchRetriever(
                service_name=self._service_name,            # type: ignore[arg-type]
                index_name=AZURE_AI_SEARCH_INDEX,
                api_key=AZURE_AI_SEARCH_API_KEY,
                content_key=self.content_key,
                top_k=self.top_k_default,
            )
            self._retriever = self.retriever  # alias compat (evita AttributeError in codice legacy)
        else:
            # SDK ufficiale
            if not AZURE_AI_SEARCH_ENDPOINT:
                raise ValueError("AZURE_AI_SEARCH_ENDPOINT richiesto per SDK.")
            self.client = SearchClient(
                endpoint=AZURE_AI_SEARCH_ENDPOINT,
                index_name=AZURE_AI_SEARCH_INDEX,
                credential=AzureKeyCredential(AZURE_AI_SEARCH_API_KEY),
            )

    # -----------------------------------------------------------------
    # Costruzione retriever LC con filtro (se supportato)
    # -----------------------------------------------------------------
    def _retriever_with_filter(self, top_k: int, filter_expression: Optional[str]):
        """
        Crea un nuovo retriever LC con filtro OData. Se la versione di LC non supporta l'argomento 'filter',
        riusa il retriever base senza filtro (meglio avere risultati che fallire).
        """
        # COMMENTO: Gestisce retriever with filter.
        if not self.use_langchain or not AzureAISearchRetriever:
            return None

        try:
            dprint(f"[_retriever_with_filter] filter={filter_expression} top_k={top_k}")
            return AzureAISearchRetriever(
                service_name=self._service_name,            # type: ignore[arg-type]
                index_name=AZURE_AI_SEARCH_INDEX,
                api_key=AZURE_AI_SEARCH_API_KEY,
                content_key=self.content_key,
                top_k=top_k,
                filter=filter_expression,                   # potrebbe non essere supportato in versioni vecchie
            )
        except TypeError:
            dprint("[_retriever_with_filter] parametro 'filter' non supportato → uso retriever base")
            return self.retriever

    # -----------------------------------------------------------------
    # Ricerca semantica
    # -----------------------------------------------------------------
    def semantic_search(
        self,
        query_text: str,
        filter_expression: Optional[str] = None,
        top_k: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        """
        Esegue una ricerca semantica con filtro OData facoltativo.
        - query_text: stringa "densa" (se vuota → "*")
        - filter_expression: es. "document_name eq 'A.pdf' or document_name eq 'B.pdf'"
        - top_k: numero massimo risultati

        Ritorna lista di dict con chiavi uniformate (vedi docstring della classe).
        """
        # COMMENTO: Esegue una ricerca semantica su search.
        q = query_text.strip() if (query_text and query_text.strip()) else "*"
        k = int(top_k or self.top_k_default)
        dprint(f"[semantic_search] q='{q}' filter='{filter_expression}' top_k={k}")

        if self.local_kb and self.local_kb.is_available():
            out = self.local_kb.semantic_search(query_text=q, filter_expression=filter_expression, top_k=k)
            dprint(f"[semantic_search][LOCAL] out={len(out)}")
            return out

        if self.use_langchain and self.retriever is not None:
            retr = self.retriever
            if filter_expression:
                # prova con retriever filtrato; se non possibile, resta quello base
                r = self._retriever_with_filter(top_k=k, filter_expression=filter_expression)
                if r is not None:
                    retr = r

            # esegui
            docs = retr.invoke(q)  # type: ignore[union-attr]
            out: List[Dict[str, Any]] = []
            for d in docs[:k]:
                md = getattr(d, "metadata", {}) or {}
                out.append({
                    "content": getattr(d, "page_content", "") or "",
                    "document_name": md.get("document_name")
                                    or md.get("metadata_storage_name")
                                    or md.get("title")
                                    or "UnknownFile",
                    "source": md.get("source") or md.get("metadata_storage_path") or "",
                    "id": md.get("id"),
                    "tipo": md.get("tipo"),
                })
            dprint(f"[semantic_search][LC] out={len(out)}")
            return out

        # SDK fallback/esplicito
        assert self.client is not None, "SearchClient SDK non inizializzato"
        kwargs: Dict[str, Any] = {
            "search_text": q,
            "top": k,
            "query_type": QueryType.SEMANTIC,
        }
        if AZURE_AI_SEARCH_SEMCONF:
            kwargs["semantic_configuration_name"] = AZURE_AI_SEARCH_SEMCONF
        if filter_expression:
            kwargs["filter"] = filter_expression

        results = self.client.search(**kwargs)
        out: List[Dict[str, Any]] = []
        for doc in results:
            out.append({
                "content": doc.get(self.content_key, "") or "",
                "document_name": doc.get("metadata_storage_name") or doc.get("title") or "UnknownFile",
                "source": doc.get("metadata_storage_path") or "",
                "id": doc.get("id"),
                "tipo": doc.get("tipo"),
            })
        dprint(f"[semantic_search][SDK] out={len(out)}")
        return out

    # -----------------------------------------------------------------
    # Helper per costruire filtri EQ dai nomi file (comodo per router)
    # -----------------------------------------------------------------
    @staticmethod
    def make_eq_filter_for_names(names: List[str], field: str = "document_name", max_items: int = 3) -> Optional[str]:
        """Crea un filtro OData (OR di equality) per al più max_items nomi file."""
        # COMMENTO: Crea eq filter for names.
        if not names:
            return None
        terms = []
        for n in names[:max_items]:
            terms.append(f"{field} eq '{_escape_odata_literal(n)}'")
        return "(" + " or ".join(terms) + ")" if len(terms) > 1 else terms[0]
