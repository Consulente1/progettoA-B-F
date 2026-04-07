from __future__ import annotations

from typing import Any

import pandas as pd

from analytics_utils import coerce_numeric_series, coerce_temporal_series


def apply_dataset_filters(frame: pd.DataFrame, filters: list[dict[str, Any]] | None = None) -> tuple[pd.DataFrame, list[dict[str, Any]]]:
    """Apply reusable filters to one dataset and return active filter summaries."""
    # COMMENTO: Applica i filtri richiesti al dataset e restituisce i filtri attivi in forma leggibile.
    filtered = frame.copy()
    active_filters: list[dict[str, Any]] = []

    for item in filters or []:
        column = str(item.get("column") or "").strip()
        kind = str(item.get("kind") or "").strip()
        if not column or column not in filtered.columns or not kind:
            continue

        if kind == "categorical":
            selected_values = [str(value) for value in item.get("values") or [] if str(value).strip()]
            if not selected_values:
                continue
            filtered = filtered[filtered[column].astype(str).isin(selected_values)]
            active_filters.append({"column": column, "kind": kind, "label": ", ".join(selected_values[:3]), "value_count": len(selected_values)})
            continue

        if kind == "numeric":
            numeric_series = coerce_numeric_series(filtered[column])
            min_value = item.get("min")
            max_value = item.get("max")
            operator = str(item.get("operator") or "").strip()
            operator_value = item.get("value")

            mask = pd.Series(True, index=filtered.index)
            if min_value not in (None, ""):
                mask &= numeric_series >= float(min_value)
            if max_value not in (None, ""):
                mask &= numeric_series <= float(max_value)
            if operator and operator_value not in (None, ""):
                numeric_value = float(operator_value)
                if operator == ">":
                    mask &= numeric_series > numeric_value
                elif operator == ">=":
                    mask &= numeric_series >= numeric_value
                elif operator == "<":
                    mask &= numeric_series < numeric_value
                elif operator == "<=":
                    mask &= numeric_series <= numeric_value
            filtered = filtered[mask.fillna(False)]
            active_filters.append({"column": column, "kind": kind, "label": _build_numeric_filter_label(min_value, max_value, operator, operator_value)})
            continue

        if kind == "temporal":
            temporal_series = coerce_temporal_series(filtered[column])
            start = item.get("start")
            end = item.get("end")
            mask = pd.Series(True, index=filtered.index)
            if start:
                mask &= temporal_series >= pd.to_datetime(start, errors="coerce", dayfirst=True)
            if end:
                mask &= temporal_series <= pd.to_datetime(end, errors="coerce", dayfirst=True)
            filtered = filtered[mask.fillna(False)]
            active_filters.append({"column": column, "kind": kind, "label": _build_temporal_filter_label(start, end)})

    return filtered, active_filters


def _build_numeric_filter_label(min_value: Any, max_value: Any, operator: str, operator_value: Any) -> str:
    """Return one compact label for numeric filters."""
    # COMMENTO: Crea un riepilogo leggibile del filtro numerico attivo.
    pieces: list[str] = []
    if min_value not in (None, ""):
        pieces.append(f"min {min_value}")
    if max_value not in (None, ""):
        pieces.append(f"max {max_value}")
    if operator and operator_value not in (None, ""):
        pieces.append(f"{operator} {operator_value}")
    return " | ".join(pieces) if pieces else "Filtro numerico"


def _build_temporal_filter_label(start: Any, end: Any) -> str:
    """Return one compact label for temporal filters."""
    # COMMENTO: Crea un riepilogo leggibile del filtro temporale attivo.
    if start and end:
        return f"{start} -> {end}"
    if start:
        return f"da {start}"
    if end:
        return f"fino a {end}"
    return "Filtro data"

