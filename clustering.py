from __future__ import annotations

from typing import Any

import pandas as pd

from analytics_utils import coerce_numeric_series, normalize_value


def build_segmentation_payload(
    frame: pd.DataFrame,
    role_detection: dict[str, Any],
    entity_labels: pd.Series | None = None,
) -> dict[str, Any]:
    """Build a lightweight, explainable segmentation and comparison payload."""
    numeric_columns = role_detection.get("numeric_columns") or []
    categorical_columns = role_detection.get("categorical_columns") or []
    if frame.empty:
        return {"segments": [], "comparisons": [], "method": "rule_based_quantiles"}

    label_series = entity_labels if entity_labels is not None else pd.Series(frame.index.astype(str), index=frame.index)
    segments = _build_rule_based_segments(frame, numeric_columns, label_series)
    comparisons = _build_group_comparisons(frame, numeric_columns, categorical_columns, segments)
    return {
        "method": "rule_based_quantiles",
        "segments": segments,
        "comparisons": comparisons,
    }


def build_forecast_payload(frame: pd.DataFrame, role_detection: dict[str, Any]) -> dict[str, Any]:
    """Build lightweight temporal trend and linear forecast payload."""
    numeric_columns = role_detection.get("numeric_columns") or []
    temporal_columns = role_detection.get("temporal_columns") or []
    if not numeric_columns or not temporal_columns or frame.empty:
        return {"items": [], "unavailable_reason": "Serve almeno una colonna temporale e una metrica numerica per stimare un trend."}

    time_column = temporal_columns[0]
    metric_column = numeric_columns[0]
    temporal = pd.to_datetime(frame[time_column], errors="coerce", dayfirst=True)
    values = coerce_numeric_series(frame[metric_column])
    grouped = (
        pd.DataFrame({"time": temporal, "value": values})
        .dropna()
        .groupby("time", as_index=False)["value"]
        .mean()
        .sort_values("time")
    )
    if grouped.shape[0] < 3:
        return {"items": [], "unavailable_reason": "Lo storico disponibile è troppo corto: servono almeno 3 periodi validi per una stima lineare."}

    x = list(range(grouped.shape[0]))
    observed_values = grouped["value"].tolist()
    slope, intercept = _linear_regression(x, grouped["value"].tolist())
    next_x = grouped.shape[0]
    next_value = intercept + slope * next_x
    direction = "crescita" if slope > 0 else "decrescita" if slope < 0 else "stabilita"
    latest = grouped.iloc[-1]
    volatility = _mean_absolute_change(observed_values)
    last_value = float(latest["value"]) if latest["value"] is not None else 0.0
    reliability = _forecast_reliability(grouped.shape[0], slope, volatility, last_value)
    pct_change = ((next_value - last_value) / abs(last_value) * 100) if last_value else None

    return {
        "items": [
            {
                "time_column": time_column,
                "metric_column": metric_column,
                "direction": direction,
                "slope": round(float(slope), 4),
                "estimated_change_pct": normalize_value(pct_change),
                "reliability": reliability,
                "history_window": {
                    "start": normalize_value(grouped.iloc[0]["time"]),
                    "end": normalize_value(latest["time"]),
                    "period_count": int(grouped.shape[0]),
                },
                "last_observation": {
                    "time": normalize_value(latest["time"]),
                    "value": normalize_value(latest["value"]),
                },
                "next_estimate": {
                    "time": "periodo_successivo",
                    "value": normalize_value(next_value),
                },
                "window_size": int(grouped.shape[0]),
                "explanation": {
                    "title": f"Previsione semplice per {metric_column}",
                    "summary": (
                        f"Trend {direction} nel periodo {normalize_value(grouped.iloc[0]['time'])} - {normalize_value(latest['time'])}. "
                        f"Stima del prossimo periodo: {normalize_value(next_value)} con affidabilità {reliability}."
                    ),
                    "technical": "La stima usa una regressione lineare di primo grado sui valori medi aggregati nel tempo.",
                    "variables": [time_column, metric_column],
                    "thresholds": {"window_size": int(grouped.shape[0])},
                    "observations": [
                        f"Ultimo valore osservato: {normalize_value(latest['value'])}",
                        f"Stima periodo successivo: {normalize_value(next_value)}",
                        f"Direzione stimata: {direction}",
                        f"Variazione percentuale stimata: {normalize_value(pct_change)}",
                    ],
                },
            }
        ]
    }


def _build_rule_based_segments(
    frame: pd.DataFrame,
    numeric_columns: list[str],
    labels: pd.Series,
) -> list[dict[str, Any]]:
    if not numeric_columns:
        return []
    metric_column = numeric_columns[0]
    series = coerce_numeric_series(frame[metric_column])
    clean = series.dropna()
    if clean.shape[0] < 5:
        return []
    q1 = clean.quantile(0.33)
    q2 = clean.quantile(0.66)
    segment_labels = pd.Series("centrale", index=frame.index)
    segment_labels[series <= q1] = "profilo basso"
    segment_labels[series >= q2] = "profilo alto"

    segments: list[dict[str, Any]] = []
    for segment_name in ["profilo alto", "centrale", "profilo basso"]:
        mask = segment_labels == segment_name
        segment_frame = frame.loc[mask]
        if segment_frame.empty:
            continue
        segment_metric = coerce_numeric_series(segment_frame[metric_column]).dropna()
        top_examples = [str(item) for item in labels.loc[mask].head(3).tolist()]
        segments.append(
            {
                "segment": segment_name,
                "driver_column": metric_column,
                "size": int(mask.sum()),
                "share_pct": round((int(mask.sum()) / max(len(frame.index), 1)) * 100, 2),
                "mean_value": normalize_value(segment_metric.mean() if not segment_metric.empty else None),
                "sample_entities": top_examples,
                "description": _segment_description(segment_name, metric_column),
                "explanation": {
                    "title": f"Segmento {segment_name}",
                    "summary": _segment_description(segment_name, metric_column),
                    "technical": "La segmentazione è rule-based e divide il dataset su quantili del principale indicatore numerico.",
                    "variables": [metric_column],
                    "thresholds": {"q33": normalize_value(q1), "q66": normalize_value(q2)},
                    "observations": [f"Esempi: {', '.join(top_examples)}"] if top_examples else [],
                },
            }
        )
    return segments


def _build_group_comparisons(
    frame: pd.DataFrame,
    numeric_columns: list[str],
    categorical_columns: list[str],
    segments: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    comparisons: list[dict[str, Any]] = []
    for column in categorical_columns[:1]:
        grouped = frame[column].dropna().astype(str).value_counts().head(3).index.tolist()
        if len(grouped) >= 2 and numeric_columns:
            metric = numeric_columns[0]
            rows = []
            for value in grouped:
                metric_series = coerce_numeric_series(frame.loc[frame[column].astype(str) == value, metric]).dropna()
                rows.append({"group": value, "metric_column": metric, "mean": normalize_value(metric_series.mean()), "count": int(metric_series.shape[0])})
            comparisons.append(
                {
                    "title": f"Confronto categorie su {metric}",
                    "type": "categorical",
                    "rows": rows,
                }
            )
    if len(segments) >= 2:
        comparisons.append(
            {
                "title": "Confronto segmenti principali",
                "type": "segment",
                "rows": [{"group": item["segment"], "metric_column": item["driver_column"], "mean": item["mean_value"], "count": item["size"]} for item in segments],
            }
        )
    return comparisons


def _linear_regression(x_values: list[float], y_values: list[float]) -> tuple[float, float]:
    count = len(x_values)
    if count <= 1:
        return 0.0, float(y_values[0]) if y_values else 0.0
    x_mean = sum(x_values) / count
    y_mean = sum(y_values) / count
    numerator = sum((x - x_mean) * (y - y_mean) for x, y in zip(x_values, y_values))
    denominator = sum((x - x_mean) ** 2 for x in x_values) or 1.0
    slope = numerator / denominator
    intercept = y_mean - slope * x_mean
    return slope, intercept


def _segment_description(segment_name: str, metric_column: str) -> str:
    if segment_name == "profilo alto":
        return f"Record con valori elevati rispetto al resto del dataset su {metric_column}."
    if segment_name == "profilo basso":
        return f"Record con valori contenuti rispetto al resto del dataset su {metric_column}."
    return f"Record vicini al comportamento centrale della distribuzione di {metric_column}."


def _mean_absolute_change(values: list[float]) -> float:
    if len(values) < 2:
        return 0.0
    deltas = [abs(current - previous) for previous, current in zip(values, values[1:])]
    return sum(deltas) / len(deltas)


def _forecast_reliability(period_count: int, slope: float, volatility: float, last_value: float) -> str:
    if period_count >= 8 and abs(slope) > 0 and (not last_value or volatility <= abs(last_value) * 0.2):
        return "alta"
    if period_count >= 5:
        return "media"
    return "bassa"
