from __future__ import annotations

import os
import re
import sqlite3
from pathlib import Path
from typing import Optional

PROJECT_ROOT = Path(__file__).resolve().parent
MPL_CACHE_DIR = PROJECT_ROOT / ".cache" / "matplotlib"
MPL_CACHE_DIR.mkdir(parents=True, exist_ok=True)
os.environ.setdefault("MPLCONFIGDIR", str(MPL_CACHE_DIR))

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd

from config import LOCAL_CACHE_DIR, LOCAL_DOCS_DIR, LOCAL_EXCEL_PATH
from local_knowledge import get_local_knowledge_base
from user_library import UserLibraryStore


def _find_column(columns: list[str], keywords: list[str]) -> Optional[str]:
    """Handle the find column logic for this module."""
    # COMMENTO: Gestisce find column.
    normalized = [(col, str(col).strip().lower()) for col in columns]
    for keyword in keywords:
        key = keyword.lower()
        for col, low in normalized:
            if key in low:
                return col
    return None


def _extract_year(prompt: str) -> Optional[int]:
    """Handle the extract year logic for this module."""
    # COMMENTO: Estrae year.
    match = re.search(r"\b(20\d{2})\b", prompt or "")
    return int(match.group(1)) if match else None


def _extract_library_rel(resource_name: str) -> str:
    """Handle the extract library rel logic for this module."""
    # COMMENTO: Estrae library rel.
    return str(resource_name or "").split("library::", 1)[1].strip().replace("\\", "/")


def _normalize_text(value: object) -> str:
    """Handle the normalize text logic for this module."""
    # COMMENTO: Normalizza text.
    return str(value or "").strip().lower()


def _prompt_mentions_any(prompt: str, keywords: list[str]) -> bool:
    """Handle the prompt mentions any logic for this module."""
    # COMMENTO: Gestisce prompt mentions any.
    prompt_low = _normalize_text(prompt)
    return any(keyword in prompt_low for keyword in keywords)


def _extract_limit(prompt: str, default: int = 12) -> int:
    """Handle the extract limit logic for this module."""
    # COMMENTO: Estrae limit.
    match = re.search(r"\btop\s+(\d{1,2})\b", prompt or "", flags=re.IGNORECASE)
    if match:
        return max(3, min(20, int(match.group(1))))
    return default


def _get_local_sqlite_path() -> Path:
    """Return the local sqlite path."""
    # COMMENTO: Restituisce local sqlite path.
    kb = get_local_knowledge_base(LOCAL_DOCS_DIR, LOCAL_EXCEL_PATH, LOCAL_CACHE_DIR)
    return kb._ensure_sqlite()


def _pick_qa_local_chart_spec(prompt: str) -> dict:
    """Handle the pick qa local chart spec logic for this module."""
    # COMMENTO: Gestisce pick qa local chart spec.
    prompt_low = _normalize_text(prompt)

    if "cluster" in prompt_low:
        return {
            "table": "cluster_landscape",
            "category_column": "cluster_label",
            "measure_expression": "subject_count",
            "measure_label": "Numero soggetti",
            "aggregation_label": "soggetti per cluster",
            "title_label": "Numero soggetti per cluster",
        }

    if _prompt_mentions_any(prompt, ["risposte", "risposta", "feedback"]):
        if _prompt_mentions_any(prompt, ["utente", "utenti", "email", "rispondenti"]):
            return {
                "table": "raw_questionnaire_responses",
                "category_column": "tecnologia",
                "measure_expression": "COUNT(DISTINCT email)",
                "measure_label": "Utenti rispondenti",
                "aggregation_label": "utenti rispondenti per tecnologia",
                "title_label": "Utenti rispondenti per tecnologia",
                "where": "email IS NOT NULL AND TRIM(email) <> ''",
            }
        return {
            "table": "raw_questionnaire_responses",
            "category_column": "tecnologia",
            "measure_expression": "COUNT(*)",
            "measure_label": "Numero risposte",
            "aggregation_label": "risposte per tecnologia",
            "title_label": "Numero risposte per tecnologia",
        }

    if _prompt_mentions_any(prompt, ["soggetti", "soggetto", "enti", "ente", "organizzazioni", "aziende"]):
        return {
            "table": "questionnaire_profiles",
            "category_column": "tecnologia",
            "measure_expression": "COUNT(DISTINCT ente)",
            "measure_label": "Numero soggetti",
            "aggregation_label": "soggetti per tecnologia",
            "title_label": "Numero soggetti per tecnologia",
            "where": "ente IS NOT NULL AND TRIM(ente) <> ''",
        }

    if _prompt_mentions_any(prompt, ["utenti", "utente", "contributori", "contributor"]):
        return {
            "table": "technology_landscape",
            "category_column": "tecnologia",
            "measure_expression": "contributor_count",
            "measure_label": "Numero contributori",
            "aggregation_label": "contributori per tecnologia",
            "title_label": "Numero contributori per tecnologia",
        }

    return {
        "table": "technology_landscape",
        "category_column": "tecnologia",
        "measure_expression": "entity_count",
        "measure_label": "Numero soggetti",
        "aggregation_label": "soggetti per tecnologia",
        "title_label": "Numero soggetti per tecnologia",
    }


def generate_quick_library_chart(resource_name: str, prompt: str) -> dict:
    """Generate the quick library chart."""
    # COMMENTO: Genera quick library chart.
    if not str(resource_name).lower().startswith("library::"):
        return {"status": "skipped", "reason": "selected resource is not a library file"}

    store = UserLibraryStore()
    rel = _extract_library_rel(resource_name)
    file_path = store.root_dir / rel
    if not file_path.exists():
        return {"status": "error", "error": f"Library file not found: {rel}"}
    if file_path.suffix.lower() != ".xlsx":
        return {"status": "skipped", "reason": "selected library resource is not an Excel file"}

    workbook = pd.ExcelFile(file_path)
    if not workbook.sheet_names:
        return {"status": "error", "error": "No sheets found in workbook"}

    sheet_name = workbook.sheet_names[0]
    df = workbook.parse(sheet_name)
    if df.empty:
        return {"status": "error", "error": "Workbook is empty"}

    columns = [str(col) for col in df.columns]
    date_col = _find_column(columns, ["data pagamento", "date", "data"])
    category_col = _find_column(columns, ["tipologia spesa", "tipologia", "categoria", "voce spesa", "descrizione voce"])
    measure_col = _find_column(columns, ["importo totale del pagamento", "importo", "spesa", "pagamento"])

    if not category_col or not measure_col:
        return {
            "status": "error",
            "error": f"Could not identify category/measure columns. category={category_col}, measure={measure_col}",
        }

    filtered = df.copy()
    year = _extract_year(prompt)
    if year and date_col and date_col in filtered.columns:
        dates = pd.to_datetime(filtered[date_col], errors="coerce", dayfirst=True)
        filtered = filtered.loc[dates.dt.year == year].copy()

    values = pd.to_numeric(filtered[measure_col], errors="coerce")
    filtered = filtered.assign(_measure=values)
    filtered = filtered.dropna(subset=["_measure"])

    if filtered.empty:
        return {
            "status": "error",
            "error": f"No numeric rows available after filtering for year {year}" if year else "No numeric rows available",
        }

    grouped = (
        filtered.groupby(category_col, dropna=False)["_measure"]
        .sum()
        .sort_values(ascending=False)
        .head(20)
        .reset_index()
    )
    grouped[category_col] = grouped[category_col].fillna("Non valorizzato").astype(str)

    charts_dir = PROJECT_ROOT / "reports" / "quick_charts"
    charts_dir.mkdir(parents=True, exist_ok=True)
    file_name = f"quick_chart_{file_path.stem}_{year or 'all'}.png"
    output_path = charts_dir / file_name

    plt.figure(figsize=(12, 7))
    plt.bar(grouped[category_col], grouped["_measure"])
    plt.xticks(rotation=45, ha="right")
    plt.ylabel(measure_col)
    title_year = f" ({year})" if year else ""
    plt.title(f"{measure_col} per {category_col}{title_year}")
    plt.tight_layout()
    plt.savefig(output_path, dpi=200, bbox_inches="tight")
    plt.close()

    summary = (
        f"Grafico rapido generato da `{resource_name}`"
        f"{f' filtrato su {year}' if year else ''}. "
        f"Asse X: `{category_col}`. Misura: `{measure_col}`. "
        f"Righe usate: {len(filtered)}."
    )

    return {
        "status": "success",
        "path": str(output_path.resolve()),
        "file_name": file_name,
        "summary": summary,
        "category_column": category_col,
        "measure_column": measure_col,
        "date_column": date_col,
        "year": year,
    }


def generate_quick_qa_local_chart(prompt: str) -> dict:
    """Generate the quick qa local chart."""
    # COMMENTO: Genera quick qa local chart.
    spec = _pick_qa_local_chart_spec(prompt)
    top_n = _extract_limit(prompt)

    try:
        sqlite_path = _get_local_sqlite_path()
        where_clause = spec.get("where") or ""
        where_sql = f"WHERE {where_clause}" if where_clause else ""
        query = f"""
            SELECT
                COALESCE(NULLIF(TRIM({spec['category_column']}), ''), 'Non valorizzato') AS category,
                {spec['measure_expression']} AS metric
            FROM {spec['table']}
            {where_sql}
            GROUP BY COALESCE(NULLIF(TRIM({spec['category_column']}), ''), 'Non valorizzato')
            HAVING metric IS NOT NULL
            ORDER BY metric DESC, category ASC
            LIMIT {top_n}
        """
        with sqlite3.connect(sqlite_path) as conn:
            grouped = pd.read_sql_query(query, conn)
    except Exception as exc:
        return {"status": "error", "error": f"Errore lettura QA locale: {exc}"}

    if grouped.empty:
        return {"status": "error", "error": "Nessun dato disponibile per il grafico richiesto nel DB locale QA-FRT."}

    grouped["metric"] = pd.to_numeric(grouped["metric"], errors="coerce")
    grouped = grouped.dropna(subset=["metric"])
    if grouped.empty:
        return {"status": "error", "error": "I dati estratti dal DB locale non contengono una misura numerica valida."}

    charts_dir = PROJECT_ROOT / "reports" / "quick_charts"
    charts_dir.mkdir(parents=True, exist_ok=True)
    slug = re.sub(r"[^a-z0-9]+", "_", _normalize_text(spec["title_label"]))[:60].strip("_") or "qa_local_chart"
    file_name = f"quick_chart_{slug}.png"
    output_path = charts_dir / file_name

    plt.figure(figsize=(12, 7))
    plt.bar(grouped["category"], grouped["metric"])
    plt.xticks(rotation=45, ha="right")
    plt.ylabel(spec["measure_label"])
    plt.title(spec["title_label"])
    plt.tight_layout()
    plt.savefig(output_path, dpi=200, bbox_inches="tight")
    plt.close()

    summary = (
        f"Grafico rapido generato dal DB locale QA-FRT. "
        f"Vista: `{spec['aggregation_label']}`. "
        f"Tabella base: `{spec['table']}`. "
        f"Top elementi mostrati: {len(grouped)}."
    )

    return {
        "status": "success",
        "path": str(output_path.resolve()),
        "file_name": file_name,
        "summary": summary,
        "table": spec["table"],
        "category_column": spec["category_column"],
        "measure_expression": spec["measure_expression"],
        "rows": len(grouped),
        "data_preview": grouped.to_dict(orient="records"),
    }
