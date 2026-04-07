from __future__ import annotations

from typing import Any

import pandas as pd

from analytics_utils import coerce_numeric_series, coerce_temporal_series, normalize_value


def build_kpi_payload(
    frame: pd.DataFrame,
    role_detection: dict[str, Any],
) -> dict[str, Any]:
    """Compute reusable KPI blocks from one dataset."""
    # COMMENTO: Costruisce KPI generici e KPI interpretativi riusabili per i moduli futuri.
    numeric_columns = role_detection.get("numeric_columns") or []
    categorical_columns = role_detection.get("categorical_columns") or []
    temporal_columns = role_detection.get("temporal_columns") or []

    return {
        "overview": _build_overview_kpis(frame, categorical_columns),
        "numeric": _build_numeric_kpis(frame, numeric_columns),
        "business": _build_business_kpis(frame, numeric_columns, categorical_columns, temporal_columns),
    }


def _build_overview_kpis(frame: pd.DataFrame, categorical_columns: list[str]) -> dict[str, Any]:
    """Compute dataset-level overview indicators."""
    # COMMENTO: Calcola KPI di quadro generale a livello dataset.
    overview: dict[str, Any] = {
        "observation_count": int(len(frame.index)),
        "column_count": int(len(frame.columns)),
        "distribution_notes": [],
        "top_categories": [],
    }

    for column in categorical_columns[:2]:
        counts = frame[column].dropna().astype(str).value_counts().head(5)
        if counts.empty:
            continue
        top_items = []
        total = max(int(counts.sum()), 1)
        for value, count in counts.items():
            top_items.append(
                {
                    "column": column,
                    "value": value,
                    "count": int(count),
                    "share": round((int(count) / max(int(frame[column].dropna().shape[0]), 1)) * 100, 2),
                }
            )
        overview["top_categories"].append({"column": column, "items": top_items})
        top_value, top_count = next(iter(counts.items()))
        overview["distribution_notes"].append(
            {
                "column": column,
                "message": f"{top_value} e il valore piu frequente ({top_count} occorrenze sui primi 5 valori).",
            }
        )
    return overview


def _build_numeric_kpis(frame: pd.DataFrame, numeric_columns: list[str]) -> list[dict[str, Any]]:
    """Compute stable descriptive KPIs for numeric columns."""
    # COMMENTO: Calcola i KPI descrittivi base per le colonne numeriche.
    items: list[dict[str, Any]] = []
    for column in numeric_columns:
        numeric_series = coerce_numeric_series(frame[column]).dropna()
        if numeric_series.empty:
            continue
        items.append(
            {
                "column": column,
                "count": int(numeric_series.count()),
                "mean": normalize_value(numeric_series.mean()),
                "median": normalize_value(numeric_series.median()),
                "min": normalize_value(numeric_series.min()),
                "max": normalize_value(numeric_series.max()),
                "std": normalize_value(numeric_series.std()),
                "p25": normalize_value(numeric_series.quantile(0.25)),
                "p75": normalize_value(numeric_series.quantile(0.75)),
                "sum": normalize_value(numeric_series.sum()),
                "cv": normalize_value((numeric_series.std() / numeric_series.mean()) if numeric_series.mean() not in (0, None) else None),
            }
        )
    return items


def _build_business_kpis(
    frame: pd.DataFrame,
    numeric_columns: list[str],
    categorical_columns: list[str],
    temporal_columns: list[str],
) -> dict[str, Any]:
    """Compute first business-like KPIs using heuristics."""
    # COMMENTO: Genera KPI piu interpretativi con logica euristica e senza hardcode rigido.
    business: dict[str, Any] = {
        "growth": [],
        "ranking": [],
        "concentration": [],
        "variation": [],
    }

    if temporal_columns and numeric_columns:
        time_column = temporal_columns[0]
        temporal_series = coerce_temporal_series(frame[time_column])
        temporal_frame = frame.assign(__time__=temporal_series).dropna(subset=["__time__"]).sort_values("__time__")
        for numeric_column in numeric_columns[:2]:
            numeric_series = coerce_numeric_series(temporal_frame[numeric_column])
            grouped = (
                temporal_frame.assign(__value__=numeric_series)
                .dropna(subset=["__value__"])
                .groupby("__time__", as_index=False)["__value__"]
                .sum()
            )
            if len(grouped.index) < 2:
                continue
            first_value = float(grouped["__value__"].iloc[0])
            last_value = float(grouped["__value__"].iloc[-1])
            growth_pct = None if first_value == 0 else ((last_value - first_value) / abs(first_value)) * 100
            business["growth"].append(
                {
                    "time_column": time_column,
                    "metric_column": numeric_column,
                    "start": normalize_value(grouped["__time__"].iloc[0]),
                    "end": normalize_value(grouped["__time__"].iloc[-1]),
                    "start_value": normalize_value(first_value),
                    "end_value": normalize_value(last_value),
                    "growth_pct": normalize_value(growth_pct),
                    "direction": "up" if growth_pct and growth_pct > 0 else "down" if growth_pct and growth_pct < 0 else "flat",
                }
            )
            business["variation"].append(
                {
                    "metric_column": numeric_column,
                    "time_column": time_column,
                    "period_count": int(len(grouped.index)),
                    "average_period_change": normalize_value(grouped["__value__"].pct_change().dropna().mean() * 100 if len(grouped.index) > 2 else growth_pct),
                }
            )

    if categorical_columns:
        category_column = categorical_columns[0]
        value_source = numeric_columns[0] if numeric_columns else None
        if value_source:
            grouped = (
                frame.assign(__value__=coerce_numeric_series(frame[value_source]))
                .dropna(subset=["__value__"])
                .groupby(category_column, as_index=False)["__value__"]
                .sum()
                .sort_values("__value__", ascending=False)
            )
        else:
            grouped = (
                frame[category_column]
                .dropna()
                .astype(str)
                .value_counts()
                .rename_axis(category_column)
                .reset_index(name="__value__")
            )
        if not grouped.empty:
            total = float(grouped["__value__"].sum()) or 1.0
            ranked_rows = grouped.head(5)
            business["ranking"] = [
                {
                    "category_column": category_column,
                    "value_column": value_source or "count",
                    "rank": index + 1,
                    "category": str(row[category_column]),
                    "value": normalize_value(row["__value__"]),
                    "share_pct": round((float(row["__value__"]) / total) * 100, 2),
                }
                for index, (_, row) in enumerate(ranked_rows.iterrows())
            ]
            top_share = round((float(grouped["__value__"].iloc[0]) / total) * 100, 2)
            top3_share = round((float(grouped["__value__"].head(3).sum()) / total) * 100, 2)
            business["concentration"].append(
                {
                    "category_column": category_column,
                    "value_column": value_source or "count",
                    "top_1_share_pct": top_share,
                    "top_3_share_pct": top3_share,
                    "leader": str(grouped[category_column].iloc[0]),
                }
            )

    return business

