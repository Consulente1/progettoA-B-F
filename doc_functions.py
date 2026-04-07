
from __future__ import annotations
from typing import Optional, List, Dict, Any, Tuple
from pydantic import BaseModel, Field
from utils_debug import dprint
from llm import LLMClient, SystemMessageT as SystemMessage, UserMessageT as UserMessage
from search import SearchClientWrapper

# Costruisce contesto numerato e lista fonti

def read_txt(percorso_file: str) -> str:
    """
    Legge un file di testo (.txt) e restituisce il contenuto come stringa.

    :param percorso_file: percorso completo del file da leggere
    :return: testo contenuto nel file
    """
    # COMMENTO: Legge txt.
    try:
        with open(percorso_file, "r", encoding="utf-8") as file:
            contenuto = file.read()
        return contenuto
    except FileNotFoundError:
        return f"Errore: il file '{percorso_file}' non è stato trovato."
    except Exception as e:
        return f"Errore durante la lettura del file: {e}"




def build_numbered_context(docs: List[Dict[str, Any]], max_chars_per_doc: int = 4000) -> tuple[str, List[str]]:
    """Build the numbered context."""
    # COMMENTO: Costruisce numbered context.
    filenames = [d.get("metadata_storage_name", "UnknownFile") for d in docs]
    unique_docs = []
    seen = set()
    for name in filenames:
        if name not in seen:
            seen.add(name); unique_docs.append(name)
    idx_map = {name: i+1 for i, name in enumerate(unique_docs)}
    blocks = []
    for d in docs:
        name = d.get("metadata_storage_name", "UnknownFile"); n = idx_map[name]
        content = (d.get("content") or "")[:max_chars_per_doc]
        blocks.append(f"[{n}] ({name}):\n{content}")
    return "\n\n".join(blocks), unique_docs

class DocumentSearchTool:
    def __init__(self, search: Optional[SearchClientWrapper] = None, llm_temperature: float = 0.0):
        """Handle the init logic for this module."""
        # COMMENTO: Inizializza l'istanza.
        self.search = search or SearchClientWrapper(use_langchain=True)
        self.llm = LLMClient(temperature=llm_temperature).llm

    # espansione query + RRF (semplificato: richiama solo wrapper.search più volte)
    def semantic_search(self, query: str, filter_expr: Optional[str] = None, top_k: int = 10) -> List[Dict[str, Any]]:
        """Run semantic retrieval and return normalized results."""
        # COMMENTO: Esegue una ricerca semantica su search.
        queries = [query]  # plug-in: qui puoi aggiungere espansione vera se serve
        K = 60.0
        fused: Dict[str, Dict[str, Any]] = {}
        for q in queries:
            results = self.search.semantic_search(q, filter_expression=filter_expr, top_k=top_k)
            for rank, rec in enumerate(results, start=1):
                key = rec.get("id") or rec.get("metadata_storage_name") or rec.get("metadata_storage_path") or rec.get("content","")[:64]
                add = 1.0/(K+rank)
                if key not in fused:
                    fused[key] = {"rec": rec, "score": add, "first_query": q, "first_rank": rank}
                else:
                    fused[key]["score"] += add
        ranked = sorted(fused.values(), key=lambda x: x["score"], reverse=True)
        final = []
        for item in ranked[: top_k * 2]:
            r = item["rec"].copy(); r["relevance_score"] = round(item["score"],6); r["search_query"] = item["first_query"]
            final.append(r)
        return final
    
    

class DocFunctions:
    def __init__(self, llm: LLMClient, search_tool: Optional[DocumentSearchTool] = None):
        """Handle the init logic for this module."""
        # COMMENTO: Inizializza l'istanza.
        self.llm = llm
        self.search_tool = search_tool or DocumentSearchTool()

    # --- TUTTE accettano filter_expr opzionale ---

    def basic_search(self, prompt: str, filter_expr: Optional[str] = None) -> tuple[str, List[str]]:
        """Run the basic document-search workflow and return the answer plus sources."""
        # COMMENTO: Gestisce basic search.
        docs = self.search_tool.semantic_search(query=prompt or "*", filter_expr=filter_expr)
        context, unique_docs = build_numbered_context(docs)
        system_prompt = (
            read_txt("prompts\basic_search.txt")
        )
        resp = self.llm.complete_chat([SystemMessage(content=system_prompt), UserMessage(content=f"Prompt: {prompt}\n\nContenuti:\n{context}")])
        return resp.choices[0].message.content, unique_docs

    def sintesi(self, prompt: str, filter_expr: Optional[str] = None) -> str:
        """Produce a synthesis over the retrieved document content."""
        # COMMENTO: Gestisce sintesi.
        docs = self.search_tool.semantic_search(query=prompt or "*", filter_expr=filter_expr)
        content = "\n\n".join(d.get("content","") for d in docs)
        system =  read_txt("prompts\sintesi.txt")
        resp = self.llm.complete([SystemMessage(content=system), UserMessage(content=f"{prompt}\n\nContenuto:\n{content}")])
        return resp.choices[0].message.content

    def confronto(self, prompt: str, filter_expr_1: Optional[str] = None, filter_expr_2: Optional[str] = None) -> str:
        """Compare two retrieved document sets against the same prompt."""
        # COMMENTO: Gestisce confronto.
        docs1 = self.search_tool.semantic_search(query=prompt or "*", filter_expr=filter_expr_1)
        docs2 = self.search_tool.semantic_search(query=prompt or "*", filter_expr=filter_expr_2)
        cont1 = "\n\n".join(d.get("content","") for d in docs1)
        cont2 = "\n\n".join(d.get("content","") for d in docs2)
        if not cont1: return "Nessun contenuto trovato (filtro 1)"
        if not cont2: return "Nessun contenuto trovato (filtro 2)"
        system = (
            read_txt("prompts\confronto.txt")
        )
        resp = self.llm.complete([
            SystemMessage(content=system),
            UserMessage(content=f"Richiesta: {prompt}"),
            UserMessage(content=f"Contenuto set1:\n{cont1}"),
            UserMessage(content=f"Contenuto set2:\n{cont2}"),
        ])
        return resp.choices[0].message.content

    def impact_analysis(self, prompt: str, main_filter: Optional[str], related_filters: List[Optional[str]]):
        """Run the impact-analysis workflow across the selected document sets."""
        # COMMENTO: Gestisce impact analysis.
        main_docs = self.search_tool.semantic_search(query=prompt or "*", filter_expr=main_filter)
        main_content = "\n\n".join(d.get("content","") for d in main_docs)
        main_resp = self.llm.complete([
            SystemMessage(content="Estrai le informazioni principali dal documento principale rispetto al prompt."),
            UserMessage(content=f"{prompt}\n\nContenuto principale:\n{main_content}")
        ])
        main_summary = main_resp.choices[0].message.content
        others = {}
        for f in (related_filters or []):
            docs = self.search_tool.semantic_search(query=main_summary, filter_expr=f)
            cont = "\n\n".join(d.get("content","") for d in docs)
            r = self.llm.complete([
                SystemMessage(content="Estrai informazioni rilevanti in relazione al documento principale."),
                UserMessage(content=f"Riassunto principale:\n{main_summary}"),
                UserMessage(content=f"Contenuto correlato:\n{cont}")
            ])
            others[f or "(no-filter)"] = r.choices[0].message.content
        final = self.llm.complete([
            SystemMessage(content=read_txt("prompts\confronto.txt")),
            UserMessage(content=f"Documento principale:\n{main_summary}"),
            *[UserMessage(content=f"Correlato filtro='{k}':\n{v}") for k,v in others.items()]
        ])
        return {"main_doc_summary": main_summary, "final_impact_analysis": final.choices[0].message.content}
