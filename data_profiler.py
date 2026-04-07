from __future__ import annotations

from typing import Any

import pandas as pd

from analytics_utils import (
    build_distinct_sample,
    coerce_temporal_series,
    infer_column_kind,
    normalize_value,
)


def build_column_profiles(frame: pd.DataFrame) -> list[dict[str, Any]]:
    """Describe each column with stable metadata for profiling and filtering."""
    # COMMENTO: Costruisce un profilo esteso di ogni colonna, riusabile in filtri, KPI e insight.
    profiles: list[dict[str, Any]] = []
    for column in frame.columns:
        series = frame[column]
        kind = infer_column_kind(series)
        sample = build_distinct_sample(series)
        profile: dict[str, Any] = {
            "name": str(column),
            "dtype": str(series.dtype),
            "kind": kind,
            "null_count": int(series.isna().sum()),
            "non_null_count": int(series.notna().sum()),
            "unique_count": int(series.nunique(dropna=True)),
            "sample_values": sample["values"],
            "sample_strategy": sample["strategy"],
            "sample_description": sample["description"],
        }
        if kind == "temporal":
            temporal_series = coerce_temporal_series(series).dropna()
            if not temporal_series.empty:
                profile["min_value"] = normalize_value(temporal_series.min())
                profile["max_value"] = normalize_value(temporal_series.max())
        profiles.append(profile)
    return profiles


def build_role_detection(profiles: list[dict[str, Any]]) -> dict[str, Any]:
    """Group columns by inferred analytical role."""
    # COMMENTO: Organizza le colonne per ruolo analitico e crea un riepilogo leggibile lato UI.
    numeric_columns = [item["name"] for item in profiles if item.get("kind") == "numeric"]
    categorical_columns = [item["name"] for item in profiles if item.get("kind") == "categorical"]
    temporal_columns = [item["name"] for item in profiles if item.get("kind") == "temporal"]
    return {
        "numeric_columns": numeric_columns,
        "categorical_columns": categorical_columns,
        "temporal_columns": temporal_columns,
        "summary": {
            "numeric_count": len(numeric_columns),
            "categorical_count": len(categorical_columns),
            "temporal_count": len(temporal_columns),
        },
    }


def build_filter_definitions(frame: pd.DataFrame, profiles: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Create one reusable filter catalog for the dataset."""
    # COMMENTO: Costruisce le definizioni filtro a partire dal profilo colonne per guidare la UI.
    definitions: list[dict[str, Any]] = []
    for profile in profiles:
        column = profile["name"]
        kind = profile.get("kind")
        series = frame[column]
        if kind == "categorical":
            counts = series.dropna().astype(str).value_counts().head(200)
            definitions.append(
                {
                    "column": column,
                    "kind": kind,
                    "searchable": bool(len(counts.index) > 10),
                    "options": [
                        {
                            "value": value,
                            "count": int(count),
                        }
                        for value, count in counts.items()
                    ],
                    "option_count": int(series.dropna().astype(str).nunique()),
                }
            )
        elif kind == "numeric":
            numeric_series = pd.to_numeric(series, errors="coerce").dropna()
            definitions.append(
                {
                    "column": column,
                    "kind": kind,
                    "min": normalize_value(numeric_series.min()) if not numeric_series.empty else None,
                    "max": normalize_value(numeric_series.max()) if not numeric_series.empty else None,
                }
            )
        elif kind == "temporal":
            temporal_series = coerce_temporal_series(series).dropna()
            definitions.append(
                {
                    "column": column,
                    "kind": kind,
                    "min": normalize_value(temporal_series.min()) if not temporal_series.empty else None,
                    "max": normalize_value(temporal_series.max()) if not temporal_series.empty else None,
                }
            )
    return definitions

