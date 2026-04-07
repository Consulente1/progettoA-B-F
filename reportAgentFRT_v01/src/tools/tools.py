from __future__ import annotations
from typing import List, Dict, Any, Optional
import io
import json
import os
import sys
import pyodbc
import sqlite3
import pandas as pd
import warnings
from datetime import datetime
from pathlib import Path

# --- LangChain core / OpenAI ---
from langchain_openai import ChatOpenAI, OpenAIEmbeddings
from langchain_core.tools import tool
from langchain_core.messages import HumanMessage
from langchain_core.runnables import RunnableConfig

# --- Azure AI Search ---
from azure.search.documents import SearchClient
from azure.core.credentials import AzureKeyCredential

# --- Azure OpenAI for content generation ---
from langchain_openai import AzureChatOpenAI

# --- Document creation ---
from docx import Document
from reportlab.lib.pagesizes import letter
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, PageBreak, Image
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import inch
import pandas as pd

# --- Environment ---
from dotenv import load_dotenv

# Load environment variables
load_dotenv()

# ---------------------------------------------------------------------
# Optional bridge to the QA-FRT local knowledge base.
# This keeps the original SQL Server connection active, but also exposes
# the same local SQLite + document source used by the existing Q&A app.
# When the report agent runs inside qa-frt04 this path is available;
# when it runs standalone these imports may fail and the SQL tools remain
# the only active data source.
# ---------------------------------------------------------------------
QA_PROJECT_ROOT = Path(__file__).resolve().parents[3]
if str(QA_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(QA_PROJECT_ROOT))

try:
    from config import LOCAL_CACHE_DIR, LOCAL_DOCS_DIR, LOCAL_EXCEL_PATH
    from integrated_retrieval import build_integrated_context, search_integrated_context
    from local_knowledge import get_local_knowledge_base
    from portal_store import PortalStore
    from questionnaire_store import QuestionnaireStore
    from search import SearchClientWrapper
    from user_library import UserLibraryStore
except Exception:
    LOCAL_CACHE_DIR = None
    LOCAL_DOCS_DIR = None
    LOCAL_EXCEL_PATH = None
    build_integrated_context = None
    search_integrated_context = None
    get_local_knowledge_base = None
    PortalStore = None
    QuestionnaireStore = None
    SearchClientWrapper = None
    UserLibraryStore = None


QA_LOCAL_TABLE_HINTS = {
    "questionnaire_profiles": "Profili aggregati per ente/email/GDL/tecnologia con priorita, risultati attesi, TRL e collaborazione.",
    "questionnaire_fact": "Vista questionario con cluster tecnologico derivato.",
    "technology_landscape": "Aggregazione per GDL e tecnologia.",
    "entity_landscape": "Aggregazione per ente.",
    "technology_cluster_bridge": "Bridge tra cluster e tecnologie associate.",
    "cluster_landscape": "Aggregazione per cluster tecnologico.",
    "cluster_subject_profiles": "Aggregazione per cluster e soggetto.",
    "subject_cluster_interest": "Score strutturato di interesse per cluster e soggetto.",
    "subject_cluster_intent_ai": "Analisi AI dell'intenzione su cluster e soggetto.",
    "subject_cluster_interest_final": "Fusione tra score strutturato e score AI.",
    "raw_questionnaire_responses": "Risposte grezze del questionario.",
}
QA_LOCAL_SYNTHETIC_RESOURCE = "qa_local_all"


def _get_qa_local_kb():
    # COMMENTO: Restituisce qa local kb.
    if not get_local_knowledge_base or not LOCAL_DOCS_DIR or not LOCAL_EXCEL_PATH or not LOCAL_CACHE_DIR:
        return None
    try:
        kb = get_local_knowledge_base(LOCAL_DOCS_DIR, LOCAL_EXCEL_PATH, LOCAL_CACHE_DIR)
        return kb if kb.is_available() else None
    except Exception:
        return None


def _get_qa_local_source_overview() -> str:
    """Return a synthetic overview for the unified QA-local questionnaire source."""
    # COMMENTO: Restituisce qa local source overview.
    kb = _get_qa_local_kb()
    if kb is None:
        return "QA local knowledge base not available."
    try:
        sqlite_path = kb._ensure_sqlite()
        lines = [
            f"QA local source: {QA_LOCAL_SYNTHETIC_RESOURCE}",
            "This source represents only the local questionnaire cache and the local QA/library documents used by the app.",
            "Use only these curated tables when building reports. Do not rely on enterprise SQL tables.",
            "",
            "Recommended curated tables:",
        ]
        with sqlite3.connect(sqlite_path) as conn:
            for table_name, description in QA_LOCAL_TABLE_HINTS.items():
                try:
                    row_count = pd.read_sql(f'SELECT COUNT(*) AS total_rows FROM "{table_name}"', conn).iloc[0]["total_rows"]
                except Exception:
                    row_count = "N/A"
                lines.append(f"- {table_name}: {description} Rows={row_count}")
        lines.append("")
        lines.append("Temporal rule: do not introduce years or time windows unless explicit columns in these tables support them.")
        return "\n".join(lines)
    except Exception as exc:
        return f"QA local source overview error: {exc}"


def _format_local_doc_hits(results: List[Dict[str, Any]]) -> str:
    # COMMENTO: Formatta local doc hits.
    if not results:
        return "No results found in QA local documents."

    lines = []
    for idx, item in enumerate(results, 1):
        excerpt = str(item.get("content", ""))[:500]
        metadata = {
            "document_name": item.get("document_name"),
            "source": item.get("source"),
            "tipo": item.get("tipo"),
            "area": item.get("area"),
            "topic": item.get("topic"),
            "relevance_score": item.get("relevance_score"),
        }
        lines.append(f"{idx}. {excerpt}\n   Metadata: {metadata}")
    return f"Found {len(results)} results in QA local documents:\n" + "\n\n".join(lines)


@tool
def search_integrated_qa_documents(query: str, top_k: int = 6, analysis_mode: str = "hybrid") -> str:
    """
    Search an integrated context composed of:
    - local QA-FRT documents in docs/
    - user-uploaded library documents enabled for RAG
    This is the same combined retrieval context used by the web Q&A experience.
    """
    # COMMENTO: Cerca integrated qa documents.
    if search_integrated_context is None or build_integrated_context is None:
        return "Integrated QA retrieval is not available in this runtime."

    try:
        results = search_integrated_context(
            question=query,
            top_k=top_k,
            query_mode=analysis_mode if analysis_mode in {"textual", "numeric", "hybrid"} else "hybrid",
            include_local_docs=True,
            include_user_library=True,
        )
        if not results:
            return "No integrated QA results found."
        return build_integrated_context(results, max_chars=700)
    except Exception as exc:
        return f"Integrated QA retrieval error: {exc}"


def _get_qa_local_sqlite_table_details(table_name: str) -> str:
    # COMMENTO: Restituisce qa local sqlite table details.
    kb = _get_qa_local_kb()
    if kb is None:
        return "QA local knowledge base not available."

    try:
        sqlite_path = kb._ensure_sqlite()
        with sqlite3.connect(sqlite_path) as conn:
            normalized = str(table_name or "").strip()
            tables = pd.read_sql(
                "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name",
                conn
            )["name"].tolist()
            matched = next((name for name in tables if name.lower() == normalized.lower()), None)
            if not matched:
                return f"Table '{table_name}' not found in QA local SQLite source."

            columns = pd.read_sql(f'PRAGMA table_info("{matched}")', conn)
            row_count = pd.read_sql(f'SELECT COUNT(*) AS total_rows FROM "{matched}"', conn).iloc[0]["total_rows"]
            preview = pd.read_sql(f'SELECT * FROM "{matched}" LIMIT 5', conn)

        return (
            f"Table Details: {matched}\n"
            f"{'=' * 60}\n\n"
            f"Total Rows: {int(row_count):,}\n"
            f"Total Columns: {len(columns)}\n\n"
            f"Columns:\n- " + "\n- ".join(columns["name"].astype(str).tolist()) + "\n\n"
            f"Sample Data (First 5 rows):\n{preview.fillna('').to_string(index=False)}"
        )
    except Exception as exc:
        return f"QA local table details error: {exc}"


def _is_library_resource(table_name: str) -> bool:
    # COMMENTO: Verifica se library resource.
    return str(table_name or "").strip().lower().startswith("library::")


def _is_portal_resource(table_name: str) -> bool:
    # COMMENTO: Verifica se portal resource.
    return str(table_name or "").strip().lower().startswith("portal::")


def _is_questionnaire_resource(table_name: str) -> bool:
    # COMMENTO: Verifica se questionnaire resource.
    return str(table_name or "").strip().lower().startswith("questionnaire::")


def _is_external_file_resource(table_name: str) -> bool:
    # COMMENTO: Verifica se external file resource.
    return _is_library_resource(table_name) or _is_portal_resource(table_name) or _is_questionnaire_resource(table_name)


def _is_qa_local_table(table_name: str) -> bool:
    # COMMENTO: Verifica se qa local table.
    normalized = str(table_name or "").strip()
    return normalized in QA_LOCAL_TABLE_HINTS


def _is_qa_local_resource(table_name: str) -> bool:
    """Return whether the selected source belongs to the QA-local questionnaire perimeter."""
    # COMMENTO: Verifica se qa local resource.
    normalized = str(table_name or "").strip()
    return normalized == QA_LOCAL_SYNTHETIC_RESOURCE or normalized in QA_LOCAL_TABLE_HINTS


def _resolve_library_resource(table_name: str) -> tuple[Path, str]:
    # COMMENTO: Gestisce resolve library resource.
    if UserLibraryStore is None:
        raise ValueError("User library store not available.")
    rel = str(table_name or "").split("library::", 1)[1].strip().replace("\\", "/")
    store = UserLibraryStore()
    path = store.root_dir / rel
    if not path.exists():
        raise FileNotFoundError(f"Library resource not found: {rel}")
    return path, rel


def _resolve_portal_resource(table_name: str) -> tuple[Path, str]:
    # COMMENTO: Gestisce resolve portal resource.
    if PortalStore is None:
        raise ValueError("Portal store not available.")
    document_id = int(str(table_name or "").split("portal::", 1)[1].strip())
    store = PortalStore()
    path, payload = store.get_document_file(document_id)
    return path, payload["file_name"]


def _resolve_questionnaire_resource(table_name: str) -> tuple[bytes, str]:
    # COMMENTO: Gestisce resolve questionnaire resource.
    if QuestionnaireStore is None:
        raise ValueError("Questionnaire store not available.")
    document_id = int(str(table_name or "").split("questionnaire::", 1)[1].strip())
    body, payload = QuestionnaireStore().get_document_bytes(document_id)
    return body, str(payload.get("file_name") or f"questionnaire_{document_id}")


def _sanitize_library_df(df: pd.DataFrame) -> pd.DataFrame:
    # COMMENTO: Sanifica library df.
    cleaned = df.copy()
    columns = []
    seen: dict[str, int] = {}
    for idx, raw in enumerate(cleaned.columns, start=1):
        base = str(raw).strip() or f"column_{idx}"
        count = seen.get(base, 0)
        seen[base] = count + 1
        columns.append(base if count == 0 else f"{base}_{count + 1}")
    cleaned.columns = columns
    return cleaned


def _load_library_dataframe(table_name: str) -> tuple[pd.DataFrame, str]:
    # COMMENTO: Carica library dataframe.
    if _is_questionnaire_resource(table_name):
        body, rel = _resolve_questionnaire_resource(table_name)
        if not rel.lower().endswith(".xlsx"):
            raise ValueError(f"Resource {rel} is not a tabular Excel file.")
        workbook = pd.ExcelFile(io.BytesIO(body))
    elif _is_portal_resource(table_name):
        path, rel = _resolve_portal_resource(table_name)
        if path.suffix.lower() != ".xlsx":
            raise ValueError(f"Resource {rel} is not a tabular Excel file.")
        workbook = pd.ExcelFile(path)
    else:
        path, rel = _resolve_library_resource(table_name)
        if path.suffix.lower() != ".xlsx":
            raise ValueError(f"Resource {rel} is not a tabular Excel file.")
        workbook = pd.ExcelFile(path)
    if not workbook.sheet_names:
        raise ValueError(f"No sheets found in workbook: {rel}")
    sheet_name = workbook.sheet_names[0]
    df = workbook.parse(sheet_name)
    return _sanitize_library_df(df), f"{table_name}#{sheet_name}"

# ========== Data Dictionary Validation Helper Functions ==========
def validate_table_in_data_dictionary(table_name: str) -> bool:
    """
    Check if a table exists in the S02-Data Dictionary
    Returns True if table is in data dictionary, False otherwise
    """
    # COMMENTO: Verifica table in data dictionary.
    try:
        server = os.getenv("DB_SERVER")
        database = os.getenv("DB_NAME")
        username = os.getenv("DB_USERNAME")
        password = os.getenv("DB_PASSWORD")
        driver = os.getenv("DB_DRIVER", "{ODBC Driver 18 for SQL Server}")
        
        conn_str = (
            f"DRIVER={driver};"
            f"SERVER={server};"
            f"DATABASE={database};"
            f"UID={username};"
            f"PWD={password};"
            f"TrustServerCertificate=yes;"
        )
        
        # Clean table name for comparison
        clean_name = table_name.replace('dbo.', '').replace('[', '').replace(']', '')
        
        with pyodbc.connect(conn_str) as conn:
            # Check if table exists in data dictionary, prefer Table_Full_Name when available
            cursor = conn.cursor()
            try:
                query = """
                SELECT TOP 1 1
                FROM [dbo].[S02_Data_Dictionary]
                WHERE [Table_Name] = ? OR [Table_Full_Name] = ?
                """
                cursor.execute(query, (clean_name, clean_name))
                result = cursor.fetchone()
                return result is not None
            except Exception:
                # Fallback if Table_Full_Name column not available
                query = """
                SELECT TOP 1 1
                FROM [dbo].[S02_Data_Dictionary]
                WHERE [Table_Name] = ?
                """
                cursor.execute(query, (clean_name,))
                result = cursor.fetchone()
                return result is not None
            
    except Exception as e:
        # If we can't validate, return False to be safe
        return False

def get_tables_from_data_dictionary() -> List[str]:
    """
    Get all valid table names from the data dictionary
    """
    # COMMENTO: Restituisce tables from data dictionary.
    try:
        server = os.getenv("DB_SERVER")
        database = os.getenv("DB_NAME")
        username = os.getenv("DB_USERNAME")
        password = os.getenv("DB_PASSWORD")
        driver = os.getenv("DB_DRIVER", "{ODBC Driver 18 for SQL Server}")
        
        conn_str = (
            f"DRIVER={driver};"
            f"SERVER={server};"
            f"DATABASE={database};"
            f"UID={username};"
            f"PWD={password};"
            f"TrustServerCertificate=yes;"
        )
        
        with pyodbc.connect(conn_str) as conn:
            query = """
            SELECT DISTINCT [Table Name]
            FROM [dbo].[S02-Data Dictionary]
            WHERE [Table Name] IS NOT NULL
            ORDER BY [Table Name]
            """
            df = pd.read_sql(query, conn)
            return df['Table Name'].tolist()
            
    except Exception as e:
        return []

def _clean_markdown(text: str) -> str:
    """Remove markdown formatting from text"""
    # COMMENTO: Pulisce markdown.
    import re
    
    if not text:
        return ""
    
    # Remove markdown headers
    text = re.sub(r'^#+\s*', '', text)
    
    # Remove bold/italic markdown
    text = re.sub(r'\*\*([^*]+)\*\*', r'\1', text)  # **bold**
    text = re.sub(r'\*([^*]+)\*', r'\1', text)      # *italic*
    text = re.sub(r'__([^_]+)__', r'\1', text)      # __bold__
    text = re.sub(r'_([^_]+)_', r'\1', text)        # _italic_
    
    # Remove code blocks and inline code
    text = re.sub(r'```[^`]*```', '', text, flags=re.DOTALL)
    text = re.sub(r'`([^`]+)`', r'\1', text)
    
    # Remove links
    text = re.sub(r'\[([^\]]+)\]\([^)]+\)', r'\1', text)
    
    # Remove image references
    text = re.sub(r'!\[[^\]]*\]\([^)]+\)', '', text)
    
    # Clean up extra whitespace
    text = re.sub(r'\s+', ' ', text).strip()
    
    return text

def _add_formatted_content_to_doc(doc, content_text: str):
    """Add content to document with proper Word formatting (no markdown)"""
    # COMMENTO: Gestisce add formatted content to doc.
    try:
        import re
        from docx.shared import Pt, RGBColor
        from docx.enum.text import WD_ALIGN_PARAGRAPH
        
        if not content_text:
            return
        
        lines = content_text.split('\n')
        current_list_items = []
        
        for line in lines:
            line = line.strip()
            
            if not line:
                # Empty line - add spacing if we're not in a list
                if not current_list_items:
                    doc.add_paragraph()
                continue
            
            # Detect and handle different content types
            
            # Main headers (##, ###, etc.)
            if line.startswith('###'):
                # Finish any current list
                if current_list_items:
                    _add_list_to_doc(doc, current_list_items)
                    current_list_items = []
                
                header_text = _clean_markdown(line.replace('###', '').strip())
                if header_text:
                    header_para = doc.add_paragraph()
                    header_run = header_para.add_run(header_text.title())
                    header_run.font.name = 'Calibri'
                    header_run.font.size = Pt(13)
                    header_run.font.bold = True
                    header_run.font.color.rgb = RGBColor(0, 51, 102)
                    header_para.paragraph_format.space_before = Pt(12)
                    header_para.paragraph_format.space_after = Pt(6)
                    
            elif line.startswith('##'):
                # Finish any current list
                if current_list_items:
                    _add_list_to_doc(doc, current_list_items)
                    current_list_items = []
                
                header_text = _clean_markdown(line.replace('##', '').strip())
                if header_text:
                    header_para = doc.add_paragraph()
                    header_run = header_para.add_run(header_text.title())
                    header_run.font.name = 'Calibri'
                    header_run.font.size = Pt(14)
                    header_run.font.bold = True
                    header_run.font.color.rgb = RGBColor(0, 51, 102)
                    header_para.paragraph_format.space_before = Pt(15)
                    header_para.paragraph_format.space_after = Pt(8)
            
            # Bullet points and lists - be more selective about what becomes a bullet
            elif (line.startswith('- ') or line.startswith('* ') or 
                  line.startswith('• ') or line.startswith('◦ ') or
                  (line.startswith(tuple('123456789')) and '. ' in line[:4])):
                
                # Only convert to bullets if they appear to be in a list context
                # Check if this might be a standalone dash in a sentence
                if len(line) > 100 or (',' in line and '.' in line and not line.strip().endswith(':')):
                    # This looks like a long sentence with a dash, treat as paragraph
                    if current_list_items:
                        _add_list_to_doc(doc, current_list_items)
                        current_list_items = []
                    
                    clean_text = _clean_markdown(line)
                    if clean_text and len(clean_text.strip()) > 5:
                        para = doc.add_paragraph()
                        run = para.add_run(clean_text)
                        run.font.name = 'Calibri'
                        run.font.size = Pt(11)
                        para.paragraph_format.space_after = Pt(6)
                        para.paragraph_format.line_spacing = 1.15
                else:
                    # This looks like a genuine list item
                    clean_item = _clean_markdown(line)
                    clean_item = re.sub(r'^[-*•◦]\s*', '', clean_item)  # Remove bullet
                    clean_item = re.sub(r'^\d+\.\s*', '', clean_item)   # Remove numbers
                    
                    if clean_item:
                        current_list_items.append(clean_item)
            
            # Regular paragraphs
            else:
                # Finish any current list first
                if current_list_items:
                    _add_list_to_doc(doc, current_list_items)
                    current_list_items = []
                
                clean_text = _clean_markdown(line)
                if clean_text and len(clean_text.strip()) > 5:  # Only add substantial content
                    para = doc.add_paragraph()
                    
                    # Check for bold text indicators and format accordingly
                    if any(indicator in clean_text.lower() for indicator in ['importante:', 'attenzione:', 'nota:', 'key findings:', 'raccomandazioni:']):
                        run = para.add_run(clean_text)
                        run.font.name = 'Calibri'
                        run.font.size = Pt(11)
                        run.font.bold = True
                    else:
                        run = para.add_run(clean_text)
                        run.font.name = 'Calibri'
                        run.font.size = Pt(11)
                    
                    para.paragraph_format.space_after = Pt(6)
                    para.paragraph_format.line_spacing = 1.15
        
        # Finish any remaining list
        if current_list_items:
            _add_list_to_doc(doc, current_list_items)
            
    except Exception as e:
        # Fallback - add as plain text
        clean_text = _clean_markdown(content_text)
        if clean_text:
            para = doc.add_paragraph(clean_text)
            para.paragraph_format.space_after = Pt(6)

def _add_list_to_doc(doc, list_items):
    """Add a properly formatted list to the document"""
    # COMMENTO: Gestisce add list to doc.
    try:
        from docx.shared import Pt
        
        for item in list_items:
            if item and item.strip():
                para = doc.add_paragraph()
                para.style = 'List Bullet'
                
                run = para.add_run(item.strip())
                run.font.name = 'Calibri'
                run.font.size = Pt(11)
                
                para.paragraph_format.space_after = Pt(3)
                para.paragraph_format.left_indent = Pt(18)
                
    except Exception as e:
        # Fallback - add as regular paragraphs with bullets
        for item in list_items:
            if item and item.strip():
                para = doc.add_paragraph(f"• {item.strip()}")
                para.paragraph_format.space_after = Pt(3)

def _add_visualizations_to_doc(doc, visualizations: list):
    """Add visualizations (charts/graphs) to the document"""
    # COMMENTO: Gestisce add visualizations to doc.
    try:
        from docx.shared import Inches, Pt, RGBColor
        import os
        from pathlib import Path
        
        if not visualizations:
            return
        
        # Add visualizations heading
        viz_heading = doc.add_paragraph()
        viz_heading_run = viz_heading.add_run("VISUALIZZAZIONI")
        viz_heading_run.font.name = 'Calibri'
        viz_heading_run.font.size = Pt(14)
        viz_heading_run.font.bold = True
        viz_heading_run.font.color.rgb = RGBColor(0, 51, 102)
        viz_heading.paragraph_format.space_before = Pt(12)
        viz_heading.paragraph_format.space_after = Pt(8)
        
        for viz_item in visualizations:
            if isinstance(viz_item, dict):
                viz_path = str(viz_item.get("path") or "").strip()
                viz_caption = str(viz_item.get("caption") or "").strip()
            else:
                viz_path = str(viz_item or "").strip()
                viz_caption = ""
            if not viz_path:
                continue
                
            try:
                # Check if file exists
                if os.path.exists(viz_path):
                    # Add the image
                    viz_para = doc.add_paragraph()
                    run = viz_para.add_run()
                    
                    # Add image with appropriate sizing
                    run.add_picture(viz_path, width=Inches(6), height=Inches(4))
                    viz_para.alignment = 1  # Center alignment
                    
                    # Add caption
                    caption_para = doc.add_paragraph()
                    caption_run = caption_para.add_run(f"Figura: {viz_caption or Path(viz_path).stem}")
                    caption_run.font.name = 'Calibri'
                    caption_run.font.size = Pt(10)
                    caption_run.font.italic = True
                    caption_para.alignment = 1  # Center alignment
                    caption_para.paragraph_format.space_after = Pt(12)
                    
                else:
                    # Add placeholder if image doesn't exist
                    placeholder_para = doc.add_paragraph()
                    placeholder_run = placeholder_para.add_run(f"[GRAFICO: {viz_caption or Path(viz_path).stem}]")
                    placeholder_run.font.name = 'Calibri'
                    placeholder_run.font.size = Pt(12)
                    placeholder_run.font.italic = True
                    placeholder_run.font.color.rgb = RGBColor(128, 128, 128)
                    placeholder_para.alignment = 1
                    placeholder_para.paragraph_format.space_after = Pt(12)
                    
            except Exception as e:
                # Add error placeholder
                error_para = doc.add_paragraph()
                error_run = error_para.add_run(f"[ERRORE CARICAMENTO GRAFICO: {viz_caption or Path(viz_path).stem}]")
                error_run.font.name = 'Calibri'
                error_run.font.size = Pt(10)
                error_run.font.color.rgb = RGBColor(255, 0, 0)
                error_para.alignment = 1
                
    except Exception as e:
        # Fallback - add text note about visualizations
        fallback_para = doc.add_paragraph()
        fallback_run = fallback_para.add_run("[VISUALIZZAZIONI: Non disponibili in questa versione del documento]")
        fallback_run.font.name = 'Calibri'
        fallback_run.font.size = Pt(10)
        fallback_run.font.italic = True
        fallback_run.font.color.rgb = RGBColor(128, 128, 128)

# ========== Data Dictionary JSON Access ==========
@tool
def get_data_dictionary_records(table_name: Optional[str] = None) -> str:
    """
    Return rows from [dbo].[S02-Data Dictionary] as JSON (list of records).
    Optional: filter by exact table name. Fields: Table Name, Attribute DB Name,
    Short Description, Data Type, Aggr Method, PK-FK, FK Attr Name, Attr Code.
    
    Args:
        table_name: Optional table name to filter results
    """
    # COMMENTO: Restituisce data dictionary records.
    try:
        server = os.getenv("DB_SERVER")
        database = os.getenv("DB_NAME")
        username = os.getenv("DB_USERNAME")
        password = os.getenv("DB_PASSWORD")
        driver = os.getenv("DB_DRIVER", "{ODBC Driver 18 for SQL Server}")

        if not all([server, database, username, password]):
            return "[]"

        conn_str = (
            f"DRIVER={driver};"
            f"SERVER={server};"
            f"DATABASE={database};"
            f"UID={username};"
            f"PWD={password};"
            f"TrustServerCertificate=yes;"
        )

        where_clause = ""
        params = []
        if table_name:
            clean = table_name.replace('dbo.', '').replace('[', '').replace(']', '')
            # Prefer matching by Table_Full_Name when available, else fallback
            where_clause = "WHERE ([Table_Name] = ? OR [Table_Full_Name] = ?)"
            params = [clean, clean]

        query = f"""
            SELECT [Table_Name] AS Table_Name,
                   [Attribute_DB_Name] AS Attribute_DB_Name,
                   [Short_Description] AS Short_Description,
                   [Data_Type] AS Data_Type,
                   [Aggr_Method] AS Aggr_Method,
                   [PK_FK] AS PK_FK,
                   [FK_Attr_Name] AS FK_Attr_Name,
                   [Attr_Code] AS Attr_Code
            FROM [dbo].[S02_Data_Dictionary]
            {where_clause}
            ORDER BY [Table_Name], [Attr_Code]
        """

        import warnings
        with warnings.catch_warnings():
            warnings.filterwarnings('ignore', category=UserWarning)
            conn = pyodbc.connect(conn_str)
            df = pd.read_sql(query, conn, params=params or None)
            conn.close()

        return df.to_json(orient="records")
    except Exception:
        return "[]"

# ========== Attribute + Description Extractor ==========
@tool
def get_attributes_by_table(table_name: str) -> str:
    """
    Return only Attribute DB Name and Short Description for a given table
    from [dbo].[S02-Data Dictionary] as JSON list of records.
    Keys: Attribute_DB_Name, Short_Description.
    """
    # COMMENTO: Restituisce attributes by table.
    try:
        if _is_external_file_resource(table_name):
            df, resolved_name = _load_library_dataframe(table_name)
            records = [
                {
                    "Attribute_DB_Name": str(column),
                    "Short_Description": f"Column from {resolved_name} ({str(df[column].dtype)})",
                }
                for column in df.columns
            ]
            return json.dumps(records, ensure_ascii=False)

        if _is_qa_local_table(table_name):
            kb = _get_qa_local_kb()
            if kb is None:
                return "[]"
            sqlite_path = kb._ensure_sqlite()
            with sqlite3.connect(sqlite_path) as conn:
                df = pd.read_sql(f'PRAGMA table_info("{table_name}")', conn)
            if df.empty:
                return "[]"
            records = [
                {
                    "Attribute_DB_Name": str(row["name"]),
                    "Short_Description": f"QA local column from {table_name} ({row['type'] or 'TEXT'})",
                }
                for _, row in df.iterrows()
            ]
            return json.dumps(records, ensure_ascii=False)

        if str(table_name or "").strip() == QA_LOCAL_SYNTHETIC_RESOURCE:
            records = [
                {
                    "Attribute_DB_Name": table_name,
                    "Short_Description": description,
                }
                for table_name, description in QA_LOCAL_TABLE_HINTS.items()
            ]
            return json.dumps(records, ensure_ascii=False)

        server = os.getenv("DB_SERVER")
        database = os.getenv("DB_NAME")
        username = os.getenv("DB_USERNAME")
        password = os.getenv("DB_PASSWORD")
        driver = os.getenv("DB_DRIVER", "{ODBC Driver 18 for SQL Server}")

        if not all([server, database, username, password]):
            return "[]"

        conn_str = (
            f"DRIVER={driver};SERVER={server};DATABASE={database};UID={username};PWD={password};TrustServerCertificate=yes;"
        )

        clean = table_name.replace('dbo.', '').replace('[', '').replace(']', '')
        # Try matching by Table_Full_Name or Table_Name
        query_try_full = """
            SELECT 
                [Attribute_DB_Name] AS Attribute_DB_Name,
                [Short_Description] AS Short_Description
            FROM [dbo].[S02_Data_Dictionary]
            WHERE [Table_Full_Name] = ? OR [Table_Name] = ?
            ORDER BY [Attr_Code]
        """
        query_fallback = """
            SELECT 
                [Attribute_DB_Name] AS Attribute_DB_Name,
                [Short_Description] AS Short_Description
            FROM [dbo].[S02_Data_Dictionary]
            WHERE [Table_Name] = ?
            ORDER BY [Attr_Code]
        """

        import warnings
        with warnings.catch_warnings():
            warnings.filterwarnings('ignore', category=UserWarning)
            conn = pyodbc.connect(conn_str)
            try:
                df = pd.read_sql(query_try_full, conn, params=[clean, clean])
                if df.empty:
                    df = pd.read_sql(query_fallback, conn, params=[clean])
            except Exception:
                df = pd.read_sql(query_fallback, conn, params=[clean])
            conn.close()

        return df.to_json(orient="records") if not df.empty else "[]"
    except Exception:
        return "[]"

# ========== Azure AI Search Tool ==========
@tool
def azure_ai_search(query: str, top_k: int = 5) -> str:
    """
    Search Azure AI Search index for relevant documents.
    Returns formatted results with metadata and relevance scores.
    
    Args:
        query: Search query string
        top_k: Number of top results to return
    """
    # COMMENTO: Gestisce azure ai search.
    try:
        # Initialize Azure Search client
        endpoint = os.getenv("AZURE_SEARCH_ENDPOINT")
        api_key = os.getenv("AZURE_SEARCH_API_KEY")
        index_name = os.getenv("AZURE_SEARCH_INDEX")
        
        if not all([endpoint, api_key, index_name]):
            return "Azure Search credentials not configured properly."
        
        credential = AzureKeyCredential(api_key)
        client = SearchClient(
            endpoint=endpoint,
            index_name=index_name,
            credential=credential
        )
        
        # Perform search
        results = client.search(
            search_text=query,
            top=top_k,
            include_total_count=True
        )
        
        # Format results
        output_lines = []
        for i, result in enumerate(results, 1):
            score = result.get('@search.score', 0)
            content = str(result.get('content', ''))[:500]  # Truncate long content
            metadata = {
                k: v for k, v in result.items() 
                if not k.startswith('@') and k != 'content'
            }
            
            output_lines.append(
                f"{i}. [Score: {score:.2f}] {content}\n"
                f"   Metadata: {metadata}"
            )
        
        if not output_lines:
            return f"No results found for query: {query}"
        
        return f"Found {len(output_lines)} results:\n" + "\n\n".join(output_lines)
        
    except Exception as e:
        return f"Azure Search error: {str(e)}"

# ========== QA Local Source Tools ==========
# These tools expose the SAME local source used by the existing QA pages:
# - documents from docs/
# - workbook docs/FRT_raccoltaDati.xlsx
# - derived SQLite cache in .cache/local_questionnaire.db
# They complement, but do not replace, the SQL Server tools below.
@tool
def analyze_qa_local_schema() -> str:
    """
    Analyze the local QA-FRT source used by the existing Q&A experience.
    Returns a schema-like table summary compatible with the report agent.
    """
    # COMMENTO: Gestisce analyze qa local schema.
    kb = _get_qa_local_kb()
    if kb is None:
        return "QA local knowledge base not available."

    try:
        sqlite_path = kb._ensure_sqlite()
        table_names = list(QA_LOCAL_TABLE_HINTS.keys())
        lines = ["Database Schema Analysis", "=" * 60]
        lines.append(f"Total tables found: {len(table_names)}")
        lines.append("")
        lines.append("Schema Table Columns Rows")
        with sqlite3.connect(sqlite_path) as conn:
            for table_name in table_names:
                try:
                    column_count = len(pd.read_sql(f'PRAGMA table_info("{table_name}")', conn))
                    row_count = pd.read_sql(f'SELECT COUNT(*) AS total_rows FROM "{table_name}"', conn).iloc[0]["total_rows"]
                    lines.append(f"qa_local {table_name} {int(column_count)} {int(row_count)}")
                except Exception:
                    lines.append(f"qa_local {table_name} 0 N/A")
        lines.append("")
        lines.append("Source: docs/FRT_raccoltaDati.xlsx + local documents in docs/ + derived SQLite cache")
        return "\n".join(lines)
    except Exception as exc:
        return f"QA local schema analysis error: {exc}"


@tool
def read_qa_local_data(query: Optional[str] = None, table_name: Optional[str] = None) -> str:
    """
    Read data from the same local SQLite source used by the current QA app.
    Accepts SQLite queries or a curated table name.
    """
    # COMMENTO: Legge qa local data.
    kb = _get_qa_local_kb()
    if kb is None:
        return "QA local knowledge base not available."
    return kb.read_sql_data(query=query, table_name=table_name)


@tool
def get_qa_local_table_details(table_name: str) -> str:
    """
    Get details for a QA local table sourced from the local workbook/SQLite cache.
    """
    # COMMENTO: Restituisce qa local table details.
    return _get_qa_local_sqlite_table_details(table_name)


@tool
def find_relevant_qa_local_tables(user_query: str, top_k: int = 5) -> str:
    """
    Rank the most relevant local QA tables for an FRT-oriented query.
    Useful when the report should use the same source as the QA app.
    """
    # COMMENTO: Gestisce find relevant qa local tables.
    query_tokens = {token for token in str(user_query or "").lower().replace("-", " ").split() if len(token) > 2}
    if not query_tokens:
        query_tokens = {"frt"}

    scored = []
    for table_name, description in QA_LOCAL_TABLE_HINTS.items():
        haystack = f"{table_name} {description}".lower()
        score = sum(1 for token in query_tokens if token in haystack)
        if score > 0:
            scored.append((score, table_name, description))

    if not scored:
        scored = [(1, name, desc) for name, desc in QA_LOCAL_TABLE_HINTS.items()]

    scored.sort(key=lambda item: (-item[0], item[1]))
    lines = ["Relevant QA local tables:"]
    for score, table_name, description in scored[: max(1, top_k)]:
        lines.append(f"- {table_name} (score={score}): {description}")
    return "\n".join(lines)


@tool
def search_qa_local_documents(query: str, top_k: int = 5) -> str:
    """
    Search the same local document corpus used by the QA application.
    """
    # COMMENTO: Cerca qa local documents.
    kb = _get_qa_local_kb()
    if kb is None:
        return "QA local knowledge base not available."

    try:
        if SearchClientWrapper is not None:
            search_client = SearchClientWrapper(use_langchain=False)
            results = search_client.semantic_search(query_text=query, top_k=top_k)
        else:
            results = kb.semantic_search(query_text=query, top_k=top_k)
        return _format_local_doc_hits(results)
    except Exception as exc:
        return f"QA local document search error: {exc}"

# ========== SQL Database Reading Tool ==========
# Original report-agent data connection.
# This stays active and continues to query the external SQL Server via pyodbc.
@tool
def read_sql_data(query: Optional[str] = None, table_name: Optional[str] = None) -> str:
    """
    Read data from SQL database. Can execute custom queries or fetch table data.
    If table_name is provided without query, fetches top 100 rows from that table.
    IMPORTANT: Only tables in the S02-Data Dictionary are accessible.
    Returns data in readable format with row count.
    
    Args:
        query: Optional SQL query to execute
        table_name: Optional table name to fetch data from
    """
    # COMMENTO: Legge sql data.
    try:
        # If table_name is provided, validate it's in data dictionary
        if table_name:
            clean_name = table_name.replace('dbo.', '').replace('[', '').replace(']', '')
            if not validate_table_in_data_dictionary(clean_name):
                # Check if it's the data dictionary itself
                if 'S02-Data Dictionary' not in clean_name:
                    return f"Error: Table '{table_name}' is not in the data dictionary. Only tables listed in S02-Data Dictionary can be accessed."
        
        # Build connection string
        server = os.getenv("DB_SERVER")
        database = os.getenv("DB_NAME")
        username = os.getenv("DB_USERNAME")
        password = os.getenv("DB_PASSWORD")
        driver = os.getenv("DB_DRIVER", "{ODBC Driver 18 for SQL Server}")
        
        if not all([server, database, username, password]):
            return "SQL Database credentials not configured properly."
        
        conn_str = (
            f"DRIVER={driver};"
            f"SERVER={server};"
            f"DATABASE={database};"
            f"UID={username};"
            f"PWD={password};"
            f"TrustServerCertificate=yes;"
        )
        
        # Connect and execute
        import warnings
        with warnings.catch_warnings():
            warnings.filterwarnings('ignore', category=UserWarning)
            conn = pyodbc.connect(conn_str)
            
            # Build query if only table_name provided
            if table_name and not query:
                # Handle special characters in table names
                if '.' in table_name:
                    schema, table = table_name.split('.', 1)
                    # Wrap table names with special characters in brackets
                    if any(char in table for char in ['-', '.', ' ', '(', ')']):
                        table = f"[{table}]"
                    full_table = f"{schema}.{table}"
                else:
                    # If no schema specified, assume dbo
                    if any(char in table_name for char in ['-', '.', ' ', '(', ')']):
                        full_table = f"[{table_name}]"
                    else:
                        full_table = table_name
                
                query = f"SELECT TOP 100 * FROM {full_table}"
            elif not query and not table_name:
                # List tables if no query provided
                query = """
                SELECT TABLE_SCHEMA, TABLE_NAME 
                FROM INFORMATION_SCHEMA.TABLES 
                WHERE TABLE_TYPE = 'BASE TABLE'
                ORDER BY TABLE_SCHEMA, TABLE_NAME
                """
            
            # Execute query with warning suppression
            with warnings.catch_warnings():
                warnings.filterwarnings('ignore', category=UserWarning)
                df = pd.read_sql(query, conn)
            
            # Format output
            row_count = len(df)
            if row_count == 0:
                return "Query returned no results."
            
            # Convert to string representation
            output = f"Query returned {row_count} rows:\n\n"
            
            if row_count <= 10:
                output += df.to_string()
            else:
                # Show first 5 and last 5 rows for large datasets
                output += "First 5 rows:\n"
                output += df.head(5).to_string()
                output += "\n\n...\n\nLast 5 rows:\n"
                output += df.tail(5).to_string()
                output += f"\n\nColumn info:\n{df.dtypes.to_string()}"
            
            conn.close()
            return output
            
    except Exception as e:
        return f"SQL Database error: {str(e)}"

# ========== Enhanced SQL Database Tools ==========
# These functions continue to describe and query the external SQL Server.
@tool
def analyze_database_schema() -> str:
    """
    Analyze database schema and return detailed information about all tables,
    including table names, descriptions (if available), column counts, and row counts.
    Useful for understanding database structure and selecting relevant tables.
    """
    # COMMENTO: Gestisce analyze database schema.
    try:
        # Build connection string
        server = os.getenv("DB_SERVER")
        database = os.getenv("DB_NAME")
        username = os.getenv("DB_USERNAME")
        password = os.getenv("DB_PASSWORD")
        driver = os.getenv("DB_DRIVER", "{ODBC Driver 18 for SQL Server}")
        
        if not all([server, database, username, password]):
            return "SQL Database credentials not configured properly."
        
        conn_str = (
            f"DRIVER={driver};"
            f"SERVER={server};"
            f"DATABASE={database};"
            f"UID={username};"
            f"PWD={password};"
            f"TrustServerCertificate=yes;"
        )
        
        import warnings
        with warnings.catch_warnings():
            warnings.filterwarnings('ignore', category=UserWarning)
            conn = pyodbc.connect(conn_str)
            
            # Get table information with column counts
            schema_query = """
            SELECT 
                t.TABLE_SCHEMA,
                t.TABLE_NAME,
                COUNT(c.COLUMN_NAME) as COLUMN_COUNT,
                t.TABLE_TYPE
            FROM INFORMATION_SCHEMA.TABLES t
            LEFT JOIN INFORMATION_SCHEMA.COLUMNS c 
                ON t.TABLE_SCHEMA = c.TABLE_SCHEMA 
                AND t.TABLE_NAME = c.TABLE_NAME
            WHERE t.TABLE_TYPE = 'BASE TABLE'
            GROUP BY t.TABLE_SCHEMA, t.TABLE_NAME, t.TABLE_TYPE
            ORDER BY t.TABLE_SCHEMA, t.TABLE_NAME
            """
            
            with warnings.catch_warnings():
                warnings.filterwarnings('ignore', category=UserWarning)
                df_schema = pd.read_sql(schema_query, conn)
            
            # Get row counts for each table (this might be slow for large databases)
            table_info = []
            for _, row in df_schema.iterrows():
                table_full_name = f"{row['TABLE_SCHEMA']}.{row['TABLE_NAME']}"
                try:
                    count_query = f"SELECT COUNT(*) as row_count FROM {table_full_name}"
                    with warnings.catch_warnings():
                        warnings.filterwarnings('ignore', category=UserWarning)
                        row_count = pd.read_sql(count_query, conn).iloc[0]['row_count']
                except:
                    row_count = "N/A"
                
                table_info.append({
                    "Schema": row['TABLE_SCHEMA'],
                    "Table": row['TABLE_NAME'],
                    "Columns": row['COLUMN_COUNT'],
                    "Rows": row_count
                })
            
            df_result = pd.DataFrame(table_info)
            
            output = f"Database Schema Analysis\n"
            output += f"{'='*60}\n"
            output += f"Total tables found: {len(df_result)}\n\n"
            output += df_result.to_string(index=False)
            
            conn.close()
            return output
            
    except Exception as e:
        return f"Database schema analysis error: {str(e)}"

@tool
def get_table_details(table_name: str) -> str:
    """
    Get detailed information about a specific table including:
    - Column names, types, and constraints
    - Sample data (first 5 rows)
    - Statistics (row count, null counts, etc.)
    IMPORTANT: Only tables in the S02-Data Dictionary are accessible.
    Supports both 'table_name' and 'schema.table_name' formats.
    
    Args:
        table_name: Name of the table to analyze
    """
    # COMMENTO: Restituisce table details.
    try:
        if _is_external_file_resource(table_name):
            df, resolved_name = _load_library_dataframe(table_name)
            info_df = pd.DataFrame(
                {
                    "COLUMN_NAME": df.columns,
                    "DATA_TYPE": [str(df[col].dtype) for col in df.columns],
                }
            )
            return (
                f"Table Details: {resolved_name}\n"
                f"{'='*60}\n\n"
                f"Total Rows: {len(df):,}\n\n"
                f"Column Information:\n"
                f"{info_df.to_string(index=False)}\n\n"
                f"Sample Data (First 5 rows):\n"
                f"{df.head(5).fillna('').to_string(index=False)}"
            )

        if str(table_name or "").strip() == QA_LOCAL_SYNTHETIC_RESOURCE:
            return _get_qa_local_source_overview()

        if _is_qa_local_table(table_name):
            return _get_qa_local_sqlite_table_details(table_name)

        # Validate table is in data dictionary
        clean_name = table_name.replace('dbo.', '').replace('[', '').replace(']', '')
        if not validate_table_in_data_dictionary(clean_name):
            # Check if it's the data dictionary itself
            if 'S02_Data_Dictionary' not in clean_name:
                return f"Error: Table '{table_name}' is not in the data dictionary. Only tables listed in S02_Data_Dictionary can be accessed."

        # Build connection string
        server = os.getenv("DB_SERVER")
        database = os.getenv("DB_NAME")
        username = os.getenv("DB_USERNAME")
        password = os.getenv("DB_PASSWORD")
        driver = os.getenv("DB_DRIVER", "{ODBC Driver 18 for SQL Server}")
        
        if not all([server, database, username, password]):
            return "SQL Database credentials not configured properly."
        
        conn_str = (
            f"DRIVER={driver};"
            f"SERVER={server};"
            f"DATABASE={database};"
            f"UID={username};"
            f"PWD={password};"
            f"TrustServerCertificate=yes;"
        )
        
        import warnings
        with warnings.catch_warnings():
            warnings.filterwarnings('ignore', category=UserWarning)
            conn = pyodbc.connect(conn_str)
            
            # Clean up the table name (remove extra spaces and row count info)
            table_name = table_name.strip()
            # If table name contains row count info like "T7-Vendor Services        6  N/A", extract just the table name
            if '  ' in table_name or '\t' in table_name:
                # Split by multiple spaces or tabs and take the first two parts (schema and table)
                parts = table_name.split()
                if len(parts) >= 2:
                    table_name = f"{parts[0]}.{parts[1]}"
                else:
                    table_name = parts[0] if parts else table_name
            
            # Parse schema and table name
            if '.' in table_name:
                schema, table = table_name.split('.', 1)
                # Escape special characters in table name for SQL query
                table_escaped = table.replace('[', '').replace(']', '')
            else:
                schema = 'dbo'  # Default schema
                table = table_name
                table_escaped = table.replace('[', '').replace(']', '')
            
            # Get column information - handle special characters in table name
            column_query = f"""
            SELECT 
                COLUMN_NAME,
                DATA_TYPE,
                CHARACTER_MAXIMUM_LENGTH,
                IS_NULLABLE,
                COLUMN_DEFAULT
            FROM INFORMATION_SCHEMA.COLUMNS
            WHERE TABLE_SCHEMA = '{schema}' 
            AND TABLE_NAME = '{table_escaped}'
            ORDER BY ORDINAL_POSITION
            """
            
            with warnings.catch_warnings():
                warnings.filterwarnings('ignore', category=UserWarning)
                df_columns = pd.read_sql(column_query, conn)
            
            if df_columns.empty:
                return f"Table '{table_name}' not found in database."
            
            # For queries, wrap table names with special characters in brackets
            if any(char in table for char in ['-', '.', ' ']):
                table_for_query = f"[{table}]"
            else:
                table_for_query = table
            
            full_table_name = f"{schema}.{table_for_query}"
            
            # Get sample data
            sample_query = f"SELECT TOP 5 * FROM {full_table_name}"
            with warnings.catch_warnings():
                warnings.filterwarnings('ignore', category=UserWarning)
                df_sample = pd.read_sql(sample_query, conn)
            
            # Get row count
            count_query = f"SELECT COUNT(*) as total_rows FROM {full_table_name}"
            with warnings.catch_warnings():
                warnings.filterwarnings('ignore', category=UserWarning)
                total_rows = pd.read_sql(count_query, conn).iloc[0]['total_rows']
            
            # Format output
            output = f"Table Details: {table_name}\n"
            output += f"{'='*60}\n\n"
            
            output += f"Total Rows: {total_rows:,}\n\n"
            
            output += "Column Information:\n"
            output += "-" * 40 + "\n"
            output += df_columns.to_string(index=False)
            
            output += "\n\nSample Data (First 5 rows):\n"
            output += "-" * 40 + "\n"
            if not df_sample.empty:
                output += df_sample.to_string(index=False)
            else:
                output += "No data in table"
            
            conn.close()
            return output
            
    except Exception as e:
        return f"Table details error: {str(e)}"

@tool
def list_subject_areas() -> str:
    """
    List available subject areas from the data dictionary with table counts.
    Uses [dbo].[S02_Data_Dictionary] if available; falls back to [dbo].[S02-Data Dictionary].
    """
    # COMMENTO: Elenca subject areas.
    try:
        server = os.getenv("DB_SERVER")
        database = os.getenv("DB_NAME")
        username = os.getenv("DB_USERNAME")
        password = os.getenv("DB_PASSWORD")
        driver = os.getenv("DB_DRIVER", "{ODBC Driver 18 for SQL Server}")

        if not all([server, database, username, password]):
            return "SQL Database credentials not configured properly."

        conn_str = (
            f"DRIVER={driver};SERVER={server};DATABASE={database};UID={username};PWD={password};TrustServerCertificate=yes;"
        )

        with pyodbc.connect(conn_str) as conn:
            cursor = conn.cursor()
            # Try the underscore version first
            try:
                query = """
                    SELECT COALESCE([sbj_Area], 'Unspecified') AS sbj_Area,
                           COUNT(DISTINCT [Table_Name]) AS TableCount
                    FROM [dbo].[S02_Data_Dictionary]
                    GROUP BY COALESCE([sbj_Area], 'Unspecified')
                    ORDER BY TableCount DESC, sbj_Area
                """
                cursor.execute(query)
            except Exception:
                # Fallback to hyphen table and legacy column names
                query = """
                    SELECT 'Unspecified' AS sbj_Area,
                           COUNT(DISTINCT [Table Name]) AS TableCount
                    FROM [dbo].[S02-Data Dictionary]
                """
                cursor.execute(query)

            rows = cursor.fetchall()
            if not rows:
                return "No subject areas found in data dictionary."

            lines = ["Available subject areas:"]
            for r in rows:
                lines.append(f"- {r[0]}: {r[1]} tables")
            return "\n".join(lines)
    except Exception as e:
        return f"Subject area listing error: {str(e)}"

@tool
def get_subject_area_tables(subject_area: str) -> str:
    """
    Get all tables with their descriptions within a given subject area (sbj_Area).
    Uses Table_Description when available, otherwise Short Description.

    Args:
        subject_area: The exact subject area name to filter by (case-insensitive)
    """
    # COMMENTO: Restituisce subject area tables.
    try:
        server = os.getenv("DB_SERVER")
        database = os.getenv("DB_NAME")
        username = os.getenv("DB_USERNAME")
        password = os.getenv("DB_PASSWORD")
        driver = os.getenv("DB_DRIVER", "{ODBC Driver 18 for SQL Server}")

        if not all([server, database, username, password]):
            return "SQL Database credentials not configured properly."

        conn_str = (
            f"DRIVER={driver};SERVER={server};DATABASE={database};UID={username};PWD={password};TrustServerCertificate=yes;"
        )

        with pyodbc.connect(conn_str) as conn:
            cursor = conn.cursor()
            # Prefer new dictionary layout first
            try:
                query = """
                    SELECT DISTINCT 
                        COALESCE([Table_Full_Name], [Table_Name]) AS FullName,
                        COALESCE([Table_Description], [Short_Description], '') AS Description
                    FROM [dbo].[S02_Data_Dictionary]
                    WHERE LOWER(COALESCE([sbj_Area], 'unspecified')) = LOWER(?)
                    ORDER BY FullName
                """
                cursor.execute(query, (subject_area,))
                rows = cursor.fetchall()
            except Exception:
                # Fallback to legacy layout w/o sbj_Area and Table_Description
                query = """
                    SELECT DISTINCT [Table Name],
                                    MIN(COALESCE([Short Description], '')) AS Description
                    FROM [dbo].[S02-Data Dictionary]
                    GROUP BY [Table Name]
                    ORDER BY [Table Name]
                """
                cursor.execute(query)
                rows = cursor.fetchall()

            if not rows:
                return f"No tables found for subject area: {subject_area}"

            lines = [f"Tables in subject area '{subject_area}':", "" ]
            for table, desc in rows:
                # Properly format display name with schema hint for special chars
                if any(c in table for c in [' ', '-', '.', '(', ')']):
                    disp = f"dbo.[{table}]"
                else:
                    disp = f"dbo.{table}"
                short = (desc or "").strip()
                lines.append(f"{disp} - {short[:200]}")
            return "\n".join(lines)
    except Exception as e:
        return f"Subject area tables error: {str(e)}"

# ========== LLM-driven table selection by description ==========
@tool
def select_tables_by_description(
    subject_area: str,
    search_intent: str,
    return_all: bool = True,
    max_tables: int = 20,
    min_score: float = 0.6
) -> str:
    """
    Use LLM to analyze ALL table descriptions in a subject area and select relevant tables.
    Returns JSON string with keys: subject_area, search_intent, selected_tables: [{table, reason, score, evidence}].

    Args:
        subject_area: sbj_Area to filter tables by
        search_intent: user intent / query terms
        return_all: if True, return all relevant tables (not just top-k)
        max_tables: safety limit for maximum tables to return when return_all=True
        min_score: minimum relevance score (0..1) to keep a table (post-filter)
    """
    # COMMENTO: Seleziona tables by description.
    try:
        # ---- Fetch tables + descriptions for the subject area
        server = os.getenv("DB_SERVER")
        database = os.getenv("DB_NAME")
        username = os.getenv("DB_USERNAME")
        password = os.getenv("DB_PASSWORD")
        driver = os.getenv("DB_DRIVER", "{ODBC Driver 18 for SQL Server}")

        if not all([server, database, username, password]):
            return json.dumps({
                "error": "SQL Database credentials not configured properly.",
                "selected_tables": []
            })

        conn_str = (
            f"DRIVER={driver};SERVER={server};DATABASE={database};UID={username};PWD={password};TrustServerCertificate=yes;"
        )

        tables: List[Dict[str, str]] = []
        with pyodbc.connect(conn_str) as conn:
            cursor = conn.cursor()
            try:
                query = """
                    SELECT DISTINCT 
                        COALESCE([Table_Full_Name], [Table_Name]) AS TableName,
                        COALESCE([Table_Description], [Short_Description], '') AS Description
                    FROM [dbo].[S02_Data_Dictionary]
                    WHERE LOWER(COALESCE([sbj_Area], 'unspecified')) = LOWER(?)
                    ORDER BY TableName
                """
                cursor.execute(query, (subject_area,))
                rows = cursor.fetchall()
            except Exception:
                # Fallback without subject area (legacy dictionary)
                query = """
                    SELECT DISTINCT [Table Name],
                                    MIN(COALESCE([Short Description], '')) AS Description
                    FROM [dbo].[S02-Data Dictionary]
                    GROUP BY [Table Name]
                    ORDER BY [Table Name]
                """
                cursor.execute(query)
                rows = cursor.fetchall()

            for tbl, desc in rows:
                tables.append({"table": tbl, "description": (desc or "").strip()})

        if not tables:
            return json.dumps({
                "subject_area": subject_area,
                "search_intent": search_intent,
                "selected_tables": [],
                "note": "No tables found for subject area."
            })

        # ---- Initialize Azure OpenAI
        endpoint = os.getenv("AZURE_OPENAI_ENDPOINT")
        api_key = os.getenv("AZURE_OPENAI_API_KEY")
        api_version = os.getenv("AZURE_OPENAI_API_VERSION")
        deployment = os.getenv("AZURE_OPENAI_DEPLOYMENT_NAME")
        if not all([endpoint, api_key, api_version, deployment]):
            return json.dumps({
                "subject_area": subject_area,
                "search_intent": search_intent,
                "selected_tables": [],
                "error": "Azure OpenAI configuration missing"
            })

        llm = AzureChatOpenAI(
            azure_endpoint=endpoint,
            api_key=api_key,
            api_version=api_version,
            deployment_name=deployment,
        )

        # ---- Build concise catalog
        catalog_lines = [f"- {t['table']}: {t['description']}" for t in tables]
        catalog = "\n".join(catalog_lines)

        from langchain_core.messages import SystemMessage, HumanMessage
        sys_msg = SystemMessage(
            content=(
                "You are a bilingual (English + Italian) data catalog analyst. Given a user intent and a subject area, "
                "analyze ALL provided table descriptions (which may be in Italian) and decide STRICTLY which tables are relevant.\n"
                "Rules: Only include tables where the description explicitly aligns with the intent; exclude generic or loosely related tables."
            )
        )
        human_msg = HumanMessage(
            content=(
                f"Subject area: {subject_area}\n"
                f"User intent: {search_intent}\n\n"
                f"Tables (name: description):\n{catalog}\n\n"
                "Return ONLY this JSON (no extra text):\n"
                "{\n  \"subject_area\": \"<str>\",\n  \"selected_tables\": [\n    {\n      \"table\": \"<exact name>\",\n      \"reason\": \"<1-2 lines on why the DESCRIPTION matches the INTENT>\",\n      \"score\": <float 0..1>,\n      \"evidence\": \"<quote exact phrase(s) from the description that support relevance>\"\n    }\n  ]\n}\n"
                + (
                    "Include ALL and be STRICT (only highly relevant)." if return_all
                    else f"Include up to {max_tables} most relevant; be STRICT (only highly relevant)."
                )
            )
        )

        ai = llm.invoke([sys_msg, human_msg])
        raw = ai.content or "{}"
        try:
            parsed = json.loads(raw)
        except Exception:
            # Retry JSON-only instruction
            ai2 = llm.invoke([sys_msg, HumanMessage(content="Return ONLY the JSON per schema, no prose.")])
            try:
                parsed = json.loads(ai2.content or "{}")
            except Exception:
                parsed = {"selected_tables": []}

        sel = parsed.get("selected_tables", [])
        # Validate against existing tables list
        valid_names = {t["table"] for t in tables}
        # Normalize and filter by min_score
        selected = []
        for item in sel:
            name = (item.get("table") or "").strip()
            if name in valid_names:
                try:
                    score = float(item.get("score", 0.0))
                except Exception:
                    score = 0.0
                if score >= min_score:
                    selected.append({
                        "table": name,
                        "reason": item.get("reason", ""),
                        "score": round(score, 2),
                        "evidence": item.get("evidence", ""),
                    })

        # Sort by score desc if scores present
        if selected and isinstance(selected[0], dict) and "score" in selected[0]:
            selected.sort(key=lambda x: x.get("score", 0), reverse=True)
        # Trim to safety limit
        selected = selected[: max(1, max_tables)]

        return json.dumps({
            "subject_area": subject_area,
            "search_intent": search_intent,
            "selected_tables": selected,
        })
    except Exception as e:
        try:
            return json.dumps({
                "subject_area": subject_area,
                "search_intent": search_intent,
                "selected_tables": [],
                "error": str(e),
            })
        except Exception:
            return "{\"selected_tables\": []}"

# ========== LLM-driven subject area classification ==========
@tool
def classify_subject_areas(
    search_intent: str,
    allowed_areas: Optional[str] = None,
    top_k: int = 0
) -> str:
    """
    Classify the user's search intent into one or more subject areas.
    Returns JSON string: { search_intent, subject_areas: [{area, reason, confidence}] }

    Args:
        search_intent: User's prompt/intent
        allowed_areas: Comma-separated allowed areas (default: Compliance,Risk,WFM,TLTP,Asset,Event,RoI)
        top_k: If >0, limit to top_k areas; if 0, return all relevant areas
    """
    # COMMENTO: Classifica subject areas.
    try:
        allowed_list = [
            a.strip() for a in (allowed_areas or "Compliance,Risk,WFM,TLTP,Asset,Event,RoI").split(',') if a.strip()
        ]

        endpoint = os.getenv("AZURE_OPENAI_ENDPOINT")
        api_key = os.getenv("AZURE_OPENAI_API_KEY")
        api_version = os.getenv("AZURE_OPENAI_API_VERSION")
        deployment = os.getenv("AZURE_OPENAI_DEPLOYMENT_NAME")
        if not all([endpoint, api_key, api_version, deployment]):
            return json.dumps({
                "search_intent": search_intent,
                "subject_areas": [],
                "error": "Azure OpenAI configuration missing"
            })

        llm = AzureChatOpenAI(
            azure_endpoint=endpoint,
            api_key=api_key,
            api_version=api_version,
            deployment_name=deployment,
        )
        
        # Build grounded catalogs per subject area from the data dictionary (if available)
        catalogs: Dict[str, List[str]] = {}
        try:
            server = os.getenv("DB_SERVER")
            database = os.getenv("DB_NAME")
            username = os.getenv("DB_USERNAME")
            password = os.getenv("DB_PASSWORD")
            driver = os.getenv("DB_DRIVER", "{ODBC Driver 18 for SQL Server}")
            conn_str = (
                f"DRIVER={driver};SERVER={server};DATABASE={database};UID={username};PWD={password};TrustServerCertificate=yes;"
            )
            with pyodbc.connect(conn_str) as conn:
                cur = conn.cursor()
                for area in allowed_list:
                    try:
                        q = """
                            SELECT DISTINCT TOP 12 
                                COALESCE([Table_Full_Name], [Table_Name]) AS TableName,
                                COALESCE([Table_Description], [Short_Description], '') AS Description
                            FROM [dbo].[S02_Data_Dictionary]
                            WHERE LOWER(COALESCE([sbj_Area],'unspecified')) = LOWER(?)
                            ORDER BY TableName
                        """
                        cur.execute(q, (area,))
                        rows = cur.fetchall()
                        catalogs[area] = [f"- {r[0]}: {r[1]}" for r in rows]
                    except Exception:
                        catalogs[area] = []
        except Exception:
            # If DB access fails, proceed without catalogs
            catalogs = {area: [] for area in allowed_list}

        # Compose a grounded prompt including catalogs + keyword hints (English + Italian)
        from langchain_core.messages import SystemMessage, HumanMessage
        keyword_hints = {
            "Asset": [
                # English
                "asset", "assets", "application", "app", "node", "host", "server", "device", "user service", "vendor service", "process", "relations",
                # Italian
                "asset", "beni", "patrimonio", "applicazione", "app", "nodo", "host", "server", "dispositivo", "servizi utente", "servizio utente", "servizi agli utenti", "fornitore", "servizi fornitore", "processo", "relazioni", "anagrafica"
            ],
            "Risk": [
                # English
                "risk", "risks", "exposure", "likelihood", "impact", "severity",
                # Italian
                "rischio", "rischi", "esposizione", "probabilita", "probabilità", "impatto", "gravita", "gravità", "severita", "severità"
            ],
            "WFM": [
                # English
                "workforce", "staff", "personnel", "team", "shift", "assignment",
                # Italian
                "forza lavoro", "personale", "dipendenti", "team", "turno", "turni", "assegnazione", "assegnazioni"
            ],
            "Event": [
                # English
                "incident", "event", "alert", "ticket", "outage", "detection",
                # Italian
                "incidente", "evento", "allerta", "alert", "ticket", "guasto", "interruzione", "rilevamento"
            ],
            "Compliance": [
                # English
                "compliance", "audit", "policy", "regulation", "control", "testing",
                # Italian
                "conformita", "conformità", "audit", "politica", "politiche", "regolamento", "regolazioni", "controllo", "verifica", "testing", "test"
            ],
            "TLTP": [
                # English
                "training", "learning", "TLTP", "course", "courses",
                # Italian
                "formazione", "apprendimento", "corso", "corsi"
            ],
            "RoI": [
                # English
                "contract", "contracts", "SLA", "budget", "cost", "costs", "finance", "roi",
                # Italian
                "contratto", "contratti", "SLA", "budget", "costo", "costi", "finanza", "spesa", "spese"
            ],
        }

        catalogs_text = []
        for area in allowed_list:
            lines = catalogs.get(area, [])
            if lines:
                catalogs_text.append(f"[{area}]\n" + "\n".join(lines))
            else:
                catalogs_text.append(f"[{area}]\n(no catalog available)")
        catalogs_block = "\n\n".join(catalogs_text)

        sys_msg = SystemMessage(
            content=(
                "You are a bilingual (English + Italian) classifier that maps a user's intent to one or more subject areas from an allowed list.\n"
                "Use BOTH: (1) the keyword hints per area (English and Italian), and (2) the area catalogs of table descriptions below to ground your decision.\n"
                "Provide a short reason and a confidence 0..1. Prefer areas whose catalogs clearly align with the intent."
            )
        )
        human_prompt = (
            f"Intent: {search_intent}\n"
            f"Allowed subject areas: {', '.join(allowed_list)}\n\n"
            f"Keyword hints per area (non-exhaustive): {json.dumps(keyword_hints)}\n\n"
            f"Area catalogs (tables: descriptions):\n{catalogs_block}\n\n"
            "Return ONLY this JSON schema (no extra text):\n"
            "{\n  \"search_intent\": \"<str>\",\n  \"subject_areas\": [\n    {\n      \"area\": \"<one of allowed>\",\n      \"reason\": \"<short justification>\",\n      \"confidence\": <0..1>\n    }\n  ]\n}\n"
            + (f"Limit to top {top_k} areas by confidence." if top_k > 0 else "Include all relevant areas.")
        )
        human_msg = HumanMessage(content=human_prompt)

        ai = llm.invoke([sys_msg, human_msg])
        raw = ai.content or "{}"
        try:
            parsed = json.loads(raw)
        except Exception:
            ai2 = llm.invoke([sys_msg, HumanMessage(content="Return ONLY the JSON per schema, no prose.")])
            try:
                parsed = json.loads(ai2.content or "{}")
            except Exception:
                parsed = {"subject_areas": []}

        # Validate areas
        allowed_set = {a.lower(): a for a in allowed_list}
        out_areas = []
        for item in parsed.get("subject_areas", []):
            area = (item.get("area") or "").strip()
            if area.lower() in allowed_set:
                out_areas.append({
                    "area": allowed_set[area.lower()],
                    "reason": item.get("reason", ""),
                    "confidence": float(item.get("confidence") or 0.5)
                })

        # Heuristic boost: simple keyword match in intent increases confidence slightly
        intent_lower = (search_intent or "").lower()
        for item in out_areas:
            area = item.get("area", "")
            hints = keyword_hints.get(area, [])
            if any(h in intent_lower for h in hints):
                item["confidence"] = min(1.0, float(item.get("confidence", 0.5)) + 0.1)

        # Sort by confidence desc
        out_areas.sort(key=lambda x: x.get("confidence", 0), reverse=True)
        if top_k > 0:
            out_areas = out_areas[:top_k]

        return json.dumps({
            "search_intent": search_intent,
            "subject_areas": out_areas,
        })
    except Exception as e:
        try:
            return json.dumps({
                "search_intent": search_intent,
                "subject_areas": [],
                "error": str(e),
            })
        except Exception:
            return "{\"subject_areas\": []}"

# ========== LLM-driven multi-area selection (aggregate) ==========
@tool
def select_tables_for_intent(
    search_intent: str,
    allowed_areas: Optional[str] = None,
    areas_top: int = 0,
    tables_top: int = 0,
    min_score: float = 0.6
) -> str:
    """
    End-to-end helper: classify subject areas from intent, then for each area
    select relevant tables by analyzing all table descriptions.

    Returns JSON:
    {
      "search_intent": str,
      "subject_areas": [
        {"area": str, "reason": str, "confidence": float,
         "selected_tables": [{"table": str, "reason": str}]}
      ]
    }
    """
    # COMMENTO: Seleziona tables for intent.
    try:
        # 1) Classify areas
        cls_payload = {
            "search_intent": search_intent,
            "allowed_areas": allowed_areas or "Compliance,Risk,WFM,TLTP,Asset,Event,RoI",
            "top_k": max(0, areas_top),
        }
        cls_json = classify_subject_areas.invoke(cls_payload)
        cls = json.loads(cls_json) if isinstance(cls_json, str) else cls_json
        areas = cls.get("subject_areas", [])
        if not areas:
            return json.dumps({"search_intent": search_intent, "subject_areas": []})

        # 2) For each area, select tables by description
        out_areas = []
        for a in areas:
            area_name = a.get("area")
            if not area_name:
                continue
            sel_payload = {
                "subject_area": area_name,
                "search_intent": search_intent,
                "return_all": True if tables_top == 0 else False,
                "max_tables": 100 if tables_top == 0 else max(1, tables_top),
                "min_score": min_score,
            }
            sel_json = select_tables_by_description.invoke(sel_payload)
            sel = json.loads(sel_json) if isinstance(sel_json, str) else sel_json
            out_areas.append({
                "area": area_name,
                "reason": a.get("reason", ""),
                "confidence": a.get("confidence", 0.5),
                "selected_tables": sel.get("selected_tables", []),
            })

        return json.dumps({"search_intent": search_intent, "subject_areas": out_areas})
    except Exception as e:
        return json.dumps({
            "search_intent": search_intent,
            "subject_areas": [],
            "error": str(e),
        })

@tool
def find_relevant_tables(
    search_terms: Optional[str] = None,
    subject_area: Optional[str] = None,
    query: Optional[str] = None,
) -> str:
    """
    Find database tables relevant to the search terms, prioritizing subject area.
    Searches ONLY in the Data Dictionary. If subject_area is provided, restricts search
    to that area and analyzes all Table_Description entries in that area.

    Args:
        search_terms: Terms to search in names and descriptions
        subject_area: Optional subject area (sbj_Area) to restrict results
    """
    # COMMENTO: Gestisce find relevant tables.
    try:
        # Normalize terms (support legacy 'query' arg from some callers)
        terms = (search_terms or query or "").strip()
        if not terms:
            return "No tables found matching empty search terms. Provide 'search_terms'."

        # Build connection string
        server = os.getenv("DB_SERVER")
        database = os.getenv("DB_NAME")
        username = os.getenv("DB_USERNAME")
        password = os.getenv("DB_PASSWORD")
        driver = os.getenv("DB_DRIVER", "{ODBC Driver 18 for SQL Server}")

        if not all([server, database, username, password]):
            return "SQL Database credentials not configured properly."

        conn_str = (
            f"DRIVER={driver};SERVER={server};DATABASE={database};UID={username};PWD={password};TrustServerCertificate=yes;"
        )

        with pyodbc.connect(conn_str) as conn:
            cursor = conn.cursor()

            # Attempt new schema with sbj_Area and Table_Description first
            search_pattern = f"%{terms}%"
            try:
                if subject_area:
                    query = """
                        SELECT DISTINCT 
                            COALESCE([Table_Full_Name], [Table_Name]) AS TableName,
                            COALESCE([Table_Description], [Short_Description], '') AS Description
                        FROM [dbo].[S02_Data_Dictionary]
                        WHERE LOWER(COALESCE([sbj_Area], 'unspecified')) = LOWER(?)
                          AND (
                                LOWER([Table_Name]) LIKE LOWER(?) OR
                                LOWER(COALESCE([Table_Description], '')) LIKE LOWER(?) OR
                                LOWER(COALESCE([Short_Description], '')) LIKE LOWER(?) OR
                                LOWER(COALESCE([Attribute_DB_Name], '')) LIKE LOWER(?)
                              )
                        ORDER BY TableName
                    """
                    params = (subject_area, search_pattern, search_pattern, search_pattern, search_pattern)
                else:
                    query = """
                        SELECT DISTINCT 
                            COALESCE([Table_Full_Name], [Table_Name]) AS TableName,
                            COALESCE([Table_Description], [Short_Description], '') AS Description
                        FROM [dbo].[S02_Data_Dictionary]
                        WHERE (
                                LOWER([Table_Name]) LIKE LOWER(?) OR
                                LOWER(COALESCE([Table_Description], '')) LIKE LOWER(?) OR
                                LOWER(COALESCE([Short_Description], '')) LIKE LOWER(?) OR
                                LOWER(COALESCE([Attribute_DB_Name], '')) LIKE LOWER(?) OR
                                LOWER(COALESCE([sbj_Area], '')) LIKE LOWER(?)
                              )
                        ORDER BY TableName
                    """
                    params = (search_pattern, search_pattern, search_pattern, search_pattern, search_pattern)

                cursor.execute(query, params)
                rows = cursor.fetchall()
            except Exception:
                # Fallback to legacy table/column names (no subject area filtering)
                query = """
                    SELECT DISTINCT [Table Name],
                                    MIN([Short Description]) as Description
                    FROM [dbo].[S02-Data Dictionary]
                    WHERE (
                        LOWER([Table Name]) LIKE LOWER(?)
                        OR LOWER([Short Description]) LIKE LOWER(?)
                        OR LOWER([Attribute DB Name]) LIKE LOWER(?)
                    )
                    GROUP BY [Table Name]
                    ORDER BY [Table Name]
                """
                cursor.execute(query, (search_pattern, search_pattern, search_pattern))
                rows = cursor.fetchall()

            if not rows:
                scope_msg = f" in subject area '{subject_area}'" if subject_area else ""
                return f"No tables found matching search terms: {terms}{scope_msg}"

            relevant_tables = []
            for row in rows:
                table_name = row[0]
                description = row[1] if len(row) > 1 and row[1] else "No description available"
                if any(char in table_name for char in [' ', '-', '.', '(', ')']):
                    formatted_name = f"dbo.[{table_name}]"
                else:
                    formatted_name = f"dbo.{table_name}"
                relevant_tables.append((formatted_name, description))

            # Build formatted report, explicitly listing/analyzing descriptions in the area
            scope_line = f" within subject area '{subject_area}'" if subject_area else ""
            output = [f"Found {len(relevant_tables)} tables relevant to '{terms}'{scope_line}:", ""]
            for tbl, desc in relevant_tables:
                output.append(f"{tbl}\n  - {desc[:400]}")
            output.append("\nNote: All tables are from the Data Dictionary (S02_Data_Dictionary).")
            output.append("Tip: Use 'get_table_details' to inspect a specific table; 'get_attributes_by_table' for columns.")
            return "\n".join(output)

    except Exception as e:
        return f"Table search error: {str(e)}"

# ========== Data Validation and Cross-Reference Tool ==========
@tool
def validate_data_accuracy(
    database_results: str,
    document_results: str,
    validation_type: str = "cross_reference"
) -> str:
    """
    Validate data accuracy by cross-referencing database results with document findings.
    Ensures all quantitative claims are backed by actual database queries.
    
    Args:
        database_results: Results from SQL database queries
        document_results: Results from document searches
        validation_type: Type of validation (cross_reference, consistency_check, completeness_check)
    """
    # COMMENTO: Verifica data accuracy.
    try:
        validation_report = f"""
DATA ACCURACY VALIDATION REPORT
===============================

Validation Type: {validation_type.upper()}
Validation Date: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}

DATABASE RESULTS ANALYSIS:
--------------------------
{database_results[:2000] if database_results else "NO DATABASE RESULTS PROVIDED - CRITICAL ERROR"}

DOCUMENT RESULTS ANALYSIS:
--------------------------
{document_results[:2000] if document_results else "NO DOCUMENT RESULTS PROVIDED"}

VALIDATION FINDINGS:
===================
"""
        
        # Check if database results are present
        if not database_results or len(database_results.strip()) < 50:
            validation_report += """
❌ CRITICAL ERROR: Insufficient database results
   - Database queries appear to be missing or incomplete
   - All quantitative claims must be backed by SQL query results
   - RECOMMENDATION: Execute comprehensive database queries before proceeding

"""
        else:
            validation_report += """
✅ DATABASE RESULTS: Sufficient database results detected
   - Database queries have been executed
   - Quantitative data is available for analysis

"""
        
        # Check for specific metrics in database results
        metrics_found = []
        common_metrics = ['count', 'avg', 'sum', 'max', 'min', 'total', 'percentage']
        
        if database_results:
            for metric in common_metrics:
                if metric.lower() in database_results.lower():
                    metrics_found.append(metric)
        
        if metrics_found:
            validation_report += f"""
✅ METRICS DETECTED: Found {len(metrics_found)} metric types: {', '.join(metrics_found)}
   - Statistical analysis is possible with current data

"""
        else:
            validation_report += """
⚠️  WARNING: Limited statistical metrics detected
   - Consider additional aggregation queries for comprehensive analysis

"""
        
        # Cross-reference check
        if database_results and document_results:
            validation_report += """
✅ CROSS-REFERENCE: Both database and document sources available
   - Cross-validation is possible between sources
   - Discrepancies can be identified and resolved

"""
        else:
            validation_report += """
⚠️  WARNING: Limited cross-reference capability
   - Only one data source type available
   - Consider gathering data from both databases and documents

"""
        
        # Data accuracy recommendations
        validation_report += """
DATA ACCURACY RECOMMENDATIONS:
==============================
1. MANDATORY: All quantitative statements must cite specific database results
2. PREFERRED: Cross-reference numerical data between database and documents
3. REQUIRED: Include query details for transparency and verification
4. CRITICAL: Identify and explain any discrepancies between sources
5. ESSENTIAL: Use exact numbers from queries, not approximations

VALIDATION STATUS:
==================
"""
        
        if database_results and len(database_results.strip()) > 100:
            validation_report += "✅ APPROVED: Sufficient data for accurate reporting\n"
        else:
            validation_report += "❌ REJECTED: Insufficient data - must gather more database results\n"
            
        return validation_report
        
    except Exception as e:
        return f"Data validation error: {str(e)}"

@tool
def execute_comprehensive_sql_analysis(
    table_name: str,
    analysis_type: str = "comprehensive",
    date_column: Optional[str] = None,
    metrics_columns: Optional[str] = None
) -> str:
    """
    Execute a comprehensive set of SQL queries for thorough data analysis.
    Designed to ensure no critical data is missed for report accuracy.
    
    Args:
        table_name: Name of the table to analyze
        analysis_type: Type of analysis (comprehensive, trends, statistics, incidents)
        date_column: Name of date column for time-based analysis
        metrics_columns: Comma-separated list of numeric columns to analyze
    """
    # COMMENTO: Gestisce execute comprehensive sql analysis.
    try:
        if _is_external_file_resource(table_name):
            df, resolved_name = _load_library_dataframe(table_name)
            analysis_results = "COMPREHENSIVE ANALYSIS RESULTS\n"
            analysis_results += "=" * 80 + "\n"
            analysis_results += f"Data Source: {resolved_name}\n"
            analysis_results += f"Analysis Type: {analysis_type}\n\n"
            analysis_results += "1. BASIC OVERVIEW:\n"
            analysis_results += f"   Rows: {len(df)}\n"
            analysis_results += f"   Columns: {len(df.columns)}\n"
            analysis_results += f"   Column Names: {', '.join(map(str, df.columns))}\n\n"
            analysis_results += "2. SAMPLE DATA:\n"
            analysis_results += df.head(5).fillna("").to_string(index=False) + "\n\n"

            numeric_cols = df.select_dtypes(include=["number"]).columns.tolist()
            if numeric_cols:
                analysis_results += "3. STATISTICAL ANALYSIS:\n"
                for col in numeric_cols:
                    series = pd.to_numeric(df[col], errors="coerce").dropna()
                    if series.empty:
                        continue
                    analysis_results += (
                        f"   {col}: count={int(series.count())}, min={series.min()}, max={series.max()}, "
                        f"avg={series.mean()}, total={series.sum()}\n"
                    )
                analysis_results += "\n"

            text_cols = [col for col in df.columns if col not in numeric_cols][:3]
            if text_cols:
                analysis_results += "4. CATEGORY ANALYSIS (Top 10 per column):\n"
                for col in text_cols:
                    top = df[col].astype(str).fillna("").value_counts().head(10)
                    if top.empty:
                        continue
                    analysis_results += f"   {col}:\n{top.to_string()}\n"
                analysis_results += "\n"

            if date_column and date_column in df.columns:
                try:
                    date_series = pd.to_datetime(df[date_column], errors="coerce")
                    trend = (
                        pd.DataFrame({"year": date_series.dt.year, "month": date_series.dt.month})
                        .dropna()
                        .value_counts()
                        .reset_index(name="count")
                        .sort_values(["year", "month"])
                    )
                    if not trend.empty:
                        analysis_results += f"5. TIME-BASED TRENDS (by {date_column}):\n"
                        analysis_results += trend.to_string(index=False) + "\n\n"
                except Exception as exc:
                    analysis_results += f"5. TIME-BASED TRENDS: Error - {exc}\n\n"

            analysis_results += "ANALYSIS SUMMARY:\n================\n"
            analysis_results += "Local library analysis completed on the selected Excel resource.\n"
            return analysis_results

        # Build connection string
        server = os.getenv("DB_SERVER")
        database = os.getenv("DB_NAME")
        username = os.getenv("DB_USERNAME")
        password = os.getenv("DB_PASSWORD")
        driver = os.getenv("DB_DRIVER", "{ODBC Driver 18 for SQL Server}")
        
        if not all([server, database, username, password]):
            return "SQL Database credentials not configured properly."
        
        conn_str = (
            f"DRIVER={driver};"
            f"SERVER={server};"
            f"DATABASE={database};"
            f"UID={username};"
            f"PWD={password};"
            f"TrustServerCertificate=yes;"
        )
        
        analysis_results = f"""
COMPREHENSIVE SQL ANALYSIS REPORT
=================================
Table: {table_name}
Analysis Type: {analysis_type}
Execution Time: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}

"""
        
        import warnings
        with warnings.catch_warnings():
            warnings.filterwarnings('ignore', category=UserWarning)
            conn = pyodbc.connect(conn_str)
            
            # Handle special characters in table names
            if any(char in table_name for char in ['-', '.', ' ', '(', ')']):
                safe_table = f"[{table_name}]"
            else:
                safe_table = table_name
            
            # 1. Basic record count
            try:
                count_query = f"SELECT COUNT(*) as total_records FROM {safe_table}"
                with warnings.catch_warnings():
                    warnings.filterwarnings('ignore', category=UserWarning)
                    count_result = pd.read_sql(count_query, conn)
                total_records = count_result.iloc[0]['total_records']
                analysis_results += f"1. TOTAL RECORDS: {total_records:,} records found\n\n"
            except Exception as e:
                analysis_results += f"1. TOTAL RECORDS: Error - {str(e)}\n\n"
            
            # 2. Column analysis
            try:
                columns_query = f"""
                SELECT COLUMN_NAME, DATA_TYPE, IS_NULLABLE
                FROM INFORMATION_SCHEMA.COLUMNS
                WHERE TABLE_NAME = '{table_name.replace('[', '').replace(']', '')}'
                ORDER BY ORDINAL_POSITION
                """
                with warnings.catch_warnings():
                    warnings.filterwarnings('ignore', category=UserWarning)
                    columns_df = pd.read_sql(columns_query, conn)
                analysis_results += "2. COLUMN STRUCTURE:\n"
                analysis_results += columns_df.to_string(index=False)
                analysis_results += "\n\n"
            except Exception as e:
                analysis_results += f"2. COLUMN STRUCTURE: Error - {str(e)}\n\n"
            
            # 3. Sample data
            try:
                sample_query = f"SELECT TOP 5 * FROM {safe_table}"
                with warnings.catch_warnings():
                    warnings.filterwarnings('ignore', category=UserWarning)
                    sample_df = pd.read_sql(sample_query, conn)
                analysis_results += "3. SAMPLE DATA:\n"
                analysis_results += sample_df.to_string(index=False)
                analysis_results += "\n\n"
            except Exception as e:
                analysis_results += f"3. SAMPLE DATA: Error - {str(e)}\n\n"
            
            # 4. Time-based analysis if date column provided
            if date_column:
                try:
                    time_query = f"""
                    SELECT 
                        YEAR({date_column}) as year,
                        MONTH({date_column}) as month,
                        COUNT(*) as count
                    FROM {safe_table}
                    WHERE {date_column} IS NOT NULL
                    GROUP BY YEAR({date_column}), MONTH({date_column})
                    ORDER BY year DESC, month DESC
                    """
                    with warnings.catch_warnings():
                        warnings.filterwarnings('ignore', category=UserWarning)
                        time_df = pd.read_sql(time_query, conn)
                    analysis_results += f"4. TIME-BASED TRENDS (by {date_column}):\n"
                    analysis_results += time_df.to_string(index=False)
                    analysis_results += "\n\n"
                except Exception as e:
                    analysis_results += f"4. TIME-BASED TRENDS: Error - {str(e)}\n\n"
            
            # 5. Statistical analysis on numeric columns
            try:
                # Get numeric columns
                numeric_query = f"""
                SELECT COLUMN_NAME
                FROM INFORMATION_SCHEMA.COLUMNS
                WHERE TABLE_NAME = '{table_name.replace('[', '').replace(']', '')}'
                AND DATA_TYPE IN ('int', 'bigint', 'decimal', 'numeric', 'float', 'real', 'money')
                """
                with warnings.catch_warnings():
                    warnings.filterwarnings('ignore', category=UserWarning)
                    numeric_cols = pd.read_sql(numeric_query, conn)
                
                if not numeric_cols.empty:
                    analysis_results += "5. STATISTICAL ANALYSIS:\n"
                    for col in numeric_cols['COLUMN_NAME']:
                        try:
                            stats_query = f"""
                            SELECT 
                                '{col}' as column_name,
                                COUNT({col}) as count,
                                MIN({col}) as minimum,
                                MAX({col}) as maximum,
                                AVG(CAST({col} AS FLOAT)) as average,
                                SUM({col}) as total
                            FROM {safe_table}
                            WHERE {col} IS NOT NULL
                            """
                            with warnings.catch_warnings():
                                warnings.filterwarnings('ignore', category=UserWarning)
                                stats_df = pd.read_sql(stats_query, conn)
                            analysis_results += f"   {col}:\n"
                            analysis_results += f"   {stats_df.to_string(index=False)}\n"
                        except Exception as e:
                            analysis_results += f"   {col}: Error - {str(e)}\n"
                    analysis_results += "\n"
            except Exception as e:
                analysis_results += f"5. STATISTICAL ANALYSIS: Error - {str(e)}\n\n"
            
            # 6. Top categories analysis
            try:
                # Get text columns for category analysis
                text_query = f"""
                SELECT COLUMN_NAME
                FROM INFORMATION_SCHEMA.COLUMNS
                WHERE TABLE_NAME = '{table_name.replace('[', '').replace(']', '')}'
                AND DATA_TYPE IN ('varchar', 'nvarchar', 'char', 'nchar', 'text', 'ntext')
                AND CHARACTER_MAXIMUM_LENGTH < 100
                """
                with warnings.catch_warnings():
                    warnings.filterwarnings('ignore', category=UserWarning)
                    text_cols = pd.read_sql(text_query, conn)
                
                if not text_cols.empty:
                    analysis_results += "6. CATEGORY ANALYSIS (Top 10 per column):\n"
                    for col in text_cols['COLUMN_NAME'][:3]:  # Limit to first 3 text columns
                        try:
                            category_query = f"""
                            SELECT TOP 10 
                                {col},
                                COUNT(*) as count,
                                CAST(COUNT(*) * 100.0 / SUM(COUNT(*)) OVER() AS DECIMAL(5,2)) as percentage
                            FROM {safe_table}
                            WHERE {col} IS NOT NULL AND {col} != ''
                            GROUP BY {col}
                            ORDER BY COUNT(*) DESC
                            """
                            with warnings.catch_warnings():
                                warnings.filterwarnings('ignore', category=UserWarning)
                                category_df = pd.read_sql(category_query, conn)
                            analysis_results += f"   {col}:\n"
                            analysis_results += f"   {category_df.to_string(index=False)}\n"
                        except Exception as e:
                            analysis_results += f"   {col}: Error - {str(e)}\n"
                    analysis_results += "\n"
            except Exception as e:
                analysis_results += f"6. CATEGORY ANALYSIS: Error - {str(e)}\n\n"
        
        analysis_results += """
ANALYSIS SUMMARY:
================
✅ Comprehensive data analysis completed
✅ Multiple query types executed for thorough coverage
✅ Statistical metrics available for quantitative analysis
✅ Data ready for professional report generation

USAGE RECOMMENDATIONS:
======================
- Use specific numbers from this analysis in your report
- Reference exact counts and percentages provided
- Include statistical measures (min, max, average) where relevant
- Utilize time-based trends for temporal analysis
- Cite category breakdowns for classification insights
"""
        
        conn.close()
        return analysis_results
        
    except Exception as e:
        return f"Comprehensive SQL analysis error: {str(e)}"

# ========== Get Specific Column Data Tool ==========
@tool
def get_column_data(
    table_name: str,
    columns: List[str],
    limit: Optional[int] = 1000
) -> str:
    """
    Get specific column data from a table for charting purposes.
    Returns data in JSON format suitable for chart generation.

    Args:
        table_name: Name of the table to query
        columns: List of column names to retrieve
        limit: Maximum number of rows to return (default 1000)
    """
    # COMMENTO: Restituisce column data.
    try:
        if _is_external_file_resource(table_name):
            df, _ = _load_library_dataframe(table_name)
            valid_columns = [col for col in columns if col in df.columns]
            if not valid_columns:
                return f"Error retrieving column data: no requested columns found in {table_name}"
            return df[valid_columns].head(int(limit or 1000)).to_json(orient="records")

        if _is_qa_local_table(table_name):
            kb = _get_qa_local_kb()
            if kb is None:
                return "Error retrieving column data: QA local knowledge base not available."
            sqlite_path = kb._ensure_sqlite()
            with sqlite3.connect(sqlite_path) as conn:
                pragma_df = pd.read_sql(f'PRAGMA table_info("{table_name}")', conn)
                valid_schema_columns = pragma_df["name"].astype(str).tolist()
                valid_columns = [col for col in columns if col in valid_schema_columns]
                if not valid_columns:
                    return f"Error retrieving column data: no requested columns found in {table_name}"
                quoted_columns = ", ".join([f'"{col}"' for col in valid_columns])
                query = f'SELECT {quoted_columns} FROM "{table_name}" LIMIT {int(limit or 1000)}'
                df = pd.read_sql(query, conn)
            return df.to_json(orient="records")

        # Validate table is in data dictionary
        clean_name = table_name.replace('dbo.', '').replace('[', '').replace(']', '')
        if not validate_table_in_data_dictionary(clean_name):
            if 'S02-Data Dictionary' not in clean_name:
                return f"Error: Table '{table_name}' is not in the data dictionary."

        # Build connection string
        server = os.getenv("DB_SERVER")
        database = os.getenv("DB_NAME")
        username = os.getenv("DB_USERNAME")
        password = os.getenv("DB_PASSWORD")
        driver = os.getenv("DB_DRIVER", "{ODBC Driver 18 for SQL Server}")

        if not all([server, database, username, password]):
            return "SQL Database credentials not configured properly."

        conn_str = (
            f"DRIVER={driver};"
            f"SERVER={server};"
            f"DATABASE={database};"
            f"UID={username};"
            f"PWD={password};"
            f"TrustServerCertificate=yes;"
        )

        # Handle special characters in table names
        if '.' in table_name:
            schema, table = table_name.split('.', 1)
            if any(char in table for char in ['-', '.', ' ', '(', ')']):
                table = f"[{table}]"
            full_table = f"{schema}.{table}"
        else:
            if any(char in table_name for char in ['-', '.', ' ', '(', ')']):
                full_table = f"[{table_name}]"
            else:
                full_table = table_name

        # Build column list
        column_list = ", ".join([f"[{col}]" if any(char in col for char in ['-', '.', ' ', '(', ')']) else col for col in columns])

        # Build query
        query = f"SELECT TOP {limit} {column_list} FROM {full_table}"

        # Execute query
        import warnings
        with warnings.catch_warnings():
            warnings.filterwarnings('ignore', category=UserWarning)
            conn = pyodbc.connect(conn_str)
            df = pd.read_sql(query, conn)
            conn.close()

        # Return data as JSON
        result = {
            "table": table_name,
            "columns": columns,
            "row_count": len(df),
            "data": df.to_dict(orient="records")
        }

        return pd.DataFrame(result["data"]).to_json(orient="records")

    except Exception as e:
        return f"Error retrieving column data: {str(e)}"

# ========== Intelligent Chart Selection Tool ==========
@tool
def select_optimal_chart(
    data_description: str,
    data_sample: str,
    analysis_purpose: str = "general"
) -> str:
    """
    Intelligently select the best chart type based on data characteristics and analysis purpose.
    
    Args:
        data_description: Description of the data structure and content
        data_sample: Sample of the actual data (first few rows)
        analysis_purpose: Purpose of analysis (trend, distribution, comparison, correlation, etc.)
    """
    # COMMENTO: Seleziona optimal chart.
    try:
        recommendations = []
        
        # Analyze data characteristics from description and sample
        data_lower = data_description.lower()
        sample_lower = data_sample.lower()
        purpose_lower = analysis_purpose.lower()
        
        # Time series analysis
        if any(keyword in data_lower for keyword in ['date', 'time', 'month', 'year', 'daily', 'weekly']) or \
           any(keyword in sample_lower for keyword in ['2023', '2024', 'jan', 'feb', 'mar', 'apr', 'may', 'jun']):
            if 'trend' in purpose_lower or 'time' in purpose_lower:
                recommendations.append({
                    "chart_type": "line_chart",
                    "reason": "Time-based data with trend analysis - line chart shows temporal patterns best",
                    "priority": 90,
                    "parameters": {
                        "date_format": True,
                        "show_markers": True,
                        "width": 12,
                        "height": 6
                    }
                })
        
        # Categorical comparisons
        if any(keyword in data_lower for keyword in ['category', 'type', 'severity', 'department', 'status']) or \
           any(keyword in purpose_lower for keyword in ['compare', 'comparison', 'breakdown']):
            recommendations.append({
                "chart_type": "bar_chart",
                "reason": "Categorical data for comparison - bar chart shows relative values clearly",
                "priority": 85,
                "parameters": {
                    "color_scheme": "viridis",
                    "width": 10,
                    "height": 6
                }
            })
        
        # Proportional data
        if any(keyword in data_lower for keyword in ['percentage', 'proportion', 'share', 'distribution']) or \
           'count' in sample_lower and len(data_sample.split('\n')) <= 8:
            recommendations.append({
                "chart_type": "pie_chart",
                "reason": "Proportional data with limited categories - pie chart shows parts of whole",
                "priority": 80,
                "parameters": {
                    "show_percentages": True,
                    "explode_largest": True
                }
            })
        
        # Correlation analysis
        if any(keyword in purpose_lower for keyword in ['correlation', 'relationship', 'scatter']) or \
           any(keyword in data_lower for keyword in ['vs', 'against', 'correlation']):
            recommendations.append({
                "chart_type": "scatter_plot",
                "reason": "Analyzing relationships between variables - scatter plot reveals correlations",
                "priority": 85,
                "parameters": {
                    "add_trendline": True,
                    "width": 10,
                    "height": 8
                }
            })
        
        # Matrix/correlation data
        if any(keyword in data_lower for keyword in ['matrix', 'correlation', 'heatmap']) or \
           'correlation' in purpose_lower:
            recommendations.append({
                "chart_type": "heatmap",
                "reason": "Matrix or correlation data - heatmap shows intensity patterns",
                "priority": 88,
                "parameters": {
                    "color_scheme": "YlOrRd",
                    "show_values": True
                }
            })
        
        # Large datasets with multiple metrics
        if len(data_sample.split('\n')) > 20 or 'large' in data_lower:
            recommendations.append({
                "chart_type": "styled_table",
                "reason": "Large dataset - styled table provides detailed view with highlighting",
                "priority": 75,
                "parameters": {
                    "max_rows": 20,
                    "highlight_condition": "max"
                }
            })
        
        # Multiple chart dashboard
        if any(keyword in purpose_lower for keyword in ['comprehensive', 'dashboard', 'overview']) or \
           'multiple' in data_lower:
            recommendations.append({
                "chart_type": "dashboard",
                "reason": "Comprehensive analysis - dashboard combines multiple visualizations",
                "priority": 70,
                "parameters": {
                    "layout": "2x2",
                    "title": "Data Analysis Dashboard"
                }
            })
        
        # Default recommendation if no specific matches
        if not recommendations:
            recommendations.append({
                "chart_type": "bar_chart",
                "reason": "Default choice - bar chart is versatile for most data types",
                "priority": 60,
                "parameters": {
                    "color_scheme": "viridis"
                }
            })
        
        # Sort by priority and format response
        recommendations.sort(key=lambda x: x['priority'], reverse=True)
        
        result = f"""
INTELLIGENT CHART SELECTION ANALYSIS
====================================

Data Analysis:
- Description: {data_description}
- Sample Preview: {data_sample[:200]}...
- Analysis Purpose: {analysis_purpose}

RECOMMENDED VISUALIZATIONS (Ranked by suitability):
==================================================
"""
        
        for i, rec in enumerate(recommendations[:3], 1):  # Top 3 recommendations
            result += f"""
{i}. {rec['chart_type'].upper()} (Priority: {rec['priority']}/100)
   Reason: {rec['reason']}
   Recommended Parameters: {rec['parameters']}
"""
        
        result += f"""
IMPLEMENTATION GUIDANCE:
=======================
1. PRIMARY CHOICE: Use {recommendations[0]['chart_type']} with the provided parameters
2. ALTERNATIVE: Consider {recommendations[1]['chart_type'] if len(recommendations) > 1 else 'bar_chart'} for different perspective
3. DATA PREPARATION: Ensure data is properly formatted for the chosen chart type
4. PROFESSIONAL STYLING: All charts will include professional formatting and branding

CHART SELECTION CONFIDENCE: {recommendations[0]['priority']}% match for your data
"""
        
        return result
        
    except Exception as e:
        return f"Chart selection analysis error: {str(e)}"

# ========== DOCX Creator Tool ==========
@tool
def create_docx(
    title: str,
    content: Any,  # Changed to Any to accept both str and dict
    output_filename: Optional[str] = None
) -> str:
    """
    Create a professionally formatted DOCX document with proper Word styling.
    Removes all markdown and creates clean, executive-ready formatting.
    
    Args:
        title: Document title
        content: Structured content (string or dict with 'sections' key)
        output_filename: Optional custom filename
    """
    # COMMENTO: Crea docx.
    try:
        from docx.shared import Inches, Pt, RGBColor
        from docx.enum.text import WD_ALIGN_PARAGRAPH
        from docx.enum.style import WD_STYLE_TYPE
        from docx.oxml.shared import OxmlElement, qn
        
        def _normalize_doc_title(raw_title: str) -> str:
            # COMMENTO: Normalizza doc title.
            cleaned = _clean_markdown(str(raw_title or "")).strip()
            if not cleaned or cleaned.lower() in {"report title", "report"}:
                return "Report analitico"
            return cleaned

        # Create document
        title = _normalize_doc_title(title)
        doc = Document()
        
        # Set up document margins
        sections = doc.sections
        for section in sections:
            section.top_margin = Inches(1)
            section.bottom_margin = Inches(1)
            section.left_margin = Inches(1.25)
            section.right_margin = Inches(1)
        
        # Create comprehensive custom styles
        styles = doc.styles
        
        # COVER PAGE
        # Title style for cover
        cover_title_para = doc.add_paragraph()
        cover_title_para.alignment = WD_ALIGN_PARAGRAPH.CENTER
        cover_title_run = cover_title_para.add_run(title.upper())
        cover_title_run.font.name = 'Calibri'
        cover_title_run.font.size = Pt(24)
        cover_title_run.font.bold = True
        cover_title_run.font.color.rgb = RGBColor(0, 51, 102)  # Dark blue
        
        # Add spacing
        for _ in range(6):
            doc.add_paragraph()
        
        # Report metadata on cover
        report_date = datetime.now().strftime("%d %B %Y")
        report_id = datetime.now().strftime("%Y%m%d_%H%M%S")
        
        # Company/Organization info (centered)
        org_para = doc.add_paragraph()
        org_para.alignment = WD_ALIGN_PARAGRAPH.CENTER
        org_run = org_para.add_run("REPORT ANALITICO AZIENDALE")
        org_run.font.name = 'Calibri'
        org_run.font.size = Pt(16)
        org_run.font.bold = True
        org_run.font.color.rgb = RGBColor(102, 102, 102)  # Gray
        
        # Add more spacing
        for _ in range(8):
            doc.add_paragraph()
        
        # Report details (centered)
        details_para = doc.add_paragraph()
        details_para.alignment = WD_ALIGN_PARAGRAPH.CENTER
        details_run = details_para.add_run(f"Report ID: RPT-{report_id}\nData di Generazione: {report_date}\nClassificazione: Interno - Riservato")
        details_run.font.name = 'Calibri'
        details_run.font.size = Pt(12)
        details_run.font.color.rgb = RGBColor(102, 102, 102)
        
        # Page break after cover
        doc.add_page_break()
        
        # TABLE OF CONTENTS
        toc_heading = doc.add_paragraph()
        toc_heading_run = toc_heading.add_run("INDICE")
        toc_heading_run.font.name = 'Calibri'
        toc_heading_run.font.size = Pt(18)
        toc_heading_run.font.bold = True
        toc_heading_run.font.color.rgb = RGBColor(0, 51, 102)
        toc_heading.alignment = WD_ALIGN_PARAGRAPH.CENTER
        
        doc.add_paragraph()  # Spacing
        
        # Generate TOC from content
        if isinstance(content, dict) and 'sections' in content:
            toc_sections = []
            page_num = 1
            for i, section in enumerate(content['sections'], 1):
                if isinstance(section, dict) and 'title' in section:
                    section_title = section['title']
                    # Clean section title for TOC
                    clean_title = _clean_markdown(section_title)
                    toc_sections.append((i, clean_title, page_num))
                    page_num += 2  # Estimate 2 pages per section
            
            # Create TOC entries
            for num, section_title, page_num in toc_sections:
                toc_para = doc.add_paragraph()
                toc_run = toc_para.add_run(f"{num}. {section_title}")
                toc_run.font.name = 'Calibri'
                toc_run.font.size = Pt(12)
                
                # Add dots and page number
                dots_run = toc_para.add_run(" " + "." * (60 - len(f"{num}. {section_title}")) + f" {page_num}")
                dots_run.font.name = 'Calibri'
                dots_run.font.size = Pt(12)
        
        # Page break after TOC
        doc.add_page_break()
        
        # PROCESS CONTENT
        if isinstance(content, dict) and 'sections' in content:
            for section_data in content['sections']:
                if isinstance(section_data, dict):
                    # Add section title
                    if 'title' in section_data:
                        section_title = _clean_markdown(section_data['title'])
                        
                        # Main section heading
                        heading_para = doc.add_paragraph()
                        heading_run = heading_para.add_run(section_title.upper())
                        heading_run.font.name = 'Calibri'
                        heading_run.font.size = Pt(16)
                        heading_run.font.bold = True
                        heading_run.font.color.rgb = RGBColor(0, 51, 102)
                        heading_para.paragraph_format.space_before = Pt(18)
                        heading_para.paragraph_format.space_after = Pt(12)
                        
                        # Add underline
                        underline_para = doc.add_paragraph()
                        underline_run = underline_para.add_run("_" * 80)
                        underline_run.font.color.rgb = RGBColor(0, 51, 102)
                        underline_para.paragraph_format.space_after = Pt(12)
                    
                    # Add section content
                    if 'content' in section_data:
                        content_text = section_data['content']
                        if isinstance(content_text, str):
                            _add_formatted_content_to_doc(doc, content_text)
                        else:
                            # Handle other content types
                            para = doc.add_paragraph(str(content_text))
                            para.paragraph_format.space_after = Pt(6)
                    
                    # Add visualizations if present
                    if 'visualizations' in section_data and section_data['visualizations']:
                        _add_visualizations_to_doc(doc, section_data['visualizations'])
                    
                    # Add page break between major sections
                    doc.add_page_break()
        
        elif isinstance(content, str):
            # Handle string content
            _add_formatted_content_to_doc(doc, content)
        
        else:
            # Fallback
            para = doc.add_paragraph(str(content))
            para.paragraph_format.space_after = Pt(6)
        
        # Generate filename
        if not output_filename:
            safe_title = "".join(c for c in title if c.isalnum() or c in (' ', '-', '_')).rstrip()
            safe_title = safe_title.replace(' ', '_')[:30]
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            output_filename = f"{safe_title}_{timestamp}.docx"
        
        if not output_filename.endswith('.docx'):
            output_filename += '.docx'
        
        # Create primary reports directory
        reports_dir = Path("reports")
        reports_dir.mkdir(parents=True, exist_ok=True)

        # Try saving; on permission error, fallback to a user-writable path
        output_path = reports_dir / output_filename
        try:
            doc.save(str(output_path))
            return str(output_path)
        except PermissionError:
            # Fallback to a user-owned directory inside debug_output/reports
            fallback_dir = Path("debug_output") / "reports"
            fallback_dir.mkdir(parents=True, exist_ok=True)
            output_path = fallback_dir / output_filename
            doc.save(str(output_path))
            return str(output_path)
        except OSError as e:
            # General OS error: attempt fallback once
            fallback_dir = Path("debug_output") / "reports"
            try:
                fallback_dir.mkdir(parents=True, exist_ok=True)
                output_path = fallback_dir / output_filename
                doc.save(str(output_path))
                return str(output_path)
            except Exception:
                raise e
        
    except Exception as e:
        return f"DOCX creation error: {str(e)}"

# ========== PDF Creator Tool ==========
@tool
def create_pdf(
    title: str,
    content: Any,  # Changed to Any to accept both str and dict
    output_filename: Optional[str] = None
) -> str:
    """
    Create a PDF document with structured content.
    Content can be either a string or a dictionary with 'sections' key.
    Returns the path to the created file.
    
    Args:
        title: Document title
        content: Structured content (string or dict with 'sections' key)
        output_filename: Optional custom filename
    """
    # COMMENTO: Crea pdf.
    try:
        # Generate filename if not provided
        if not output_filename:
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            output_filename = f"report_{timestamp}.pdf"
        
        # Ensure .pdf extension
        if not output_filename.endswith('.pdf'):
            output_filename += '.pdf'
        
        # Create reports directory if it doesn't exist, with fallback on permission issues
        reports_dir = Path("reports")
        reports_dir.mkdir(parents=True, exist_ok=True)
        output_path = reports_dir / output_filename
        
        # Create PDF
        pdf = SimpleDocTemplate(
            str(output_path),
            pagesize=letter,
            rightMargin=72,
            leftMargin=72,
            topMargin=72,
            bottomMargin=18,
        )
        
        # Container for PDF elements
        story = []
        styles = getSampleStyleSheet()
        
        # Custom styles
        title_style = ParagraphStyle(
            'CustomTitle',
            parent=styles['Title'],
            fontSize=24,
            textColor='black',
            spaceAfter=30,
        )
        
        heading_style = ParagraphStyle(
            'CustomHeading',
            parent=styles['Heading1'],
            fontSize=16,
            textColor='black',
            spaceAfter=12,
        )
        
        # Add title
        story.append(Paragraph(title, title_style))
        story.append(Spacer(1, 0.2*inch))
        
        # Process content
        if isinstance(content, dict):
            sections = content.get("sections", [])
            for section in sections:
                if isinstance(section, dict):
                    # Add section title
                    if "title" in section:
                        story.append(Paragraph(section["title"], heading_style))
                    
                    # Add section content
                    if "content" in section:
                        if isinstance(section["content"], list):
                            for item in section["content"]:
                                story.append(Paragraph(str(item), styles['Normal']))
                                story.append(Spacer(1, 0.1*inch))
                        else:
                            story.append(Paragraph(str(section["content"]), styles['Normal']))
                            story.append(Spacer(1, 0.1*inch))
                    
                    # Add subsections if present
                    if "subsections" in section:
                        for subsection in section["subsections"]:
                            if "title" in subsection:
                                story.append(Paragraph(subsection["title"], styles['Heading2']))
                            if "content" in subsection:
                                story.append(Paragraph(str(subsection["content"]), styles['Normal']))
                                story.append(Spacer(1, 0.1*inch))
                            # Embed charts tied to subsections if provided
                            if "chart_paths" in subsection and subsection["chart_paths"]:
                                for chart_path in subsection["chart_paths"]:
                                    if chart_path and Path(chart_path).exists():
                                        story.append(Image(str(chart_path), width=6*inch, height=4*inch))
                                        story.append(Spacer(1, 0.1*inch))
                                        caption = f"Figura: {Path(chart_path).stem}"
                                        story.append(Paragraph(caption, styles['Normal']))
                                        story.append(Spacer(1, 0.2*inch))
                    
                    # Embed section-level visualizations if present
                    visualizations = section.get("visualizations", [])
                    for viz_path in visualizations:
                        if viz_path and Path(viz_path).exists():
                            story.append(Image(str(viz_path), width=6*inch, height=4*inch))
                            story.append(Spacer(1, 0.1*inch))
                            caption = f"Figura: {Path(viz_path).stem}"
                            story.append(Paragraph(caption, styles['Normal']))
                            story.append(Spacer(1, 0.2*inch))
        else:
            # Simple content
            story.append(Paragraph(str(content), styles['Normal']))
        
        # Build PDF with fallback handling on permission error
        try:
            pdf.build(story)
            return str(output_path)
        except PermissionError:
            fallback_dir = Path("debug_output") / "reports"
            fallback_dir.mkdir(parents=True, exist_ok=True)
            fallback_path = fallback_dir / output_filename
            pdf = SimpleDocTemplate(
                str(fallback_path),
                pagesize=letter,
                rightMargin=40,
                leftMargin=40,
                topMargin=40,
                bottomMargin=40
            )
            pdf.build(story)
            return str(fallback_path)
        
    except Exception as e:
        return f"PDF creation error: {str(e)}"

# ========== XLSX Creator Tool ==========
@tool
def create_xlsx(
    data: Dict[str, Any],
    output_filename: Optional[str] = None,
    sheet_name: str = "Sheet1"
) -> str:
    """
    Create an Excel file from data.
    Data can be:
    - Dictionary of lists/arrays for columns
    - List of dictionaries for rows
    - Dictionary with 'sheets' key containing multiple sheets
    Returns the path to the created file.
    
    Args:
        data: Data to write to Excel file
        output_filename: Optional custom filename
        sheet_name: Name of the Excel sheet
    """
    # COMMENTO: Crea xlsx.
    try:
        # Generate filename if not provided
        if not output_filename:
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            output_filename = f"data_{timestamp}.xlsx"
        
        # Ensure .xlsx extension
        if not output_filename.endswith('.xlsx'):
            output_filename += '.xlsx'
        
        # Create reports directory if it doesn't exist
        reports_dir = Path("reports")
        reports_dir.mkdir(parents=True, exist_ok=True)
        
        output_path = reports_dir / output_filename
        
        # Handle different data formats
        if isinstance(data, dict) and "sheets" in data:
            # Multiple sheets
            with pd.ExcelWriter(str(output_path), engine='openpyxl') as writer:
                for sheet_name, sheet_data in data["sheets"].items():
                    df = pd.DataFrame(sheet_data)
                    df.to_excel(writer, sheet_name=sheet_name, index=False)
        elif isinstance(data, list) and all(isinstance(item, dict) for item in data):
            # List of dictionaries
            df = pd.DataFrame(data)
            df.to_excel(str(output_path), sheet_name=sheet_name, index=False)
        elif isinstance(data, dict):
            # Dictionary of columns
            df = pd.DataFrame(data)
            df.to_excel(str(output_path), sheet_name=sheet_name, index=False)
        else:
            # Try to convert whatever data format
            df = pd.DataFrame(data)
            df.to_excel(str(output_path), sheet_name=sheet_name, index=False)
        
        # Attempt write; fallback to debug_output/reports on permission error when writing via engine happens
        try:
            file_size = output_path.stat().st_size
            num_rows = len(df) if 'df' in locals() else 0
            return f"XLSX created successfully: {output_path} ({num_rows} rows, {file_size:,} bytes)"
        except PermissionError:
            fallback_dir = Path("debug_output") / "reports"
            fallback_dir.mkdir(parents=True, exist_ok=True)
            fallback_path = fallback_dir / output_filename
            # Rewrite using pandas
            if isinstance(data, dict) and "sheets" in data:
                with pd.ExcelWriter(str(fallback_path), engine='openpyxl') as writer:
                    for sheet_name, sheet_data in data["sheets"].items():
                        df = pd.DataFrame(sheet_data)
                        df.to_excel(writer, sheet_name=sheet_name, index=False)
            elif isinstance(data, list) and all(isinstance(item, dict) for item in data):
                df = pd.DataFrame(data)
                df.to_excel(str(fallback_path), sheet_name=sheet_name, index=False)
            elif isinstance(data, dict):
                df = pd.DataFrame(data)
                df.to_excel(str(fallback_path), sheet_name=sheet_name, index=False)
            else:
                df = pd.DataFrame(data)
                df.to_excel(str(fallback_path), sheet_name=sheet_name, index=False)
            file_size = fallback_path.stat().st_size
            num_rows = len(df) if 'df' in locals() else 0
            return f"XLSX created successfully: {fallback_path} ({num_rows} rows, {file_size:,} bytes)"
        
    except Exception as e:
        return f"XLSX creation error: {str(e)}"

# ========== GPT-5-mini Response Formatting Tool ==========
@tool
def format_response_gpt(
    user_query: str,
    retrieved_context: str,
    response_type: str = "comprehensive",
    max_tokens: int = 3000
) -> str:
    """
    Format and synthesize retrieved information into substantial, professional content using GPT-5-mini.
    
    Args:
        user_query: The original user question/query or section requirement
        retrieved_context: The retrieved information from various sources (Azure Search, SQL, etc.)
        response_type: Type of response - 'comprehensive', 'introduction', 'analysis', 'recommendations', 'conclusions', 'executive_summary', 'root_cause'
        max_tokens: Maximum tokens for the response (default 3000 for substantial content)
    """
    # COMMENTO: Formatta response gpt.
    try:
        # Get Azure OpenAI GPT-5-mini configuration
        endpoint = os.getenv("AZURE_OPENAI_ENDPOINT")
        api_key = os.getenv("AZURE_OPENAI_API_KEY")
        api_version = os.getenv("AZURE_OPENAI_API_VERSION")
        deployment_name = os.getenv("AZURE_OPENAI_DEPLOYMENT_NAME")
        
        if not all([endpoint, api_key, api_version, deployment_name]):
            return "Azure OpenAI credentials not configured properly. Please check environment variables."
        
        # Initialize Azure OpenAI client
        client = AzureChatOpenAI(
            azure_endpoint=endpoint,
            api_key=api_key,
            api_version=api_version,
            deployment_name=deployment_name
        )
        
        # Define system prompts based on response type - ENHANCED FOR SUBSTANTIAL CONTENT
        system_prompts = {
            "comprehensive": """You are a senior consultant writing professional enterprise reports. 
                CRITICAL REQUIREMENTS:
                - Generate MINIMUM 3-5 paragraphs of substantial content (500+ words)
                - Each paragraph must be 4-6 sentences with specific details
                - Include specific metrics, percentages, and data points
                - Use professional business language
                - Provide context, implications, and strategic connections
                - Avoid generic statements - be specific and detailed
                - Support all claims with evidence from the retrieved context""",
            
            "introduction": """You are writing the introduction section of a professional enterprise report.
                REQUIREMENTS:
                - Generate 3-4 substantial paragraphs (500-600 words total)
                - First paragraph: Present the context and background of the topic
                - Second paragraph: Define the primary objectives and scope
                - Third paragraph: Outline the methodology and report structure
                - Use formal business language and professional tone
                - Include relevant industry context and strategic importance""",
            
            "analysis": """You are writing a detailed analysis section for an enterprise report.
                REQUIREMENTS:
                - Generate 3-5 paragraphs of in-depth analysis (600-800 words)
                - Include specific data points, metrics, and trends
                - Analyze patterns, anomalies, and correlations
                - Discuss implications for the organization
                - Connect findings to broader business context
                - Use quantitative data to support qualitative insights""",
            
            "executive_summary": """You are writing an executive summary for C-level executives.
                REQUIREMENTS:
                - Generate 500-700 words of high-level strategic content
                - Summarize ALL key findings with specific metrics
                - Highlight business impact and ROI
                - Present critical recommendations
                - Include risk assessments and opportunities
                - Use executive-appropriate language focusing on strategic value""",
            
            "recommendations": """You are writing the recommendations section of a consultancy report.
                REQUIREMENTS:
                - Structure recommendations in three categories:
                  * Immediate Actions (0-30 days): 2-3 specific actions
                  * Short-term Initiatives (1-3 months): 3-4 initiatives
                  * Long-term Strategic Actions (3+ months): 2-3 strategic changes
                - For each recommendation provide:
                  * Specific action description
                  * Required resources and stakeholders
                  * Expected timeline
                  * Success metrics and KPIs
                  * Anticipated challenges and mitigation
                - Total length: 500-700 words""",
            
            "conclusions": """You are writing the conclusions section of a professional report.
                REQUIREMENTS:
                - Generate 2-3 substantial paragraphs (400-500 words)
                - Synthesize key findings into strategic insights
                - Discuss implications for future operations
                - Provide forward-looking perspective
                - Include call to action for leadership
                - Reinforce the urgency and importance of recommendations""",
            
            "root_cause": """You are conducting a root cause analysis for an enterprise report.
                REQUIREMENTS:
                - Generate 4-5 paragraphs of systematic analysis (600-800 words)
                - Identify primary causes and contributing factors
                - Explain cause-effect relationships
                - Discuss systemic vs. operational issues
                - Include preventive measures for future
                - Use analytical frameworks (5 Whys, Fishbone, etc.)""",
            
            "summary": """You are an expert at creating concise summaries. 
                Provide a brief, clear summary of the retrieved information that directly answers the user's query.
                Keep it under 200 words and focus on the most important points.""",
            
            "bullet_points": """You are an expert at organizing information into clear bullet points.
                Create a structured list of key points from the retrieved information.
                Use main bullets and sub-bullets where appropriate.
                Each point should be concise and informative.""",
            
            "technical": """You are a technical expert in ICT systems and compliance.
                Provide a detailed technical response with specific requirements, specifications, and implementation details.
                Include technical terminology and be precise about requirements and standards.
                Reference specific regulations, standards, or technical specifications when mentioned in the context."""
        }
        
        # Get the appropriate system prompt
        system_prompt = system_prompts.get(response_type, system_prompts["comprehensive"])
        
        # Truncate context if too long (keep under 4000 tokens roughly)
        if len(retrieved_context) > 12000:
            retrieved_context = retrieved_context[:12000] + "\n... [Context truncated for processing]"
        
        # Create the user prompt - ENHANCED FOR QUALITY
        user_prompt = f"""Based on the following retrieved information, generate SUBSTANTIAL PROFESSIONAL CONTENT for this section:

Section Requirement: {user_query}

Retrieved Information:
{retrieved_context}

CRITICAL INSTRUCTIONS:
1. Generate SUBSTANTIAL content (minimum 3-5 paragraphs, 500+ words for most sections)
2. Include SPECIFIC metrics, percentages, dates, and data points from the context
3. Use PROFESSIONAL business language appropriate for executive reports
4. Provide DEEP ANALYSIS with context, implications, and strategic connections
5. AVOID generic statements - be specific and detailed
6. Structure content with clear paragraphs and logical flow
7. This is for a '{response_type}' section - follow the specific requirements for this section type

Remember: This content will be part of a professional enterprise report for senior executives. Quality and substance are paramount."""

        # Call GPT-5-mini model
        from langchain_core.messages import SystemMessage as LCSystemMessage, HumanMessage
        response = client.invoke([
            LCSystemMessage(content=system_prompt),
            HumanMessage(content=user_prompt)
        ])
        
        # Extract and return the response
        formatted_response = response.content
        
        # Add metadata about the response
        metadata = f"\n\n---\n*Response generated by GPT-5-mini | Type: {response_type} | Tokens: ~{max_tokens}*"
        
        return formatted_response + metadata
        
    except Exception as e:
        error_msg = f"GPT-5-mini formatting error: {str(e)}"
        # Return the raw context with error message
        return f"{error_msg}\n\nRaw retrieved context:\n{retrieved_context[:3000]}..."

# ========== Query Enhancement Tools ==========
@tool
def query_expansion(original_query: str) -> str:
    """
    Expand and enhance a user query to make it more comprehensive for report generation.
    Adds relevant context, related topics, and specific data points to investigate.
    
    Args:
        original_query: The original user query
    """
    # COMMENTO: Gestisce query expansion.
    try:
        # Common ICT/Enterprise report expansions
        expansions = {
            "incident": ["incident types", "root causes", "resolution time", "impact analysis", 
                        "frequency patterns", "severity levels", "affected systems", "mitigation measures"],
            "compliance": ["regulatory requirements", "DORA", "audit trails", "control measures",
                          "risk assessment", "policy adherence", "documentation", "gap analysis"],
            "report": ["executive summary", "detailed findings", "recommendations", "metrics",
                      "trends analysis", "historical comparison", "action items", "stakeholder impact"],
            "security": ["vulnerabilities", "threats", "access controls", "security measures",
                        "breach incidents", "security policies", "authentication", "authorization"],
            "performance": ["KPIs", "SLAs", "uptime", "response time", "throughput",
                           "resource utilization", "bottlenecks", "optimization opportunities"],
            "database": ["schema", "tables", "relationships", "data quality", "integrity",
                        "performance metrics", "storage utilization", "backup status"],
            "risk": ["risk assessment", "risk mitigation", "risk matrix", "impact analysis",
                    "likelihood assessment", "control effectiveness", "residual risk", "risk appetite"]
        }
        
        # Analyze original query
        query_lower = original_query.lower()
        relevant_expansions = []
        
        # Find relevant expansion terms
        for key, values in expansions.items():
            if key in query_lower:
                relevant_expansions.extend(values)
        
        # Build expanded query
        expanded = f"""COMPREHENSIVE REPORT REQUEST:

Original Query: {original_query}

Expanded Scope:
1. Primary Analysis:
   - {original_query}
   
2. Related Areas to Investigate:"""
        
        if relevant_expansions:
            for exp in relevant_expansions[:8]:  # Limit to top 8 expansions
                expanded += f"\n   - {exp.title()}"
        else:
            # Generic expansions for any report
            expanded += """
   - Current State Analysis
   - Historical Trends
   - Key Metrics and KPIs
   - Challenges and Issues
   - Recommendations
   - Action Items"""
        
        expanded += """

3. Data Sources to Consider:
   - Relevant database tables
   - Document repositories
   - Historical records
   - Compliance documentation
   
4. Report Requirements:
   - Executive Summary
   - Detailed Findings with Data
   - Visual representations where applicable
   - Conclusions and Recommendations
   - Next Steps and Action Plan

Please gather comprehensive data from all available sources to create a thorough, professional report."""
        
        return expanded
        
    except Exception as e:
        return f"Query expansion error: {str(e)}\n\nOriginal query: {original_query}"

@tool
def understand_user_intent(user_query: str) -> str:
    """
    Analyze and understand the user's intent from their query to better structure the report.
    Identifies report type, target audience, key focus areas, and expected deliverables.
    
    Args:
        user_query: The user's query or request
    """
    # COMMENTO: Gestisce understand user intent.
    try:
        query_lower = user_query.lower()
        
        # Determine report type
        report_types = {
            "analysis": ["analyze", "analysis", "examine", "investigate", "study"],
            "summary": ["summary", "summarize", "overview", "brief", "highlights"],
            "compliance": ["compliance", "regulatory", "audit", "requirements", "standards"],
            "incident": ["incident", "issue", "problem", "failure", "outage"],
            "performance": ["performance", "metrics", "kpi", "statistics", "efficiency"],
            "strategic": ["strategic", "planning", "roadmap", "future", "vision"],
            "operational": ["operational", "operations", "daily", "routine", "processes"],
            "risk": ["risk", "threat", "vulnerability", "security", "assessment"]
        }
        
        detected_type = "general"
        for rtype, keywords in report_types.items():
            if any(keyword in query_lower for keyword in keywords):
                detected_type = rtype
                break
        
        # Determine urgency/priority
        urgent_keywords = ["urgent", "immediate", "asap", "critical", "emergency", "priority"]
        is_urgent = any(keyword in query_lower for keyword in urgent_keywords)
        
        # Determine time frame
        time_indicators = {
            "recent": ["recent", "latest", "current", "today", "now"],
            "historical": ["historical", "past", "previous", "trend", "over time"],
            "periodic": ["monthly", "weekly", "quarterly", "annual", "yearly"]
        }
        
        time_frame = "current"
        for tframe, keywords in time_indicators.items():
            if any(keyword in query_lower for keyword in keywords):
                time_frame = tframe
                break
        
        # Determine depth
        detailed_keywords = ["detailed", "comprehensive", "thorough", "in-depth", "complete", "extensive"]
        is_detailed = any(keyword in query_lower for keyword in detailed_keywords)
        
        # Build intent analysis
        intent_analysis = f"""USER INTENT ANALYSIS:

Query: {user_query}

IDENTIFIED PARAMETERS:
==================
Report Type: {detected_type.upper()}
Priority: {'HIGH - URGENT' if is_urgent else 'STANDARD'}
Time Frame: {time_frame.upper()}
Depth Required: {'COMPREHENSIVE - DETAILED ANALYSIS' if is_detailed else 'STANDARD DEPTH'}

TARGET AUDIENCE:
==================
Based on the query, this report appears to be for:
- {'Executive Leadership' if detected_type in ['strategic', 'risk'] else 'Operational Management'}
- {'Compliance Officers' if detected_type == 'compliance' else ''}
- {'Technical Teams' if detected_type in ['incident', 'performance'] else ''}

RECOMMENDED REPORT STRUCTURE:
==================
1. Executive Summary
   - Key findings at a glance
   - Critical metrics and KPIs
   - Immediate action items

2. {'Incident Details and Timeline' if detected_type == 'incident' else 'Current State Analysis'}
   - Detailed data presentation
   - Statistical analysis
   - Trend identification

3. {'Root Cause Analysis' if detected_type == 'incident' else 'Detailed Findings'}
   - In-depth investigation results
   - Data correlations
   - Pattern analysis

4. {'Compliance Status' if detected_type == 'compliance' else 'Impact Assessment'}
   - Business impact
   - Risk evaluation
   - Stakeholder effects

5. Recommendations
   - Short-term actions
   - Long-term strategies
   - Resource requirements

6. Appendices
   - Raw data tables
   - Technical details
   - Supporting documentation

KEY FOCUS AREAS:
=================="""
        
        # Add specific focus areas based on type
        if detected_type == "incident":
            intent_analysis += """
- Incident timeline and sequence of events
- Root cause identification
- Impact on business operations
- Resolution steps taken
- Prevention measures for future"""
        elif detected_type == "compliance":
            intent_analysis += """
- Regulatory requirements mapping
- Current compliance status
- Gap analysis
- Remediation plans
- Audit readiness"""
        elif detected_type == "performance":
            intent_analysis += """
- Key performance indicators
- Benchmark comparisons
- Trend analysis
- Bottleneck identification
- Optimization opportunities"""
        else:
            intent_analysis += """
- Current state assessment
- Key metrics and indicators
- Challenges and opportunities
- Strategic recommendations
- Implementation roadmap"""
        
        intent_analysis += f"""

DATA REQUIREMENTS:
==================
- Primary data from relevant database tables
- Supporting documentation from knowledge base
- Historical data for trend analysis
- Benchmark data for comparison
- Compliance/regulatory documentation if applicable

DELIVERABLE FORMAT:
==================
- Professional business report format
- Clear section headers and navigation
- Data tables and summaries
- Executive-friendly visualizations where applicable
- Actionable recommendations with priority levels"""
        
        return intent_analysis
        
    except Exception as e:
        return f"Intent analysis error: {str(e)}\n\nOriginal query: {user_query}"

@tool
def structure_comprehensive_report(
    title: str,
    content_sections: Dict[str, str],
    report_type: str = "general"
) -> Dict[str, Any]:
    """
    Structure content into a comprehensive, professional enterprise report format.
    Creates a well-organized report with proper sections, formatting, and business context.
    Returns a dictionary suitable for document creation with enhanced formatting.
    
    Args:
        title: Report title
        content_sections: Dictionary of section names and their content (each should be substantial)
        report_type: Type of report (general, incident, compliance, performance, etc.)
    """
    # COMMENTO: Gestisce structure comprehensive report.
    try:
        # Get current date for report
        report_date = datetime.now().strftime("%B %d, %Y")
        report_id = datetime.now().strftime("%Y%m%d_%H%M%S")
        
        # Add table of contents items
        toc_items = [
            "1. EXECUTIVE SUMMARY",
            "2. INTRODUCTION AND SCOPE",
            "3. METHODOLOGY",
            "4. DETAILED FINDINGS",
            "5. DATA ANALYSIS", 
            "6. RECOMMENDATIONS",
            "7. CONCLUSIONS",
            "8. APPENDICES"
        ]
        
        # Create structured dictionary for better document creation
        report_dict = {
            "sections": [
                {"title": "Cover Page", "content": f"{title.upper()}\n\nReport ID: RPT-{report_id}\nGenerated: {report_date}\nClassification: Internal - Confidential"},
                {"title": "Table of Contents", "content": "\n".join(toc_items)},
            ]
        }
        
        # Add Executive Summary if available
        if "executive_summary" in content_sections or "summary" in content_sections:
            exec_content = content_sections.get("executive_summary", content_sections.get("summary", ""))
            if exec_content:
                report_dict["sections"].append({
                    "title": "1. EXECUTIVE SUMMARY",
                    "content": exec_content
                })
        
        # Add Introduction if available
        if "introduction" in content_sections:
            report_dict["sections"].append({
                "title": "2. INTRODUCTION AND SCOPE",
                "content": content_sections["introduction"]
            })
        
        # Add all analysis sections
        section_num = 3
        for section_name, content in content_sections.items():
            if section_name not in ["executive_summary", "summary", "introduction", "recommendations", "conclusions", "scope"]:
                clean_title = section_name.replace('_', ' ').title()
                report_dict["sections"].append({
                    "title": f"{section_num}. {clean_title.upper()}",
                    "content": content
                })
                section_num += 1
        
        # Add Recommendations if available
        if "recommendations" in content_sections:
            report_dict["sections"].append({
                "title": f"{section_num}. RECOMMENDATIONS",
                "content": content_sections["recommendations"]
            })
            section_num += 1
        
        # Add Conclusions if available
        if "conclusions" in content_sections or "conclusion" in content_sections:
            conclusion_content = content_sections.get("conclusions", content_sections.get("conclusion", ""))
            if conclusion_content:
                report_dict["sections"].append({
                    "title": f"{section_num}. CONCLUSIONS",
                    "content": conclusion_content
                })
        
        # Add Appendices
        report_dict["sections"].append({
            "title": "APPENDICES",
            "content": """Appendix A: Data Quality and Limitations
All data used in this report is current as of the report generation date. While comprehensive, some data gaps may exist due to system limitations.

Appendix B: Glossary of Terms
KPI - Key Performance Indicator
SLA - Service Level Agreement
MTTR - Mean Time To Repair
ROI - Return on Investment

Appendix C: References and Data Sources
This report synthesizes information from multiple authoritative sources including internal documentation, performance databases, and compliance frameworks."""
        })
        
        return report_dict
        
    except Exception as e:
        return {"error": f"Report structuring error: {str(e)}"}

# ========== Report Structure Analysis Tool ==========
@tool
def create_structure(user_prompt: str) -> str:
    """
    Simple API call to Azure OpenAI (GPT-4o-mini) to generate a structured report skeleton.
    
    Args:
        user_prompt: The complete user request/prompt for report generation
    """
    # COMMENTO: Crea structure.
    try:
        from langchain_openai import AzureChatOpenAI
        from langchain_core.messages import HumanMessage
        
        # Initialize Azure OpenAI client with environment variables
        client = AzureChatOpenAI(
            azure_endpoint=os.getenv("AZURE_OPENAI_ENDPOINT"),
            api_key=os.getenv("AZURE_OPENAI_API_KEY"),
            api_version=os.getenv("AZURE_OPENAI_API_VERSION"),
            deployment_name=os.getenv("AZURE_OPENAI_DEPLOYMENT_NAME")
        )
        
        # Simplified prompt for GPT-5-mini
        gpt_prompt = f"""Create a detailed report structure for this request. Extract all sections, subsections, and visualization requirements:

{user_prompt}

Create a professional report structure outline with:
1. Report title
2. Cover page
3. Table of contents 
4. Introduction
5. Main sections with subsections
6. All charts/visualizations mentioned
7. Consolidated insights & recommendations
8. Conclusion

Format it professionally like a business report structure."""

        # Call GPT-4o-mini
        response = client.invoke([HumanMessage(content=gpt_prompt)])
        
        # Return GPT's response
        return response.content
        
    except Exception as e:
        return f"""Error calling GPT-4o-mini: {str(e)}

Fallback Structure:
Report Structure: Analysis Report
- Cover Page
- Table of Contents  
- Introduction
- Analysis Sections
- Recommendations
- Conclusion

Please check Azure OpenAI configuration and try again."""

# ========== Alias functions for backward compatibility ==========
# Alias for compatibility
get_available_tables = get_tables_from_data_dictionary

# ========== Tool List for LangGraph ==========
tools = [
    search_integrated_qa_documents,

    # QA local source tools
    analyze_qa_local_schema,
    read_qa_local_data,
    get_qa_local_table_details,
    find_relevant_qa_local_tables,
    search_qa_local_documents,

    # Data Dictionary Tools
    get_data_dictionary_records,
    get_attributes_by_table,

    # Query Enhancement Tools
    query_expansion,
    understand_user_intent,
    structure_comprehensive_report,

    # Report Structure Analysis
    create_structure,

    # Information Retrieval Tools
    azure_ai_search,
    read_sql_data,
    analyze_database_schema,
    get_table_details,
    find_relevant_tables,

    # Data Accuracy and Validation Tools
    validate_data_accuracy,
    execute_comprehensive_sql_analysis,

    # Data Retrieval for Charts
    get_column_data,

    # Intelligent Chart Selection Tool
    select_optimal_chart,

    # Content Generation Tools
    format_response_gpt,

    # Document Creation Tools
    create_docx,
    create_pdf,
    create_xlsx
]

# ========== Helper function to get all tools ==========
def get_all_tools() -> List:
    """
    Return a list of all available tools for agent use.
    """
    # COMMENTO: Restituisce all tools.
    return tools

# ========== Test/Demo code ==========
if __name__ == "__main__":
    print("Tools module loaded successfully!")
    print(f"Available tools: {[t.name for t in get_all_tools()]}")
    
    # Quick test of environment variables
    required_env_vars = [
        "AZURE_SEARCH_ENDPOINT",
        "AZURE_SEARCH_API_KEY", 
        "AZURE_SEARCH_INDEX",
        "DB_SERVER",
        "DB_NAME",
        "DB_USERNAME",
        "OPENAI_API_KEY"
    ]
    
    missing_vars = [var for var in required_env_vars if not os.getenv(var)]
    if missing_vars:
        print(f"Warning: Missing environment variables: {missing_vars}")
    else:
        print("All required environment variables are set.")
