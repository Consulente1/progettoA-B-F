from __future__ import annotations

from datetime import datetime
from typing import Any

import pandas as pd
from pandas.api.types import (
    is_bool_dtype,
    is_datetime64_any_dtype,
    is_numeric_dtype,
)


def normalize_value(value: Any) -> Any:
    """Convert pandas values into JSON-safe primitives."""
    # COMMENTO: Normalizza i valori Pandas in tipi serializzabili in JSON.
    if pd.isna(value):
        return None
    if isinstance(value, (pd.Timestamp, datetime)):
        return value.isoformat()
    if hasattr(value, "item"):
        try:
            return value.item()
        except Exception:
            return str(value)
    return value


def infer_column_kind(series: pd.Series) -> str:
    """Infer whether a column is numeric, categorical, or temporal."""
    # COMMENTO: Deduce il ruolo analitico della colonna con logica flessibile.
    if is_bool_dtype(series.dtype):
        return "categorical"
    if is_datetime64_any_dtype(series.dtype):
        return "temporal"
    if is_numeric_dtype(series.dtype):
        return "numeric"

    non_null = series.dropna()
    if non_null.empty:
        return "categorical"

    sample = non_null.head(min(len(non_null), 60))
    parsed_dates = pd.to_datetime(sample, errors="coerce", dayfirst=True)
    date_ratio = float(parsed_dates.notna().mean()) if len(sample) else 0.0
    if date_ratio >= 0.7 and parsed_dates.notna().sum() >= min(3, len(sample)):
        return "temporal"

    numeric_sample = pd.to_numeric(sample, errors="coerce")
    numeric_ratio = float(numeric_sample.notna().mean()) if len(sample) else 0.0
    if numeric_ratio >= 0.85 and numeric_sample.notna().sum() >= min(3, len(sample)):
        return "numeric"

    return "categorical"


def coerce_temporal_series(series: pd.Series) -> pd.Series:
    """Return one datetime-like series with tolerant parsing."""
    # COMMENTO: Converte una serie temporale in datetime tollerando formati comuni.
    if is_datetime64_any_dtype(series.dtype):
        return series
    return pd.to_datetime(series, errors="coerce", dayfirst=True)


def coerce_numeric_series(series: pd.Series) -> pd.Series:
    """Return one numeric-like series with tolerant parsing."""
    # COMMENTO: Converte una serie numerica in float tollerando input testuali.
    if is_numeric_dtype(series.dtype):
        return pd.to_numeric(series, errors="coerce")
    return pd.to_numeric(series.astype(str).str.replace(",", ".", regex=False), errors="coerce")


def build_distinct_sample(series: pd.Series, limit: int = 3) -> dict[str, Any]:
    """Return one stable, useful sample made of first distinct non-null values."""
    # COMMENTO: Restituisce un sample coerente basato sui primi valori distinti non nulli in ordine di apparizione.
    samples: list[Any] = []
    seen: set[str] = set()
    for value in series.dropna():
        normalized = normalize_value(value)
        key = str(normalized)
        if key in seen:
            continue
        seen.add(key)
        samples.append(normalized)
        if len(samples) >= limit:
            break
    return {
        "values": samples,
        "strategy": "first_distinct_non_null",
        "description": "Primi valori distinti non nulli nell'ordine in cui compaiono nel dataset.",
    }

