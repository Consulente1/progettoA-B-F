from __future__ import annotations

import os
import re
import sqlite3
import textwrap
from pathlib import Path
from typing import Any, Optional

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
from portal_store import PortalStore
from user_library import UserLibraryStore


CHART_TYPES = [
    "Bar chart",
    "Horizontal bar chart",
    "Line chart",
    "Pie chart",
    "Scatter plot",
]
PALETTES = {
    "Blu QA": ["#1e3a5f", "#2c5282", "#4c78a8", "#7aa6d1", "#b9d1e8"],
    "Sabbia": ["#8c5a2b", "#b97a3d", "#d4a574", "#e4bf94", "#f1dcc1"],
    "Foresta": ["#1e4d3a", "#2f6b52", "#4f8c71", "#7db19a", "#b8d2c6"],
    "Corallo": ["#8f3b36", "#b84c44", "#d9685c", "#e89288", "#f4c5c0"],
}
SORT_OPTIONS = {
    "Nessuno": None,
    "Crescente": True,
    "Decrescente": False,
}
AGGREGATIONS = {
    "Somma": "sum",
    "Media": "mean",
    "Conteggio": "count",
    "Minimo": "min",
    "Massimo": "max",
}


def _normalize_text(value: object) -> str:
    """Normalize free text for lightweight heuristics and matching."""
    # COMMENTO: Normalizza text.
    return str(value or "").strip().lower()


def _find_column(columns: list[str], keywords: list[str]) -> Optional[str]:
    """Pick the first column whose name loosely matches one of the expected keywords."""
    # COMMENTO: Gestisce find column.
    normalized = [(col, str(col).strip().lower()) for col in columns]
    for keyword in keywords:
        key = keyword.lower()
        for col, low in normalized:
            if key in low:
                return col
    return None


def _extract_year(prompt: str) -> Optional[int]:
    """Extract a four-digit year from a natural-language chart request."""
    # COMMENTO: Estrae year.
    match = re.search(r"\b(20\d{2})\b", prompt or "")
    return int(match.group(1)) if match else None


def _extract_library_rel(resource_name: str) -> str:
    """Strip the synthetic library prefix and normalize the relative path."""
    # COMMENTO: Estrae library rel.
    return str(resource_name or "").split("library::", 1)[1].strip().replace("\\", "/")


def _extract_portal_document_id(resource_name: str) -> int:
    # COMMENTO: Estrae portal document id.
    return int(str(resource_name or "").split("portal::", 1)[1].strip())


def _slugify(value: str) -> str:
    """Convert arbitrary text into a filesystem-safe slug."""
    # COMMENTO: Converte in slug.
    return re.sub(r"[^a-z0-9]+", "_", _normalize_text(value)).strip("_") or "chart"


def _sanitize_frame(df: pd.DataFrame) -> pd.DataFrame:
    """Normalize column names and drop fully empty rows and columns."""
    # COMMENTO: Sanifica frame.
    cleaned = df.copy()
    cleaned = cleaned.dropna(axis=0, how="all").dropna(axis=1, how="all")
    cleaned.columns = [str(column).strip() or f"colonna_{idx + 1}" for idx, column in enumerate(cleaned.columns)]
    return cleaned


def _to_numeric(series: pd.Series) -> pd.Series:
    """Convert a column to numeric values using permissive normalization."""
    # COMMENTO: Gestisce to numeric.
    if pd.api.types.is_numeric_dtype(series):
        return pd.to_numeric(series, errors="coerce")
    normalized = (
        series.astype(str)
        .str.replace(" ", "", regex=False)
        .str.replace(".", "", regex=False)
        .str.replace(",", ".", regex=False)
    )
    return pd.to_numeric(normalized, errors="coerce")


def _get_local_sqlite_path() -> Path:
    """Return the SQLite mirror used by the local QA knowledge base."""
    # COMMENTO: Restituisce local sqlite path.
    kb = get_local_knowledge_base(LOCAL_DOCS_DIR, LOCAL_EXCEL_PATH, LOCAL_CACHE_DIR)
    return kb._ensure_sqlite()


def _list_sqlite_tables() -> list[str]:
    """List chartable tables exposed by the local QA SQLite mirror."""
    # COMMENTO: Elenca sqlite tables.
    sqlite_path = _get_local_sqlite_path()
    with sqlite3.connect(sqlite_path) as connection:
        rows = connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        ).fetchall()
    return [str(name) for (name,) in rows]


def _load_library_sheets(resource_name: str) -> dict[str, pd.DataFrame]:
    """Load all sheets for a library Excel resource into sanitized dataframes."""
    # COMMENTO: Carica library sheets.
    store = UserLibraryStore()
    rel = _extract_library_rel(resource_name)
    file_path = store.root_dir / rel
    if not file_path.exists():
        raise FileNotFoundError(f"Library file not found: {rel}")
    if file_path.suffix.lower() != ".xlsx":
        raise ValueError(f"Resource {rel} is not an Excel file.")
    raw = pd.read_excel(file_path, sheet_name=None)
    return {str(sheet): _sanitize_frame(frame) for sheet, frame in raw.items() if frame is not None}


def _load_portal_sheets(resource_name: str) -> dict[str, pd.DataFrame]:
    """Load all sheets for a portal repository Excel resource."""
    # COMMENTO: Carica portal sheets.
    store = PortalStore()
    document_id = _extract_portal_document_id(resource_name)
    file_path, _ = store.get_document_file(document_id)
    if file_path.suffix.lower() != ".xlsx":
        raise ValueError(f"Resource {resource_name} is not an Excel file.")
    raw = pd.read_excel(file_path, sheet_name=None)
    return {str(sheet): _sanitize_frame(frame) for sheet, frame in raw.items() if frame is not None}


def _load_sqlite_table(table_name: str) -> pd.DataFrame:
    """Load one table from the local QA SQLite mirror."""
    # COMMENTO: Carica sqlite table.
    sqlite_path = _get_local_sqlite_path()
    safe_name = str(table_name).replace('"', '""')
    with sqlite3.connect(sqlite_path) as connection:
        frame = pd.read_sql_query(f'SELECT * FROM "{safe_name}"', connection)
    return _sanitize_frame(frame)


def _infer_column_roles(df: pd.DataFrame) -> dict[str, list[str]]:
    """Infer numeric, date, and categorical roles for a dataframe."""
    # COMMENTO: Determina column roles.
    numeric_columns: list[str] = []
    date_columns: list[str] = []
    categorical_columns: list[str] = []

    for column in df.columns:
        series = df[column]
        numeric = _to_numeric(series)
        numeric_ratio = float(numeric.notna().mean()) if len(numeric) else 0.0
        if numeric_ratio >= 0.6:
            numeric_columns.append(column)
            continue

        parsed_dates = pd.to_datetime(series.astype(str).str.strip(), errors="coerce", dayfirst=True)
        date_ratio = float(parsed_dates.notna().mean()) if len(parsed_dates) else 0.0
        if date_ratio >= 0.6:
            date_columns.append(column)
            continue

        distinct = series.fillna("").astype(str).str.strip()
        distinct_count = distinct[distinct != ""].nunique()
        if 1 < distinct_count <= max(30, int(len(df) * 0.7)):
            categorical_columns.append(column)

    return {
        "numeric": numeric_columns,
        "date": date_columns,
        "categorical": categorical_columns,
        "all": [str(column) for column in df.columns],
    }


def get_chart_builder_metadata(resource_name: str) -> dict[str, Any]:
    """Return datasets, columns, and inferred roles for the chart builder UI."""
    # COMMENTO: Restituisce chart builder metadata.
    if str(resource_name or "").startswith("library::"):
        sheets = _load_library_sheets(resource_name)
        datasets = []
        for sheet_name, frame in sheets.items():
            roles = _infer_column_roles(frame)
            datasets.append(
                {
                    "name": sheet_name,
                    "rows": int(len(frame)),
                    "columns": roles["all"],
                    "numeric_columns": roles["numeric"],
                    "date_columns": roles["date"],
                    "categorical_columns": roles["categorical"],
                    "preview": frame.head(20).fillna("").astype(str).to_dict(orient="records"),
                }
            )
        return {
            "status": "success",
            "source_type": "library",
            "datasets": datasets,
            "default_dataset": datasets[0]["name"] if datasets else "",
            "chart_types": CHART_TYPES,
            "palettes": list(PALETTES.keys()),
        }

    if str(resource_name or "").startswith("portal::"):
        sheets = _load_portal_sheets(resource_name)
        datasets = []
        for sheet_name, frame in sheets.items():
            roles = _infer_column_roles(frame)
            datasets.append(
                {
                    "name": sheet_name,
                    "rows": int(len(frame)),
                    "columns": roles["all"],
                    "numeric_columns": roles["numeric"],
                    "date_columns": roles["date"],
                    "categorical_columns": roles["categorical"],
                    "preview": frame.head(20).fillna("").astype(str).to_dict(orient="records"),
                }
            )
        return {
            "status": "success",
            "source_type": "portal_repository",
            "datasets": datasets,
            "default_dataset": datasets[0]["name"] if datasets else "",
            "chart_types": CHART_TYPES,
            "palettes": list(PALETTES.keys()),
        }

    if str(resource_name or "").strip() == "qa_local_all":
        datasets = []
        for table_name in _list_sqlite_tables():
            frame = _load_sqlite_table(table_name)
            roles = _infer_column_roles(frame)
            datasets.append(
                {
                    "name": table_name,
                    "rows": int(len(frame)),
                    "columns": roles["all"],
                    "numeric_columns": roles["numeric"],
                    "date_columns": roles["date"],
                    "categorical_columns": roles["categorical"],
                    "preview": frame.head(20).fillna("").astype(str).to_dict(orient="records"),
                }
            )
        return {
            "status": "success",
            "source_type": "qa_local",
            "datasets": datasets,
            "default_dataset": datasets[0]["name"] if datasets else "",
            "chart_types": CHART_TYPES,
            "palettes": list(PALETTES.keys()),
        }

    return {"status": "error", "error": f"Unsupported resource for chart builder: {resource_name}"}


def _load_dataset_frame(resource_name: str, dataset_name: str) -> pd.DataFrame:
    """Load the dataframe behind a selected chart-builder dataset."""
    # COMMENTO: Carica dataset frame.
    if str(resource_name or "").startswith("library::"):
        sheets = _load_library_sheets(resource_name)
        if dataset_name not in sheets:
            raise ValueError(f"Foglio non trovato: {dataset_name}")
        return sheets[dataset_name]

    if str(resource_name or "").startswith("portal::"):
        sheets = _load_portal_sheets(resource_name)
        if dataset_name not in sheets:
            raise ValueError(f"Foglio non trovato: {dataset_name}")
        return sheets[dataset_name]

    if str(resource_name or "").strip() == "qa_local_all":
        if dataset_name not in _list_sqlite_tables():
            raise ValueError(f"Tabella QA locale non trovata: {dataset_name}")
        return _load_sqlite_table(dataset_name)

    raise ValueError(f"Unsupported resource for chart builder: {resource_name}")


def _sort_frame(frame: pd.DataFrame, column: str, sort_order: Optional[str]) -> pd.DataFrame:
    """Sort the prepared chart dataframe when the user requests an explicit order."""
    # COMMENTO: Gestisce sort frame.
    order = SORT_OPTIONS.get(sort_order or "Nessuno")
    if order is None:
        return frame
    return frame.sort_values(by=column, ascending=order)


def _palette_color(config: dict[str, Any], index: int = 0) -> str:
    """Resolve a chart color from either a selected palette or a custom override."""
    # COMMENTO: Gestisce palette color.
    custom = str(config.get("custom_color") or "").strip()
    if custom:
        return custom
    palette = PALETTES.get(str(config.get("palette") or "Blu QA"), PALETTES["Blu QA"])
    return palette[index % len(palette)]


def _prepare_chart_frame(df: pd.DataFrame, config: dict[str, Any]) -> tuple[pd.DataFrame, dict[str, str]]:
    """Aggregate and normalize the dataframe according to the chart builder configuration."""
    # COMMENTO: Gestisce prepare chart frame.
    chart_type = str(config.get("chart_type") or "Bar chart")
    x_column = str(config.get("x_column") or "").strip()
    y_column = str(config.get("y_column") or "").strip()
    series_column = str(config.get("series_column") or "").strip()
    aggregation = AGGREGATIONS.get(str(config.get("aggregation") or "Somma"), "sum")
    top_n = int(config.get("top_n") or 12)

    if chart_type == "Scatter plot":
        if not x_column or not y_column:
            raise ValueError("Per uno scatter plot devi selezionare sia X sia Y.")
        prepared = pd.DataFrame(
            {
                "__x__": _to_numeric(df[x_column]),
                "__y__": _to_numeric(df[y_column]),
                "__series__": df[series_column].fillna("").astype(str) if series_column else "",
            }
        ).dropna(subset=["__x__", "__y__"])
        if prepared.empty:
            raise ValueError("I dati selezionati non contengono abbastanza valori numerici per lo scatter plot.")
        return prepared.head(top_n), {"x_label": x_column, "y_label": y_column}

    if chart_type == "Pie chart":
        if not x_column or not y_column:
            raise ValueError("Per un pie chart devi selezionare una colonna etichette e una colonna valori.")
        prepared = pd.DataFrame(
            {
                "__category__": df[x_column].fillna("Non valorizzato").astype(str),
                "__value__": _to_numeric(df[y_column]),
            }
        ).dropna(subset=["__value__"])
        prepared = (
            prepared.groupby("__category__", dropna=False)["__value__"]
            .agg(aggregation)
            .reset_index()
            .rename(columns={"__category__": "category", "__value__": "value"})
        )
        prepared = _sort_frame(prepared, "value", str(config.get("sort_order") or "Decrescente")).head(top_n)
        if prepared.empty:
            raise ValueError("Non ci sono dati aggregabili per il pie chart.")
        return prepared, {"x_label": x_column, "y_label": y_column}

    if not x_column:
        raise ValueError("Seleziona almeno una colonna categoria o temporale per l'asse X.")

    if not y_column:
        prepared = (
            df[x_column].fillna("Non valorizzato").astype(str).value_counts().reset_index()
            .rename(columns={"index": "category", x_column: "value"})
        )
        prepared.columns = ["category", "value"]
        prepared = _sort_frame(prepared, "value", str(config.get("sort_order") or "Decrescente")).head(top_n)
        return prepared, {"x_label": x_column, "y_label": "Conteggio"}

    base = pd.DataFrame(
        {
            "__category__": df[x_column].fillna("Non valorizzato").astype(str),
            "__value__": _to_numeric(df[y_column]),
        }
    )
    if series_column:
        base["__series__"] = df[series_column].fillna("Non valorizzato").astype(str)
    base = base.dropna(subset=["__value__"])
    if base.empty:
        raise ValueError("La misura selezionata non contiene dati numerici sufficienti.")

    group_columns = ["__category__"] + (["__series__"] if series_column else [])
    prepared = (
        base.groupby(group_columns, dropna=False)["__value__"]
        .agg(aggregation)
        .reset_index()
        .rename(columns={"__category__": "category", "__value__": "value", "__series__": "series"})
    )
    prepared = _sort_frame(prepared, "value", str(config.get("sort_order") or "Decrescente")).head(top_n)
    return prepared, {"x_label": x_column, "y_label": y_column}


def _annotate_totals(ax: Any, values: list[float], horizontal: bool = False) -> None:
    """Annotate chart values directly on the plotted marks when requested."""
    # COMMENTO: Annota totals.
    if horizontal:
        for patch, value in zip(ax.patches, values):
            ax.text(
                patch.get_width(),
                patch.get_y() + patch.get_height() / 2,
                f" {value:,.2f}",
                va="center",
                ha="left",
                fontsize=9,
            )
        return
    for patch, value in zip(ax.patches, values):
        ax.text(
            patch.get_x() + patch.get_width() / 2,
            patch.get_height(),
            f"{value:,.2f}",
            va="bottom",
            ha="center",
            fontsize=9,
        )


def _value_label_step(mark_count: int) -> int:
    """Return the spacing step for value labels based on chart density."""
    # COMMENTO: Gestisce value label step.
    if mark_count <= 16:
        return 1
    if mark_count <= 32:
        return 2
    if mark_count <= 60:
        return 4
    return 0


def _format_value_label(value: float) -> str:
    """Format numeric values compactly for chart annotations."""
    # COMMENTO: Formatta value label.
    if abs(value) >= 1000:
        return f"{value:,.0f}"
    return f"{value:,.2f}"


def _wrap_label(value: object, width: int = 18, max_chars: int = 42) -> str:
    """Wrap and shorten long labels so axes and legends remain readable."""
    # COMMENTO: Raggruppa label.
    text = str(value or "").strip()
    if len(text) > max_chars:
        text = textwrap.shorten(text, width=max_chars, placeholder="...")
    return "\n".join(textwrap.wrap(text, width=width)) or text


def _apply_axis_label_formatting(ax: Any, categories: list[str], horizontal: bool = False) -> None:
    """Apply wrapped category labels to the relevant axis."""
    # COMMENTO: Gestisce apply axis label formatting.
    wrapped = [_wrap_label(category, width=16, max_chars=34) for category in categories]
    if horizontal:
        ax.set_yticklabels(wrapped)
        return
    ax.set_xticklabels(wrapped)


def _render_legend(ax: Any, legend_title: str, dense: bool) -> None:
    """Render the legend in a non-overlapping position with wrapped labels."""
    # COMMENTO: Renderizza legend.
    handles, labels = ax.get_legend_handles_labels()
    if not labels:
        return
    wrapped_labels = [_wrap_label(label, width=34, max_chars=72) for label in labels]
    if dense or max(len(label) for label in labels) > 28 or len(labels) > 4:
        ax.legend(
            handles,
            wrapped_labels,
            title=legend_title or None,
            loc="upper left",
            bbox_to_anchor=(1.02, 1.0),
            borderaxespad=0.0,
            frameon=True,
            fontsize=9,
        )
        return
    ax.legend(handles, wrapped_labels, title=legend_title or None, fontsize=9)


def _annotate_bar_containers(ax: Any, horizontal: bool = False) -> None:
    """Annotate every matplotlib bar container, including grouped charts created from pivots."""
    # COMMENTO: Annota bar containers.
    mark_count = sum(len(container) for container in getattr(ax, "containers", []))
    step = _value_label_step(mark_count)
    if step == 0:
        return
    for container in getattr(ax, "containers", []):
        try:
            values = []
            for idx, patch in enumerate(container):
                value = patch.get_width() if horizontal else patch.get_height()
                values.append(_format_value_label(value) if idx % step == 0 else "")
            ax.bar_label(
                container,
                labels=values,
                padding=3,
                fontsize=8 if mark_count > 20 else 9,
                label_type="edge",
            )
        except Exception:
            continue


def generate_configurable_chart(resource_name: str, config: dict[str, Any]) -> dict[str, Any]:
    """Generate a deterministic local chart from the explicit builder configuration."""
    # COMMENTO: Genera configurable chart.
    dataset_name = str(config.get("dataset_name") or "").strip()
    if not dataset_name:
        return {"status": "error", "error": "Seleziona prima un dataset o un foglio da usare per il grafico."}

    try:
        df = _load_dataset_frame(resource_name, dataset_name)
        year_filter = config.get("year_filter")
        date_column = str(config.get("date_column") or "").strip()
        if year_filter and date_column and date_column in df.columns:
            parsed_dates = pd.to_datetime(df[date_column].astype(str).str.strip(), errors="coerce", dayfirst=True)
            df = df.loc[parsed_dates.dt.year == int(year_filter)].copy()
            if df.empty:
                raise ValueError(f"Nessuna riga disponibile dopo il filtro anno {year_filter}.")
        prepared, labels = _prepare_chart_frame(df, config)
    except Exception as exc:
        return {"status": "error", "error": str(exc)}

    chart_type = str(config.get("chart_type") or "Bar chart")
    title = str(config.get("title") or "").strip() or f"{chart_type} - {dataset_name}"
    x_label = str(config.get("x_axis_label") or "").strip() or labels["x_label"]
    y_label = str(config.get("y_axis_label") or "").strip() or labels["y_label"]
    legend_title = str(config.get("legend_title") or "").strip()
    show_totals = bool(config.get("show_totals"))
    show_legend = bool(config.get("show_legend"))
    width = float(config.get("width") or 12)
    height = float(config.get("height") or 7)
    label_font_size = int(config.get("label_font_size") or 10)

    charts_dir = PROJECT_ROOT / "reports" / "quick_charts"
    charts_dir.mkdir(parents=True, exist_ok=True)
    file_name = f"{_slugify(title)}.png"
    output_path = charts_dir / file_name

    figure_width = width
    figure_height = height
    if len(prepared) > 10:
        figure_width = max(figure_width, min(20.0, 8.0 + len(prepared) * 0.45))
    dense_chart = bool(len(prepared) > 8 or ("series" in prepared.columns and prepared["series"].nunique() > 3))
    if dense_chart:
        figure_height = max(figure_height, 8.0)

    fig, ax = plt.subplots(figsize=(figure_width, figure_height), constrained_layout=True)
    colors = PALETTES.get(str(config.get("palette") or "Blu QA"), PALETTES["Blu QA"])

    if chart_type == "Pie chart":
        pie_colors = [colors[idx % len(colors)] for idx in range(len(prepared))]
        if str(config.get("custom_color") or "").strip():
            pie_colors = [_palette_color(config, idx) for idx in range(len(prepared))]
        wedges, texts, autotexts = ax.pie(
            prepared["value"],
            labels=[_wrap_label(category, width=22, max_chars=40) for category in prepared["category"]],
            autopct="%1.1f%%" if show_totals else None,
            startangle=90,
            colors=pie_colors,
            textprops={"fontsize": label_font_size},
        )
        for text in texts + autotexts:
            text.set_fontsize(label_font_size)
        ax.axis("equal")
    elif chart_type == "Scatter plot":
        if "series" in prepared.columns and prepared["series"].astype(str).str.strip().any():
            for idx, (series_name, group) in enumerate(prepared.groupby("__series__")):
                ax.scatter(group["__x__"], group["__y__"], label=series_name, color=colors[idx % len(colors)], s=80)
        else:
            ax.scatter(prepared["__x__"], prepared["__y__"], color=_palette_color(config), s=80)
        if show_totals:
            step = _value_label_step(len(prepared))
            for idx, (_, row) in enumerate(prepared.iterrows()):
                if step == 0 or idx % step != 0:
                    continue
                ax.annotate(
                    _format_value_label(row["__y__"]),
                    (row["__x__"], row["__y__"]),
                    textcoords="offset points",
                    xytext=(0, 6),
                    ha="center",
                    fontsize=8 if dense_chart else 9,
                )
        ax.set_xlabel(x_label, fontsize=label_font_size)
        ax.set_ylabel(y_label, fontsize=label_font_size)
    elif chart_type == "Line chart":
        if "series" in prepared.columns and prepared["series"].astype(str).str.strip().any():
            for idx, (series_name, group) in enumerate(prepared.groupby("series")):
                group = group.sort_values(by="category")
                ax.plot(group["category"], group["value"], marker="o", label=series_name, color=colors[idx % len(colors)])
                if show_totals:
                    step = _value_label_step(len(group))
                    for row_idx, (_, row) in enumerate(group.iterrows()):
                        if step == 0 or row_idx % step != 0:
                            continue
                        ax.annotate(
                            _format_value_label(row["value"]),
                            (row["category"], row["value"]),
                            textcoords="offset points",
                            xytext=(0, 6),
                            ha="center",
                            fontsize=8 if dense_chart else 9,
                        )
        else:
            prepared = prepared.sort_values(by="category")
            ax.plot(prepared["category"], prepared["value"], marker="o", color=_palette_color(config))
            if show_totals:
                step = _value_label_step(len(prepared))
                for idx, (_, row) in enumerate(prepared.iterrows()):
                    if step == 0 or idx % step != 0:
                        continue
                    ax.annotate(
                        _format_value_label(row["value"]),
                        (row["category"], row["value"]),
                        textcoords="offset points",
                        xytext=(0, 6),
                        ha="center",
                        fontsize=8 if dense_chart else 9,
                    )
        ax.set_xlabel(x_label, fontsize=label_font_size)
        ax.set_ylabel(y_label, fontsize=label_font_size)
    elif chart_type == "Horizontal bar chart":
        if "series" in prepared.columns and prepared["series"].astype(str).str.strip().any():
            pivoted = prepared.pivot(index="category", columns="series", values="value").fillna(0.0)
            pivoted.plot(kind="barh", ax=ax, color=colors[: len(pivoted.columns)])
            if show_totals:
                _annotate_bar_containers(ax, horizontal=True)
        else:
            ax.barh(prepared["category"], prepared["value"], color=_palette_color(config))
            if show_totals:
                _annotate_totals(ax, prepared["value"].tolist(), horizontal=True)
        ax.set_xlabel(y_label, fontsize=label_font_size)
        ax.set_ylabel(x_label, fontsize=label_font_size)
    else:
        if "series" in prepared.columns and prepared["series"].astype(str).str.strip().any():
            pivoted = prepared.pivot(index="category", columns="series", values="value").fillna(0.0)
            pivoted.plot(kind="bar", ax=ax, color=colors[: len(pivoted.columns)])
            if show_totals:
                _annotate_bar_containers(ax, horizontal=False)
        else:
            ax.bar(prepared["category"], prepared["value"], color=_palette_color(config))
            if show_totals:
                _annotate_totals(ax, prepared["value"].tolist(), horizontal=False)
        ax.set_xlabel(x_label, fontsize=label_font_size)
        ax.set_ylabel(y_label, fontsize=label_font_size)

    ax.set_title(title, fontsize=label_font_size + 2)
    ax.tick_params(axis="x", labelrotation=35 if dense_chart else 25, labelsize=label_font_size)
    ax.tick_params(axis="y", labelsize=label_font_size)
    if chart_type in {"Bar chart", "Line chart", "Horizontal bar chart"}:
        if chart_type == "Horizontal bar chart":
            _apply_axis_label_formatting(ax, [tick.get_text() for tick in ax.get_yticklabels()], horizontal=True)
        else:
            _apply_axis_label_formatting(ax, [tick.get_text() for tick in ax.get_xticklabels()], horizontal=False)
    if show_legend and ax.get_legend() is not None:
        _render_legend(ax, legend_title, dense_chart)
    elif ax.get_legend() is not None:
        ax.get_legend().remove()
    fig.savefig(output_path, dpi=200, bbox_inches="tight")
    plt.close(fig)

    return {
        "status": "success",
        "path": str(output_path.resolve()),
        "file_name": file_name,
        "summary": f"Grafico locale generato da `{dataset_name}` come `{chart_type}`.",
        "dataset_name": dataset_name,
        "chart_type": chart_type,
        "config": config,
        "preview_rows": prepared.head(20).to_dict(orient="records"),
    }


def _build_library_contract(resource_name: str, prompt: str) -> dict[str, Any]:
    """Infer a default chart contract for a library Excel source from the prompt."""
    # COMMENTO: Costruisce library contract.
    if str(resource_name or "").startswith("portal::"):
        sheets = _load_portal_sheets(resource_name)
    else:
        sheets = _load_library_sheets(resource_name)
    if not sheets:
        raise ValueError(f"No sheets found in workbook: {resource_name}")
    dataset_name, df = next(iter(sheets.items()))
    columns = [str(col) for col in df.columns]
    date_col = _find_column(columns, ["data pagamento", "date", "data", "anno", "mese"])
    category_col = _find_column(columns, ["tipologia spesa", "tipologia", "categoria", "voce spesa", "descrizione voce"])
    measure_col = _find_column(columns, ["importo totale del pagamento", "importo", "spesa", "pagamento"])
    if not category_col or not measure_col:
        raise ValueError(
            f"Could not identify chart columns in {resource_name}. category={category_col}, measure={measure_col}"
        )
    year = _extract_year(prompt)
    return {
        "dataset_name": dataset_name,
        "x_column": category_col,
        "y_column": measure_col,
        "series_column": "",
        "date_column": date_col or "",
        "chart_type": "Line chart" if date_col and any(token in _normalize_text(prompt) for token in ["linea", "trend", "andamento"]) else "Bar chart",
        "aggregation": "Somma",
        "sort_order": "Decrescente",
        "show_totals": True,
        "show_legend": False,
        "palette": "Blu QA",
        "custom_color": "",
        "top_n": 12,
        "width": 12,
        "height": 7,
        "label_font_size": 10,
        "title": f"{measure_col} per {category_col}" + (f" ({year})" if year else ""),
        "x_axis_label": category_col,
        "y_axis_label": measure_col,
        "legend_title": "",
        "year_filter": year,
        "contract": {
            "table_info": resource_name,
            "columns_info": {
                "time": [date_col] if date_col else [],
                "categories": [category_col],
                "measures": [measure_col],
            },
            "chart_type": "Line chart" if date_col else "Bar chart",
            "additional_context": f"Mostra {measure_col} per {category_col}" + (f". Filter to {year}" if year else ""),
        },
    }


def _build_qa_local_contract(prompt: str) -> dict[str, Any]:
    """Infer a default chart contract for the local QA SQLite source from the prompt."""
    # COMMENTO: Costruisce qa local contract.
    prompt_low = _normalize_text(prompt)
    if "cluster" in prompt_low:
        dataset_name, x_column, y_column, title = "cluster_landscape", "cluster_label", "subject_count", "Numero soggetti per cluster"
    elif any(token in prompt_low for token in ["risposte", "risposta", "utenti", "utente", "rispondenti", "contributori"]):
        dataset_name, x_column, y_column, title = "technology_landscape", "tecnologia", "contributor_count", "Contributori per tecnologia"
    else:
        dataset_name, x_column, y_column, title = "technology_landscape", "tecnologia", "entity_count", "Numero soggetti per tecnologia"
    return {
        "dataset_name": dataset_name,
        "x_column": x_column,
        "y_column": y_column,
        "series_column": "",
        "chart_type": "Bar chart",
        "aggregation": "Somma",
        "sort_order": "Decrescente",
        "show_totals": True,
        "show_legend": False,
        "palette": "Blu QA",
        "custom_color": "",
        "top_n": 12,
        "width": 12,
        "height": 7,
        "label_font_size": 10,
        "title": title,
        "x_axis_label": x_column,
        "y_axis_label": y_column,
        "legend_title": "",
        "contract": {
            "table_info": dataset_name,
            "columns_info": {"time": [], "categories": [x_column], "measures": [y_column]},
            "chart_type": "Bar chart",
            "additional_context": title,
        },
    }


def generate_native_report_agent_chart(resource_name: str, prompt: str) -> dict[str, Any]:
    """Generate the quick report chart locally using prompt-based defaults instead of the remote chart agent."""
    # COMMENTO: Genera native report agent chart.
    try:
        if str(resource_name or "").startswith("library::"):
            config = _build_library_contract(resource_name, prompt)
        elif str(resource_name or "").startswith("portal::"):
            config = _build_library_contract(resource_name, prompt)
        elif str(resource_name or "").strip() == "qa_local_all":
            config = _build_qa_local_contract(prompt)
        else:
            return {"status": "error", "error": f"Unsupported resource for charting: {resource_name}"}

        chart = generate_configurable_chart(resource_name, config)
        if chart.get("status") != "success":
            chart["contract"] = config.get("contract")
            return chart
        chart["contract"] = config.get("contract")
        chart["summary"] = (
            "Grafico rapido generato localmente senza passare dal ChartingAgent esterno. "
            f"Dataset: `{config['dataset_name']}`. Tipo: `{config['chart_type']}`."
        )
        return chart
    except Exception as exc:
        return {"status": "error", "error": f"Errore durante la generazione locale del grafico: {exc}"}
