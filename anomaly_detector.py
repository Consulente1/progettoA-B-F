from __future__ import annotations

from typing import Any

import pandas as pd

from analytics_utils import coerce_numeric_series, normalize_value


def detect_anomalies(
    frame: pd.DataFrame,
    role_detection: dict[str, Any],
    entity_labels: pd.Series | None = None,
) -> dict[str, Any]:
    """Detect simple anomalies using z-score and IQR rules."""
    numeric_columns = role_detection.get("numeric_columns") or []
    if not numeric_columns or frame.empty:
        return {
            "summary": {"flagged_record_count": 0, "flagged_column_count": 0, "total_flags": 0},
            "columns": [],
            "records": [],
        }

    labels = entity_labels if entity_labels is not None else pd.Series(frame.index.astype(str), index=frame.index)
    column_results: list[dict[str, Any]] = []
    record_flags: dict[Any, dict[str, Any]] = {}

    for column in numeric_columns[:8]:
        series = coerce_numeric_series(frame[column])
        clean = series.dropna()
        if clean.shape[0] < 4:
            continue

        mean = clean.mean()
        std = clean.std()
        q1 = clean.quantile(0.25)
        q3 = clean.quantile(0.75)
        iqr = q3 - q1
        lower = q1 - 1.5 * iqr
        upper = q3 + 1.5 * iqr

        z_mask = pd.Series(False, index=frame.index)
        z_scores = pd.Series(index=frame.index, dtype="float64")
        if std and pd.notna(std) and float(std) > 0:
            z_scores = ((series - mean) / std).abs()
            z_mask = z_scores > 3

        iqr_mask = pd.Series(False, index=frame.index)
        if pd.notna(iqr) and float(iqr) > 0:
            iqr_mask = (series < lower) | (series > upper)

        combined = (z_mask | iqr_mask).fillna(False)
        flagged_index = list(frame.index[combined])
        if not flagged_index:
            continue

        samples: list[dict[str, Any]] = []
        for idx in flagged_index[:8]:
            methods: list[str] = []
            if bool(z_mask.get(idx, False)):
                methods.append("z-score")
            if bool(iqr_mask.get(idx, False)):
                methods.append("IQR")
            value = normalize_value(series.loc[idx])
            severity = _severity_label(float(z_scores.loc[idx]) if pd.notna(z_scores.loc[idx]) else None, bool(iqr_mask.get(idx, False)))
            samples.append(
                {
                    "row_id": str(idx),
                    "entity_label": str(labels.loc[idx]),
                    "value": value,
                    "expected_range": f"{normalize_value(lower)} - {normalize_value(upper)}",
                    "methods": methods,
                    "severity": severity,
                }
            )
            bucket = record_flags.setdefault(
                idx,
                {"row_id": str(idx), "entity_label": str(labels.loc[idx]), "columns": [], "anomaly_count": 0},
            )
            bucket["columns"].append(
                {
                    "column": column,
                    "value": value,
                    "expected_value": normalize_value(mean),
                    "expected_range": f"{normalize_value(lower)} - {normalize_value(upper)}",
                    "methods": methods,
                    "severity": severity,
                    "z_score": round(float(z_scores.loc[idx]), 2) if pd.notna(z_scores.loc[idx]) else None,
                }
            )
            bucket["anomaly_count"] += 1

        column_results.append(
            {
                "column": column,
                "flagged_count": len(flagged_index),
                "flagged_share_pct": round((len(flagged_index) / max(len(frame.index), 1)) * 100, 2),
                "zscore_count": int(z_mask.fillna(False).sum()),
                "iqr_count": int(iqr_mask.fillna(False).sum()),
                "mean": normalize_value(mean),
                "std": normalize_value(std),
                "q1": normalize_value(q1),
                "q3": normalize_value(q3),
                "lower_bound": normalize_value(lower),
                "upper_bound": normalize_value(upper),
                "sample_records": samples,
                "explanation": {
                    "title": f"Anomalie su {column}",
                    "summary": f"{len(flagged_index)} record mostrano scostamenti anomali su {column}.",
                    "technical": "Un'anomalia è segnalata quando il valore supera la soglia z-score > 3 oppure esce dall'intervallo IQR esteso.",
                    "variables": [column],
                    "thresholds": {"zscore_limit": 3, "q1": normalize_value(q1), "q3": normalize_value(q3), "lower_bound": normalize_value(lower), "upper_bound": normalize_value(upper)},
                    "observations": [
                        f"Media osservata: {normalize_value(mean)}",
                        f"Deviazione standard: {normalize_value(std)}",
                        f"Range atteso: {normalize_value(lower)} - {normalize_value(upper)}",
                    ],
                    "metric_guides": [
                        {
                            "name": "z-score",
                            "meaning": "Indica di quante deviazioni standard un valore si discosta dalla media.",
                            "why_used": "Valori molto alti suggeriscono outlier rispetto al comportamento tipico.",
                        },
                        {
                            "name": "IQR",
                            "meaning": "Descrive il cuore della distribuzione tra primo e terzo quartile.",
                            "why_used": "Permette di isolare valori sospetti anche su distribuzioni non normali.",
                        },
                    ],
                },
            }
        )

    record_results = sorted(record_flags.values(), key=lambda item: int(item.get("anomaly_count") or 0), reverse=True)[:20]
    for item in record_results:
        item["explanation"] = {
            "title": f"Record anomalo {item['entity_label']}",
            "summary": f"Il record presenta {item['anomaly_count']} segnali anomali su colonne numeriche.",
            "technical": "Il record viene marcato anomalo quando almeno una colonna supera le regole z-score o IQR.",
            "variables": [entry["column"] for entry in item["columns"]],
            "thresholds": {},
            "observations": [
                f"{entry['column']} = {entry['value']} | atteso {entry['expected_range']} | gravità {entry['severity']} | metodo {', '.join(entry['methods'])}"
                for entry in item["columns"][:5]
            ],
        }

    return {
        "summary": {
            "flagged_record_count": len(record_results),
            "flagged_column_count": len(column_results),
            "total_flags": int(sum(item.get("flagged_count") or 0 for item in column_results)),
        },
        "columns": column_results,
        "records": record_results,
    }


def _severity_label(z_score: float | None, iqr_flag: bool) -> str:
    if z_score is not None and z_score >= 4:
        return "alta"
    if z_score is not None and z_score >= 3:
        return "media"
    if iqr_flag:
        return "attenzione"
    return "bassa"
