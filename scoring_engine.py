from __future__ import annotations

from typing import Any

import pandas as pd

from analytics_utils import coerce_numeric_series, normalize_value


def build_scoring_payload(
    frame: pd.DataFrame,
    role_detection: dict[str, Any],
    anomalies: dict[str, Any] | None = None,
    entity_labels: pd.Series | None = None,
) -> dict[str, Any]:
    """Build an interpretable rule-based risk/performance scoring payload."""
    numeric_columns = role_detection.get("numeric_columns") or []
    if frame.empty or not numeric_columns:
        return {
            "summary": {"average_score": None, "high_risk_count": 0, "medium_risk_count": 0, "low_risk_count": 0},
            "records": [],
            "entity_rollups": [],
            "rules": [],
        }

    labels = entity_labels if entity_labels is not None else pd.Series(frame.index.astype(str), index=frame.index)
    anomaly_map = _build_anomaly_map(anomalies or {})
    stats = _prepare_numeric_stats(frame, numeric_columns[:6])
    score_rows: list[dict[str, Any]] = []

    for idx in frame.index:
        score = 100
        reasons: list[str] = []
        drivers: list[dict[str, Any]] = []
        steps: list[dict[str, Any]] = [
            {"label": "Base score", "delta": 0, "value": 100, "reason": "Tutti i record partono da 100 prima di applicare eventuali penalità."}
        ]

        for column, meta in stats.items():
            value = meta["series"].loc[idx]
            if pd.isna(value):
                continue

            if meta["std"] and float(meta["std"]) > 0:
                z_value = abs((float(value) - float(meta["mean"])) / float(meta["std"]))
                if z_value >= 3:
                    score -= 30
                    reasons.append(f"{column} molto distante dalla media (z-score {round(z_value, 2)}).")
                    drivers.append(
                        {
                            "column": column,
                            "type": "zscore",
                            "value": normalize_value(value),
                            "score_impact": -30,
                            "z_score": round(z_value, 2),
                            "mean": normalize_value(meta["mean"]),
                            "std": normalize_value(meta["std"]),
                        }
                    )
                    steps.append(
                        {
                            "label": f"Penalità z-score su {column}",
                            "delta": -30,
                            "value": max(score, 0),
                            "reason": f"Valore osservato {normalize_value(value)} rispetto a media {normalize_value(meta['mean'])} e deviazione standard {normalize_value(meta['std'])}; z-score {round(z_value, 2)} oltre la soglia 3.",
                        }
                    )
                elif z_value >= 2:
                    score -= 18
                    reasons.append(f"{column} sopra soglia di attenzione (z-score {round(z_value, 2)}).")
                    drivers.append(
                        {
                            "column": column,
                            "type": "zscore",
                            "value": normalize_value(value),
                            "score_impact": -18,
                            "z_score": round(z_value, 2),
                            "mean": normalize_value(meta["mean"]),
                            "std": normalize_value(meta["std"]),
                        }
                    )
                    steps.append(
                        {
                            "label": f"Penalità moderata su {column}",
                            "delta": -18,
                            "value": max(score, 0),
                            "reason": f"Valore osservato {normalize_value(value)} con z-score {round(z_value, 2)} oltre la soglia di attenzione 2.",
                        }
                    )

            if pd.notna(meta["iqr"]) and float(meta["iqr"]) > 0:
                if float(value) < float(meta["lower"]) or float(value) > float(meta["upper"]):
                    score -= 15
                    reasons.append(f"{column} fuori dall'intervallo interquartile esteso.")
                    drivers.append(
                        {
                            "column": column,
                            "type": "iqr",
                            "value": normalize_value(value),
                            "score_impact": -15,
                            "lower_bound": normalize_value(meta["lower"]),
                            "upper_bound": normalize_value(meta["upper"]),
                            "q1": normalize_value(meta["q1"]),
                            "q3": normalize_value(meta["q3"]),
                        }
                    )
                    steps.append(
                        {
                            "label": f"Penalità IQR su {column}",
                            "delta": -15,
                            "value": max(score, 0),
                            "reason": f"Valore osservato {normalize_value(value)} fuori dal range atteso {normalize_value(meta['lower'])} - {normalize_value(meta['upper'])} calcolato da Q1 e Q3.",
                        }
                    )

        anomaly_hits = anomaly_map.get(idx, [])
        if anomaly_hits:
            penalty = min(10 * len(anomaly_hits), 25)
            score -= penalty
            reasons.append(f"Presenza di {len(anomaly_hits)} anomalie rilevate su colonne diverse.")
            drivers.append({"column": "anomalies", "type": "aggregate", "value": len(anomaly_hits), "score_impact": -penalty})
            steps.append(
                {
                    "label": "Penalità anomalie aggregate",
                    "delta": -penalty,
                    "value": max(score, 0),
                    "reason": f"Il record concentra {len(anomaly_hits)} segnali anomali su più colonne e riceve una penalità cumulativa.",
                }
            )

        score = max(min(int(round(score)), 100), 0)
        risk_level = "basso rischio" if score >= 70 else "medio rischio" if score >= 40 else "alto rischio"
        steps.append({"label": "Score finale", "delta": 0, "value": score, "reason": f"Classificazione finale: {risk_level}."})
        score_rows.append(
            {
                "row_id": str(idx),
                "entity_label": str(labels.loc[idx]),
                "score": score,
                "risk_level": risk_level,
                "reason_count": len(reasons),
                "reasons": reasons[:4] or ["Nessun segnale rilevante: comportamento vicino al profilo medio."],
                "drivers": drivers[:6],
                "explanation": {
                    "title": f"Score assegnato a {labels.loc[idx]}",
                    "summary": (
                        f"Il record è classificato a {risk_level} con punteggio finale {score}/100. "
                        f"{'Tutti i valori sono vicini alla media e non emergono anomalie statistiche rilevanti.' if not drivers else 'Il punteggio si riduce per penalità statistiche spiegabili.'}"
                    ),
                    "technical": "Lo score parte da 100 e sottrae penalità per z-score elevato, superamento delle soglie IQR e presenza di anomalie multiple.",
                    "variables": [driver["column"] for driver in drivers[:6] if driver.get("column")],
                    "thresholds": {"low_risk_min": 70, "medium_risk_min": 40, "zscore_attention": 2, "zscore_alert": 3},
                    "observations": reasons[:5] or ["Il record non mostra scostamenti rilevanti."],
                    "result": {"score": score, "risk_level": risk_level},
                    "steps": steps,
                    "metric_guides": [
                        {
                            "name": "z-score",
                            "meaning": "Misura quanto un valore si discosta dalla media in unità di deviazione standard.",
                            "why_used": "Aiuta a riconoscere valori molto lontani dal comportamento medio del dataset.",
                        },
                        {
                            "name": "IQR",
                            "meaning": "Rappresenta l'intervallo tra primo e terzo quartile, cioè la parte centrale della distribuzione.",
                            "why_used": "Serve a trovare valori fuori dal range atteso anche quando la distribuzione non è perfettamente normale.",
                        },
                    ],
                },
            }
        )

    entity_rollups = _build_entity_rollups(score_rows)
    ordered = sorted(score_rows, key=lambda item: (item["score"], -item["reason_count"]))[:20]
    all_scores = [item["score"] for item in score_rows]
    return {
        "summary": {
            "average_score": round(sum(all_scores) / len(all_scores), 1) if all_scores else None,
            "high_risk_count": sum(1 for item in score_rows if item["risk_level"] == "alto rischio"),
            "medium_risk_count": sum(1 for item in score_rows if item["risk_level"] == "medio rischio"),
            "low_risk_count": sum(1 for item in score_rows if item["risk_level"] == "basso rischio"),
        },
        "records": ordered,
        "entity_rollups": entity_rollups,
        "rules": [
            "z-score >= 3: penalità forte",
            "z-score tra 2 e 3: penalità moderata",
            "fuori soglia IQR: penalità aggiuntiva",
            "anomalie multiple: penalità cumulativa",
        ],
    }


def _prepare_numeric_stats(frame: pd.DataFrame, numeric_columns: list[str]) -> dict[str, dict[str, Any]]:
    stats: dict[str, dict[str, Any]] = {}
    for column in numeric_columns:
        series = coerce_numeric_series(frame[column])
        clean = series.dropna()
        if clean.shape[0] < 4:
            continue
        q1 = clean.quantile(0.25)
        q3 = clean.quantile(0.75)
        iqr = q3 - q1
        stats[column] = {
            "series": series,
            "mean": clean.mean(),
            "std": clean.std(),
            "q1": q1,
            "q3": q3,
            "iqr": iqr,
            "lower": q1 - 1.5 * iqr,
            "upper": q3 + 1.5 * iqr,
        }
    return stats


def _build_anomaly_map(anomalies: dict[str, Any]) -> dict[Any, list[dict[str, Any]]]:
    mapping: dict[Any, list[dict[str, Any]]] = {}
    for item in anomalies.get("records") or []:
        row_id = item.get("row_id")
        if row_id is None:
            continue
        mapping[str(row_id)] = list(item.get("columns") or [])
        try:
            mapping[int(row_id)] = list(item.get("columns") or [])
        except Exception:
            pass
    return mapping


def _build_entity_rollups(score_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    grouped: dict[str, dict[str, Any]] = {}
    for item in score_rows:
        entity = str(item.get("entity_label") or "Entità")
        bucket = grouped.setdefault(
            entity,
            {
                "entity_label": entity,
                "record_count": 0,
                "score_total": 0.0,
                "high_risk_count": 0,
                "reason_total": 0,
            },
        )
        bucket["record_count"] += 1
        bucket["score_total"] += float(item.get("score") or 0)
        bucket["reason_total"] += int(item.get("reason_count") or 0)
        if item.get("risk_level") == "alto rischio":
            bucket["high_risk_count"] += 1

    rollups: list[dict[str, Any]] = []
    for bucket in grouped.values():
        record_count = max(int(bucket["record_count"]), 1)
        average_score = round(float(bucket["score_total"]) / record_count, 1)
        risk_index = round(100 - average_score, 1)
        if risk_index >= 60:
            risk_band = "alto rischio"
        elif risk_index >= 30:
            risk_band = "medio rischio"
        else:
            risk_band = "basso rischio"
        rollups.append(
            {
                "entity_label": bucket["entity_label"],
                "record_count": record_count,
                "average_score": average_score,
                "risk_index": risk_index,
                "high_risk_count": int(bucket["high_risk_count"]),
                "average_reason_count": round(float(bucket["reason_total"]) / record_count, 1),
                "risk_band": risk_band,
            }
        )

    rollups.sort(key=lambda item: (-float(item["risk_index"]), -int(item["high_risk_count"]), item["entity_label"]))
    return rollups
