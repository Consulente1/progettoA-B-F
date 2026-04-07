
from __future__ import annotations
from typing import Optional, List, Dict, Any
import pyodbc
from utils_debug import dprint, clip
from config import (
    MSSQL_CONN_STR,
    DOC_CATALOG_TABLE,
    DOC_CATALOG_MAX_ROWS,
    LOCAL_CACHE_DIR,
    LOCAL_DOCS_DIR,
    LOCAL_EXCEL_PATH,
    LOCAL_MODE,
)
from local_knowledge import get_local_knowledge_base

DEFAULT_CONN_STR = (
    "DRIVER={ODBC Driver 18 for SQL Server};"
    "SERVER=ictgov-server.database.windows.net;"
    "DATABASE=dora;"
    "UID=mahesh;"
    "PWD=Hiqsolutions2025;"
    "Encrypt=yes;TrustServerCertificate=no;Connection Timeout=30;"
)

class DocumentCatalog:
    def __init__(self, conn_str: Optional[str] = None, table: Optional[str] = None, max_rows: Optional[int] = None):
        """Handle the init logic for this module."""
        # COMMENTO: Inizializza l'istanza.
        self.conn_str = conn_str or MSSQL_CONN_STR or DEFAULT_CONN_STR
        self.table = table or DOC_CATALOG_TABLE
        self.max_rows = int(max_rows or DOC_CATALOG_MAX_ROWS)
        self.local_kb = get_local_knowledge_base(LOCAL_DOCS_DIR, LOCAL_EXCEL_PATH, LOCAL_CACHE_DIR) if LOCAL_MODE else None

    def _connect(self):
        """Handle the connect logic for this module."""
        # COMMENTO: Gestisce connect.
        if not self.conn_str:
            raise ValueError("MSSQL_CONN_STR non impostata")
        return pyodbc.connect(self.conn_str)

    @staticmethod
    def _rows_to_dicts(cursor, rows) -> List[Dict[str, Any]]:
        """Handle the rows to dicts logic for this module."""
        # COMMENTO: Gestisce rows to dicts.
        col_names = [c[0] for c in cursor.description]
        out: List[Dict[str, Any]] = []
        for r in rows:
            d_raw = {col_names[i]: r[i] for i in range(len(col_names))}
            out.append({
                "dic_ic":           d_raw.get("dic_ic"),
                "Area":             d_raw.get("Area"),
                "DOC_Prio":         d_raw.get("DOC_Prio"),
                "Doc_CODE":         d_raw.get("Doc_CODE"),
                "Nome_file":        d_raw.get("Nome_file"),
                "Topic_prevalente": d_raw.get("Topic_prevalente"),
                "Vector_db":        d_raw.get("Vector_db"),
                "Ente_emittente":   d_raw.get("Ente_emittente"),
                "Tipo_Documento":   d_raw.get("Tipo_Documento"),
                "Doc_Short_Descr":  d_raw.get("Doc_Short_Descr"),
            })
        return out

    def list_all(self, limit: Optional[int] = None) -> List[Dict[str, Any]]:
        """List the all."""
        # COMMENTO: Elenca all.
        if self.local_kb and self.local_kb.is_available():
            return self.local_kb.get_catalog_rows(limit=int(limit or self.max_rows))

        limit = int(limit or self.max_rows)
        sql = f"""
            SELECT [dic_id] AS dic_ic, [Area] AS Area, [DOC_Prio] AS DOC_Prio,
                   [Doc_CODE] AS Doc_CODE, [Nome_file] AS Nome_file,
                   [Topic_prevalente] AS Topic_prevalente, [Vector_db] AS Vector_db,
                   [Ente_emittente] AS Ente_emittente, [Tipo_Documento] AS Tipo_Documento,
                   [Doc_Short_Descr] AS Doc_Short_Descr
            FROM {self.table}
            ORDER BY [DOC_Prio] ASC, [Doc_CODE] ASC
            OFFSET 0 ROWS FETCH NEXT ? ROWS ONLY;
        """
        with self._connect() as conn:
            cur = conn.cursor()
            cur.execute(sql, (limit,))
            rows = cur.fetchall()
            return self._rows_to_dicts(cur, rows)

    def search(self, query_text: str, tipo: Optional[str] = None, limit: Optional[int] = None) -> List[Dict[str, Any]]:
        """Handle the search logic for this module."""
        # COMMENTO: Cerca.
        if self.local_kb and self.local_kb.is_available():
            return self.local_kb.get_catalog_rows(query_text=query_text, tipo=tipo, limit=int(limit or self.max_rows))

        limit = int(limit or self.max_rows)
        q = f"%{(query_text or '').strip()}%" if (query_text and query_text.strip()) else "%"
        if tipo:
            sql = f"""
                SELECT [dic_id] AS dic_ic, [Area] AS Area, [DOC_Prio] AS DOC_Prio,
                       [Doc_CODE] AS Doc_CODE, [Nome_file] AS Nome_file,
                       [Topic_prevalente] AS Topic_prevalente, [Vector_db] AS Vector_db,
                       [Ente_emittente] AS Ente_emittente, [Tipo_Documento] AS Tipo_Documento,
                       [Doc_Short_Descr] AS Doc_Short_Descr
                FROM {self.table}
                WHERE (
                    [Nome_file] LIKE ? OR [Doc_Short_Descr] LIKE ? OR [Area] LIKE ? OR
                    [Topic_prevalente] LIKE ? OR [Ente_emittente] LIKE ? OR [Tipo_Documento] LIKE ?
                ) AND [Tipo_Documento] = ?
                ORDER BY [DOC_Prio] ASC, [Doc_CODE] ASC
                OFFSET 0 ROWS FETCH NEXT ? ROWS ONLY;
            """
            params = (q, q, q, q, q, q, tipo, limit)
        else:
            sql = f"""
                SELECT [dic_id] AS dic_ic, [Area] AS Area, [DOC_Prio] AS DOC_Prio,
                       [Doc_CODE] AS Doc_CODE, [Nome_file] AS Nome_file,
                       [Topic_prevalente] AS Topic_prevalente, [Vector_db] AS Vector_db,
                       [Ente_emittente] AS Ente_emittente, [Tipo_Documento] AS Tipo_Documento,
                       [Doc_Short_Descr] AS Doc_Short_Descr
                FROM {self.table}
                WHERE (
                    [Nome_file] LIKE ? OR [Doc_Short_Descr] LIKE ? OR [Area] LIKE ? OR
                    [Topic_prevalente] LIKE ? OR [Ente_emittente] LIKE ? OR [Tipo_Documento] LIKE ?
                )
                ORDER BY [DOC_Prio] ASC, [Doc_CODE] ASC
                OFFSET 0 ROWS FETCH NEXT ? ROWS ONLY;
            """
            params = (q, q, q, q, q, q, limit)
        with self._connect() as conn:
            cur = conn.cursor(); cur.execute(sql, params)
            rows = cur.fetchall()
            return self._rows_to_dicts(cur, rows)

# tabella markdown per LLM

def format_table(rows: List[Dict[str, Any]], max_rows: int = 30) -> str:
    """Format the table."""
    # COMMENTO: Formatta table.
    if not rows: return "(nessun risultato dal catalogo SQL)"
    header = ["Doc_CODE","Nome_file","Tipo_Documento","Area","Ente_emittente","Doc_Short_Descr"]
    lines = [" | ".join(header), "-|-|-|-|-|-"]
    for r in rows[:max_rows]:
        vals = [str(r.get(k, "") or "") for k in header]
        vals[-1] = (vals[-1][:180] + "…") if len(vals[-1]) > 200 else vals[-1]
        lines.append(" | ".join(vals))
    more = len(rows) - min(len(rows), max_rows)
    if more > 0: lines.append(f"... ({more} altre righe)")
    return "\n".join(lines)
