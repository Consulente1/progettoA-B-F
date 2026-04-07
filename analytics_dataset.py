from __future__ import annotations

import io
import json
from collections import OrderedDict
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

import pandas as pd

from analytics_charts import build_chart_payloads
from analytics_filters import apply_dataset_filters
from analytics_utils import normalize_value
from anomaly_detector import detect_anomalies
from clustering import build_forecast_payload, build_segmentation_payload
from data_profiler import build_column_profiles, build_filter_definitions, build_role_detection
from explainability import attach_insight_explanations, attach_kpi_explanations
from insight_generator import build_insights
from knowledge_linking import build_analysis_reference_map, build_orchestration_suggestions
from narrative_explainability import build_storytelling_payload
from config import LOCAL_CACHE_DIR
from kpi_engine import build_kpi_payload
from scoring_engine import build_scoring_payload


ANALYTICS_DATA_DIR = Path(LOCAL_CACHE_DIR) / "analytics_lab"
ALLOWED_DATASET_SUFFIXES = {".csv", ".tsv", ".xlsx", ".xls"}
MAX_PREVIEW_ROWS = 20
MAX_PREVIEW_COLUMNS = 12
MAX_TABLE_PAGE_SIZE = 250
MAX_FRAME_CACHE_ENTRIES = 4
MAX_DATASET_CACHE_ENTRIES = 12
MAX_ANALYSIS_CACHE_ENTRIES = 24

_FRAME_CACHE: OrderedDict[str, pd.DataFrame] = OrderedDict()
_DATASET_CACHE: OrderedDict[str, dict[str, Any]] = OrderedDict()
_ANALYSIS_CACHE: OrderedDict[str, dict[str, Any]] = OrderedDict()


def _filters_empty(filters: list[dict[str, Any]] | None) -> bool:
    return not [item for item in (filters or []) if isinstance(item, dict) and any(value not in ("", None, [], {}) for value in item.values())]


def _ensure_storage_dir() -> Path:
    """Ensure the analytics storage directory exists."""
    # COMMENTO: Garantisce la presenza della cartella di storage per i dataset analitici.
    ANALYTICS_DATA_DIR.mkdir(parents=True, exist_ok=True)
    return ANALYTICS_DATA_DIR


def _remember_cache_item(cache: OrderedDict[str, Any], key: str, value: Any, max_entries: int) -> None:
    cache[key] = value
    cache.move_to_end(key)
    while len(cache) > max_entries:
        cache.popitem(last=False)


def _json_signature(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=True, default=str)


def _file_signature(path_value: str) -> str:
    target = Path(path_value or "")
    if not target.exists():
        return "missing"
    stat = target.stat()
    return f"{target}:{stat.st_mtime_ns}:{stat.st_size}"


def _analysis_cache_key(
    dataset_id: str,
    stored_path: str,
    filters: list[dict[str, Any]] | None,
    page: int,
    page_size: int,
    include_advanced: bool,
    include_linking: bool,
) -> str:
    return "|".join(
        [
            str(dataset_id),
            _file_signature(stored_path),
            _json_signature(filters or []),
            str(int(page)),
            str(int(page_size)),
            "advanced" if include_advanced else "basic",
            "linked" if include_linking else "plain",
        ]
    )


def _load_frame_from_bytes(file_name: str, body: bytes) -> pd.DataFrame:
    """Load one structured dataset from bytes."""
    # COMMENTO: Carica un dataset strutturato da bytes in DataFrame.
    suffix = Path(file_name or "").suffix.lower()
    if suffix not in ALLOWED_DATASET_SUFFIXES:
        allowed = ", ".join(sorted(ALLOWED_DATASET_SUFFIXES))
        raise ValueError(f"Formato non supportato. Usa uno di questi file: {allowed}.")
    if not body:
        raise ValueError("Il file selezionato e vuoto.")

    if suffix == ".csv":
        frame = pd.read_csv(io.BytesIO(body))
    elif suffix == ".tsv":
        frame = pd.read_csv(io.BytesIO(body), sep="\t")
    else:
        frame = pd.read_excel(io.BytesIO(body))

    if frame is None or frame.empty and len(frame.columns) == 0:
        raise ValueError("Il file non contiene dati tabellari leggibili.")

    normalized_columns = []
    seen: dict[str, int] = {}
    for raw_column in frame.columns:
        column_name = str(raw_column or "").strip() or "colonna"
        count = seen.get(column_name, 0)
        seen[column_name] = count + 1
        normalized_columns.append(column_name if count == 0 else f"{column_name}_{count + 1}")
    frame.columns = normalized_columns
    return frame


def _load_frame_from_stored_file(stored_path: str, file_name: str) -> pd.DataFrame:
    """Load one persisted dataset from storage."""
    # COMMENTO: Ricarica il DataFrame dal file salvato localmente.
    target = Path(stored_path or "")
    if not target.exists() or not target.is_file():
        raise ValueError("Il file sorgente del dataset non e piu disponibile.")
    cache_key = _file_signature(str(target))
    cached = _FRAME_CACHE.get(cache_key)
    if cached is not None:
        _FRAME_CACHE.move_to_end(cache_key)
        return cached.copy(deep=True)
    frame = _load_frame_from_bytes(file_name, target.read_bytes())
    _remember_cache_item(_FRAME_CACHE, cache_key, frame, MAX_FRAME_CACHE_ENTRIES)
    return frame.copy(deep=True)


def _build_preview(frame: pd.DataFrame) -> dict[str, Any]:
    """Build a compact preview payload for the UI."""
    # COMMENTO: Costruisce un'anteprima compatta del dataset per la UI.
    preview_frame = frame.head(MAX_PREVIEW_ROWS).copy()
    preview_columns = [str(column) for column in preview_frame.columns[:MAX_PREVIEW_COLUMNS]]
    preview_frame = preview_frame.loc[:, preview_columns]
    records = []
    for _, row in preview_frame.iterrows():
        record = {column: normalize_value(row[column]) for column in preview_columns}
        records.append(record)
    return {
        "columns": preview_columns,
        "rows": records,
        "truncated_columns": max(len(frame.columns) - len(preview_columns), 0),
        "truncated_rows": max(len(frame.index) - len(records), 0),
    }


def _build_table_page(
    frame: pd.DataFrame,
    page: int = 1,
    page_size: int = 50,
) -> dict[str, Any]:
    """Build one paginated table payload for large datasets."""
    # COMMENTO: Costruisce una pagina tabellare filtrata e paginata per mantenere la UI leggera.
    safe_page_size = max(10, min(int(page_size or 50), MAX_TABLE_PAGE_SIZE))
    safe_page = max(int(page or 1), 1)
    total_rows = int(len(frame.index))
    total_pages = max((total_rows + safe_page_size - 1) // safe_page_size, 1)
    safe_page = min(safe_page, total_pages)
    start = (safe_page - 1) * safe_page_size
    end = start + safe_page_size
    page_frame = frame.iloc[start:end].copy()

    columns = []
    for column in frame.columns:
        max_len = max([len(str(column))] + [len(str(value)) for value in page_frame[column].head(12).tolist()])
        columns.append(
            {
                "name": str(column),
                "width_hint": min(max(max_len * 9, 120), 320),
            }
        )

    rows = []
    for _, row in page_frame.iterrows():
        rows.append({str(column): normalize_value(row[column]) for column in frame.columns})

    return {
        "columns": columns,
        "rows": rows,
        "page": safe_page,
        "page_size": safe_page_size,
        "total_rows": total_rows,
        "total_pages": total_pages,
        "has_previous": safe_page > 1,
        "has_next": safe_page < total_pages,
        "start_row": start + 1 if total_rows else 0,
        "end_row": min(end, total_rows),
    }


def _build_column_profile(frame: pd.DataFrame) -> list[dict[str, Any]]:
    """Describe dataset columns with basic validation metadata."""
    # COMMENTO: Restituisce il profilo minimo di ogni colonna del dataset.
    return build_column_profiles(frame)


def _build_numeric_statistics(frame: pd.DataFrame) -> list[dict[str, Any]]:
    """Build descriptive statistics for numeric columns only."""
    # COMMENTO: Costruisce le statistiche descrittive per le sole colonne numeriche.
    numeric_frame = frame.select_dtypes(include="number")
    if numeric_frame.empty:
        return []

    described = numeric_frame.describe().transpose().reset_index().rename(columns={"index": "column"})
    stats: list[dict[str, Any]] = []
    for _, row in described.iterrows():
        stats.append(
            {
                "column": str(row["column"]),
                "count": float(row.get("count") or 0),
                "mean": normalize_value(row.get("mean")),
                "std": normalize_value(row.get("std")),
                "min": normalize_value(row.get("min")),
                "q1": normalize_value(row.get("25%")),
                "median": normalize_value(row.get("50%")),
                "q3": normalize_value(row.get("75%")),
                "max": normalize_value(row.get("max")),
            }
        )
    return stats


def _build_dataset_payload(dataset_id: str, file_name: str, size_bytes: int, frame: pd.DataFrame) -> dict[str, Any]:
    """Serialize one analyzed dataset into a UI-friendly payload."""
    # COMMENTO: Serializza un dataset analizzato in un payload adatto alla UI.
    uploaded_at = datetime.now().isoformat()
    column_profiles = _build_column_profile(frame)
    role_detection = build_role_detection(column_profiles)
    numeric_stats = _build_numeric_statistics(frame)
    return {
        "dataset_id": dataset_id,
        "file_name": file_name,
        "uploaded_at": uploaded_at,
        "size_bytes": int(size_bytes),
        "row_count": int(len(frame.index)),
        "column_count": int(len(frame.columns)),
        "numeric_column_count": int(len(role_detection["numeric_columns"])),
        "preview": _build_preview(frame),
        "columns": column_profiles,
        "role_detection": role_detection,
        "filter_definitions": build_filter_definitions(frame, column_profiles),
        "numeric_statistics": numeric_stats,
        "validation": {
            "is_valid": True,
            "warnings": [] if len(frame.columns) else ["Il dataset non contiene colonne leggibili."],
        },
    }


def _build_entity_labels(frame: pd.DataFrame, role_detection: dict[str, Any]) -> pd.Series:
    """Choose a readable entity label for row-level outputs."""
    categorical_columns = role_detection.get("categorical_columns") or []
    preferred_columns = categorical_columns[:2] or list(frame.columns[:2])
    fallback_labels = pd.Series(frame.index.astype(str), index=frame.index)
    for column in preferred_columns:
        if column not in frame.columns:
            continue
        label_series = frame[column].astype(str)
        if label_series.nunique(dropna=True) >= max(3, min(len(frame.index), 10) // 4):
            return label_series.fillna("").replace("", pd.NA).fillna(fallback_labels)
    return fallback_labels


def save_uploaded_dataset(file_name: str, body: bytes) -> dict[str, Any]:
    """Persist one uploaded dataset and return its analyzed payload."""
    # COMMENTO: Salva un dataset caricato e restituisce il payload analizzato.
    storage_dir = _ensure_storage_dir()
    frame = _load_frame_from_bytes(file_name, body)
    dataset_id = uuid4().hex
    suffix = Path(file_name or "dataset").suffix.lower() or ".bin"
    stored_file = storage_dir / f"{dataset_id}{suffix}"
    metadata_file = storage_dir / f"{dataset_id}.json"

    stored_file.write_bytes(body)
    payload = _build_dataset_payload(dataset_id, file_name, len(body), frame)
    payload["stored_path"] = str(stored_file)
    payload["metadata_version"] = 2
    metadata_file.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    _remember_cache_item(_FRAME_CACHE, _file_signature(str(stored_file)), frame, MAX_FRAME_CACHE_ENTRIES)
    _remember_cache_item(_DATASET_CACHE, _file_signature(str(metadata_file)), payload, MAX_DATASET_CACHE_ENTRIES)
    return payload


def list_uploaded_datasets() -> list[dict[str, Any]]:
    """List available uploaded datasets with compact metadata."""
    # COMMENTO: Elenca i dataset caricati con metadati compatti.
    storage_dir = _ensure_storage_dir()
    items: list[dict[str, Any]] = []
    for metadata_file in storage_dir.glob("*.json"):
        try:
            payload = json.loads(metadata_file.read_text(encoding="utf-8"))
        except Exception:
            continue
        items.append(
            {
                "dataset_id": payload.get("dataset_id", metadata_file.stem),
                "file_name": payload.get("file_name", metadata_file.stem),
                "uploaded_at": payload.get("uploaded_at", ""),
                "row_count": int(payload.get("row_count") or 0),
                "column_count": int(payload.get("column_count") or 0),
                "numeric_column_count": int(payload.get("numeric_column_count") or 0),
                "validation": payload.get("validation", {"is_valid": True, "warnings": []}),
            }
        )
    return sorted(items, key=lambda item: str(item.get("uploaded_at") or ""), reverse=True)


def get_uploaded_dataset(dataset_id: str) -> dict[str, Any]:
    """Load one uploaded dataset payload by id."""
    # COMMENTO: Carica il payload completo di un dataset già caricato.
    metadata_file = _ensure_storage_dir() / f"{dataset_id}.json"
    if not metadata_file.exists():
        raise ValueError("Dataset non trovato.")
    metadata_signature = _file_signature(str(metadata_file))
    cached = _DATASET_CACHE.get(metadata_signature)
    if cached is not None:
        _DATASET_CACHE.move_to_end(metadata_signature)
        return deepcopy(cached)
    try:
        payload = json.loads(metadata_file.read_text(encoding="utf-8"))
    except Exception as exc:
        raise ValueError("Impossibile leggere i metadati del dataset.") from exc
    if int(payload.get("metadata_version") or 0) < 2 and payload.get("stored_path"):
        frame = _load_frame_from_stored_file(str(payload.get("stored_path") or ""), str(payload.get("file_name") or "dataset"))
        refreshed = _build_dataset_payload(dataset_id, str(payload.get("file_name") or "dataset"), int(payload.get("size_bytes") or 0), frame)
        refreshed["stored_path"] = payload.get("stored_path")
        refreshed["uploaded_at"] = payload.get("uploaded_at") or refreshed["uploaded_at"]
        refreshed["metadata_version"] = 2
        metadata_file.write_text(json.dumps(refreshed, ensure_ascii=False, indent=2), encoding="utf-8")
        _remember_cache_item(_DATASET_CACHE, _file_signature(str(metadata_file)), refreshed, MAX_DATASET_CACHE_ENTRIES)
        return deepcopy(refreshed)
    _remember_cache_item(_DATASET_CACHE, metadata_signature, payload, MAX_DATASET_CACHE_ENTRIES)
    return deepcopy(payload)


def get_dataset_analysis(
    dataset_id: str,
    filters: list[dict[str, Any]] | None = None,
    page: int = 1,
    page_size: int = 50,
    include_advanced: bool = True,
    include_linking: bool = True,
) -> dict[str, Any]:
    """Return filtered KPIs, insights, charts, and paginated rows for one dataset."""
    # COMMENTO: Restituisce analisi filtrata, KPI e tabella paginata per un dataset gia caricato.
    payload = get_uploaded_dataset(dataset_id)
    cache_key = _analysis_cache_key(
        dataset_id,
        str(payload.get("stored_path") or ""),
        filters,
        page,
        page_size,
        include_advanced,
        include_linking,
    )
    cached_analysis = _ANALYSIS_CACHE.get(cache_key)
    if cached_analysis is not None:
        _ANALYSIS_CACHE.move_to_end(cache_key)
        return deepcopy(cached_analysis)
    frame = _load_frame_from_stored_file(str(payload.get("stored_path") or ""), str(payload.get("file_name") or "dataset"))
    unfiltered_request = _filters_empty(filters)
    column_profiles = list(payload.get("columns") or []) if unfiltered_request and payload.get("columns") else build_column_profiles(frame)
    role_detection = dict(payload.get("role_detection") or {}) if unfiltered_request and payload.get("role_detection") else build_role_detection(column_profiles)
    filtered_frame, active_filters = apply_dataset_filters(frame, filters)
    filtered_profiles = column_profiles if unfiltered_request else build_column_profiles(filtered_frame)
    filtered_role_detection = role_detection if unfiltered_request else build_role_detection(filtered_profiles)
    entity_labels = _build_entity_labels(filtered_frame, filtered_role_detection)
    kpis = attach_kpi_explanations(build_kpi_payload(filtered_frame, filtered_role_detection))
    insights = attach_insight_explanations(build_insights(
        filtered_profiles,
        kpis,
        filtered_row_count=int(len(filtered_frame.index)),
        total_row_count=int(len(frame.index)),
    ))
    anomalies = detect_anomalies(filtered_frame, filtered_role_detection, entity_labels=entity_labels) if include_advanced else {
        "summary": {"flagged_record_count": 0, "flagged_column_count": 0, "total_flags": 0},
        "columns": [],
        "records": [],
    }
    scoring = build_scoring_payload(filtered_frame, filtered_role_detection, anomalies=anomalies, entity_labels=entity_labels) if include_advanced else {
        "summary": {"average_score": None, "high_risk_count": 0, "medium_risk_count": 0, "low_risk_count": 0},
        "records": [],
        "entity_rollups": [],
        "rules": [],
    }
    charts = build_chart_payloads(filtered_frame, filtered_role_detection, scoring=scoring, anomalies=anomalies)
    segmentation = build_segmentation_payload(filtered_frame, filtered_role_detection, entity_labels=entity_labels) if include_advanced else {"segments": [], "comparisons": []}
    forecasts = build_forecast_payload(filtered_frame, filtered_role_detection) if include_advanced else {"items": [], "unavailable_reason": "Analisi predittiva non richiesta in questo contesto."}
    base_analysis = {
        "dataset_id": dataset_id,
        "file_name": payload.get("file_name"),
        "row_count": int(len(frame.index)),
        "filtered_row_count": int(len(filtered_frame.index)),
        "role_detection": filtered_role_detection,
        "active_filters": active_filters,
        "insights": insights,
        "advanced": {
            "scoring": scoring,
            "anomalies": anomalies,
        },
    }
    reference_map = build_analysis_reference_map(base_analysis) if include_linking else {
        "dataset": {
            "dataset_id": dataset_id,
            "file_name": payload.get("file_name"),
            "row_count": int(len(filtered_frame.index)),
        },
        "filters": [{"label": item.get("label"), "column": item.get("column")} for item in active_filters],
        "linked_documents": [],
        "linked_entities": [],
        "query_summary": "",
        "source_columns": {
            "numeric": filtered_role_detection.get("numeric_columns") or [],
            "categorical": filtered_role_detection.get("categorical_columns") or [],
            "temporal": filtered_role_detection.get("temporal_columns") or [],
        },
    }
    storytelling = build_storytelling_payload(insights, base_analysis, reference_map=reference_map) if include_linking else []
    orchestration = build_orchestration_suggestions(base_analysis, reference_map=reference_map) if include_linking else []

    result = {
        "dataset_id": dataset_id,
        "file_name": payload.get("file_name"),
        "row_count": int(len(frame.index)),
        "filtered_row_count": int(len(filtered_frame.index)),
        "column_count": int(len(frame.columns)),
        "active_filters": active_filters,
        "filter_definitions": list(payload.get("filter_definitions") or []) if payload.get("filter_definitions") else build_filter_definitions(frame, column_profiles),
        "role_detection": filtered_role_detection,
        "columns": filtered_profiles,
        "numeric_statistics": _build_numeric_statistics(filtered_frame),
        "kpis": kpis,
        "insights": insights,
        "storytelling": storytelling,
        "provenance": reference_map,
        "orchestration": orchestration,
        "charts": charts,
        "advanced": {
            "scoring": scoring,
            "anomalies": anomalies,
            "segmentation": segmentation,
            "forecasts": forecasts,
        },
        "table": _build_table_page(filtered_frame, page=page, page_size=page_size),
        "empty_result": bool(filtered_frame.empty),
    }
    _remember_cache_item(_ANALYSIS_CACHE, cache_key, result, MAX_ANALYSIS_CACHE_ENTRIES)
    return deepcopy(result)
