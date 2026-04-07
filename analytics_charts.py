from __future__ import annotations

from typing import Any

import pandas as pd

from analytics_utils import coerce_numeric_series, coerce_temporal_series, normalize_value


BUSINESS_NUMERIC_KEYWORDS = (
    "budget",
    "importo",
    "spesa",
    "costo",
    "totale",
    "ammesso",
    "ricavo",
    "fatturato",
    "valore",
)

ENTITY_COLUMN_KEYWORDS = ("soggetto", "ente", "azienda", "partner", "beneficiario", "cluster", "organizzazione")


def build_chart_payloads(
    frame: pd.DataFrame,
    role_detection: dict[str, Any],
    scoring: dict[str, Any] | None = None,
    anomalies: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Prepare business-oriented chart payloads for the analytics UI."""
    charts: list[dict[str, Any]] = []
    numeric_columns = role_detection.get("numeric_columns") or []
    categorical_columns = role_detection.get("categorical_columns") or []
    temporal_columns = role_detection.get("temporal_columns") or []

    primary_numeric = _choose_primary_numeric_column(numeric_columns)
    entity_column = _choose_entity_column(frame, categorical_columns)

    if primary_numeric and primary_numeric in frame.columns:
        distribution_chart = _build_distribution_chart(frame, primary_numeric)
        if distribution_chart:
            charts.append(distribution_chart)

    if entity_column and primary_numeric and entity_column in frame.columns and primary_numeric in frame.columns:
        amount_ranking = _build_amount_ranking_chart(frame, entity_column, primary_numeric)
        if amount_ranking:
            charts.append(amount_ranking)

    risk_ranking = _build_risk_ranking_chart(scoring or {}, entity_column=entity_column, anomalies=anomalies or {})
    if risk_ranking:
        charts.append(risk_ranking)

    if temporal_columns and primary_numeric and primary_numeric in frame.columns:
        trend_chart = _build_temporal_trend_chart(frame, temporal_columns[0], primary_numeric)
        if trend_chart:
            charts.append(trend_chart)

    if not charts and categorical_columns:
        fallback = _build_informative_category_chart(frame, categorical_columns)
        if fallback:
            charts.append(fallback)

    return charts[:4]


def _choose_primary_numeric_column(numeric_columns: list[str]) -> str | None:
    if not numeric_columns:
        return None
    lowered = {column: str(column).lower() for column in numeric_columns}
    for keyword in BUSINESS_NUMERIC_KEYWORDS:
        for column in numeric_columns:
            if keyword in lowered[column]:
                return column
    return numeric_columns[0]


def _choose_entity_column(frame: pd.DataFrame, categorical_columns: list[str]) -> str | None:
    if frame.empty or not categorical_columns:
        return None

    row_count = max(len(frame.index), 1)
    candidates: list[tuple[int, int, str]] = []
    for column in categorical_columns:
        if column not in frame.columns:
            continue
        series = frame[column].dropna().astype(str).str.strip()
        unique_count = int(series.nunique())
        if unique_count <= 1:
            continue
        name_score = 1 if any(keyword in str(column).lower() for keyword in ENTITY_COLUMN_KEYWORDS) else 0
        uniqueness_ratio = unique_count / row_count
        if uniqueness_ratio > 0.98 and name_score == 0:
            continue
        candidates.append((name_score, unique_count, column))

    if not candidates:
        return None
    candidates.sort(key=lambda item: (-item[0], -item[1], item[2]))
    return candidates[0][2]


def _build_distribution_chart(frame: pd.DataFrame, column: str) -> dict[str, Any] | None:
    numeric_series = coerce_numeric_series(frame[column]).dropna()
    if numeric_series.shape[0] < 4:
        return None

    q1 = float(numeric_series.quantile(0.25))
    median = float(numeric_series.quantile(0.5))
    q3 = float(numeric_series.quantile(0.75))
    mean = float(numeric_series.mean())
    minimum = float(numeric_series.min())
    maximum = float(numeric_series.max())
    iqr = q3 - q1
    lower = q1 - 1.5 * iqr
    upper = q3 + 1.5 * iqr
    outliers = numeric_series[(numeric_series < lower) | (numeric_series > upper)].sort_values()
    non_outliers = numeric_series[(numeric_series >= lower) & (numeric_series <= upper)]
    whisker_low = float(non_outliers.min()) if not non_outliers.empty else minimum
    whisker_high = float(non_outliers.max()) if not non_outliers.empty else maximum

    highlighted_outliers = [
        {
            "label": f"Outlier {index + 1}",
            "value": normalize_value(value),
            "raw_value": float(value),
        }
        for index, value in enumerate(outliers.head(6).tolist())
    ]

    return {
        "type": "boxplot",
        "title": f"Distribuzione e soglie di anomalia per {column}",
        "subtitle": "La vista evidenzia dove si concentra la massa dei valori e dove iniziano le code anomale.",
        "x_label": column,
        "y_label": "Distribuzione statistica",
        "value_format": _infer_value_format(column),
        "caption": (
            f"Questo grafico mostra la parte centrale della distribuzione di {column}: il box copre Q1-Q3, "
            "la linea centrale indica la mediana, il marker separato mostra la media e i punti esterni evidenziano outlier."
        ),
        "summary": {
            "min": normalize_value(minimum),
            "q1": normalize_value(q1),
            "median": normalize_value(median),
            "mean": normalize_value(mean),
            "q3": normalize_value(q3),
            "max": normalize_value(maximum),
            "outlier_count": int(outliers.shape[0]),
        },
        "scale": {
            "min": minimum,
            "max": maximum,
            "whisker_low": whisker_low,
            "whisker_high": whisker_high,
            "q1": q1,
            "median": median,
            "mean": mean,
            "q3": q3,
            "lower_bound": lower,
            "upper_bound": upper,
        },
        "outliers": highlighted_outliers,
        "explanation": {
            "title": f"Distribuzione statistica di {column}",
            "summary": (
                f"La maggior parte dei valori di {column} si concentra tra {normalize_value(q1)} e {normalize_value(q3)}; "
                f"la mediana è {normalize_value(median)} e gli outlier stimati sono {int(outliers.shape[0])}."
            ),
            "technical": (
                "Il boxplot usa minimo, quartili e massimo osservati. Le soglie di attenzione sono calcolate con IQR, "
                "quindi un valore fuori dal range Q1 - 1.5*IQR / Q3 + 1.5*IQR viene trattato come potenzialmente anomalo."
            ),
            "variables": [column],
            "thresholds": {
                "q1": normalize_value(q1),
                "median": normalize_value(median),
                "q3": normalize_value(q3),
                "mean": normalize_value(mean),
                "lower_bound": normalize_value(lower),
                "upper_bound": normalize_value(upper),
            },
            "observations": [
                f"Range osservato: {normalize_value(minimum)} - {normalize_value(maximum)}",
                f"Valori centrali tra Q1 e Q3: {normalize_value(q1)} - {normalize_value(q3)}",
                f"Outlier rilevati: {int(outliers.shape[0])}",
            ],
        },
    }


def _build_amount_ranking_chart(frame: pd.DataFrame, entity_column: str, numeric_column: str) -> dict[str, Any] | None:
    working = frame[[entity_column, numeric_column]].copy()
    working[entity_column] = working[entity_column].astype(str).str.strip()
    working["__value__"] = coerce_numeric_series(working[numeric_column])
    grouped = (
        working.dropna(subset=["__value__"])
        .loc[lambda data: data[entity_column] != ""]
        .groupby(entity_column, as_index=False)["__value__"]
        .sum()
        .sort_values("__value__", ascending=False)
    )
    if grouped.empty:
        return None

    top = grouped.head(8)
    leader_value = float(top["__value__"].iloc[0])
    total_value = float(grouped["__value__"].sum()) or 1.0
    return {
        "type": "ranking",
        "ranking_kind": "amount",
        "title": f"Chi pesa di più per {numeric_column}",
        "subtitle": "Ranking economico dei soggetti ordinati per importo aggregato, non per semplice frequenza.",
        "x_label": entity_column,
        "y_label": f"Totale {numeric_column}",
        "value_format": _infer_value_format(numeric_column),
        "caption": (
            f"Questo ranking mostra i soggetti con il maggior {numeric_column} complessivo, "
            "per capire chi concentra più valore economico nel dataset filtrato."
        ),
        "points": [
            {
                "label": str(row[entity_column]),
                "value": normalize_value(row["__value__"]),
                "raw_value": float(row["__value__"]),
                "meta": f"{round((float(row['__value__']) / total_value) * 100, 1)}% del totale",
            }
            for _, row in top.iterrows()
        ],
        "explanation": {
            "title": f"Ranking per importo aggregato: {numeric_column}",
            "summary": (
                f"Il soggetto con maggiore peso economico è {str(top[entity_column].iloc[0])} con "
                f"{normalize_value(leader_value)} su un totale di {normalize_value(total_value)}."
            ),
            "technical": "Il ranking aggrega la metrica numerica per soggetto tramite somma e ordina in modo decrescente.",
            "variables": [entity_column, numeric_column],
            "thresholds": {},
            "observations": [
                f"Soggetti mostrati: {int(top.shape[0])}",
                f"Leader economico: {str(top[entity_column].iloc[0])}",
            ],
        },
    }


def _build_risk_ranking_chart(
    scoring: dict[str, Any],
    entity_column: str | None,
    anomalies: dict[str, Any],
) -> dict[str, Any] | None:
    entity_rollups = scoring.get("entity_rollups") or []
    if entity_rollups:
        top = entity_rollups[:8]
        return {
            "type": "ranking",
            "ranking_kind": "risk",
            "title": "Soggetti più esposti al rischio",
            "subtitle": "Ordina i soggetti per score medio peggiore e concentra l’attenzione dove rischio e impatto si accumulano.",
            "x_label": entity_column or "Soggetto",
            "y_label": "Indice di rischio",
            "value_format": "risk_index",
            "caption": (
                "Questo ranking mostra i soggetti con score medio più basso. Un indice più alto indica un rischio più concentrato "
                "e aiuta a capire dove approfondire scoring e anomalie."
            ),
            "points": [
                {
                    "label": str(item.get("entity_label") or "Entità"),
                    "value": normalize_value(item.get("risk_index")),
                    "raw_value": float(item.get("risk_index") or 0),
                    "meta": (
                        f"score medio {normalize_value(item.get('average_score'))}/100 | "
                        f"alto rischio {normalize_value(item.get('high_risk_count'))}/{normalize_value(item.get('record_count'))}"
                    ),
                    "severity": str(item.get("risk_band") or ""),
                }
                for item in top
            ],
            "explanation": {
                "title": "Ranking per rischio aggregato",
                "summary": (
                    f"Il soggetto più esposto è {str(top[0].get('entity_label') or 'Entità')} con indice di rischio "
                    f"{normalize_value(top[0].get('risk_index'))}."
                ),
                "technical": (
                    "L'indice di rischio deriva da 100 - score medio; il ranking considera anche il numero di record "
                    "ad alto rischio per ogni soggetto."
                ),
                "variables": ["score medio", "record ad alto rischio"],
                "thresholds": {"high_risk_cutoff": 60, "medium_risk_cutoff": 30},
                "observations": [
                    f"Soggetti analizzati: {len(entity_rollups)}",
                    f"Totale record anomali nel dataset: {normalize_value((anomalies.get('summary') or {}).get('flagged_record_count'))}",
                ],
            },
        }

    return None


def _build_temporal_trend_chart(frame: pd.DataFrame, time_column: str, numeric_column: str) -> dict[str, Any] | None:
    temporal_series = coerce_temporal_series(frame[time_column])
    temporal_frame = frame.assign(__time__=temporal_series).dropna(subset=["__time__"]).sort_values("__time__")
    if temporal_frame.empty:
        return None

    grouped = (
        temporal_frame.assign(__value__=coerce_numeric_series(temporal_frame[numeric_column]))
        .dropna(subset=["__value__"])
        .groupby("__time__", as_index=False)["__value__"]
        .sum()
        .tail(16)
    )
    if grouped.empty:
        return None

    first_value = float(grouped["__value__"].iloc[0])
    last_value = float(grouped["__value__"].iloc[-1])
    delta_pct = ((last_value - first_value) / first_value * 100) if first_value else None
    direction = "crescita" if last_value > first_value else "calo" if last_value < first_value else "stabilità"

    return {
        "type": "trend",
        "title": f"Andamento nel tempo di {numeric_column}",
        "subtitle": "Serie aggregata per periodo per capire direzione e intensità del trend.",
        "x_label": time_column,
        "y_label": numeric_column,
        "value_format": _infer_value_format(numeric_column),
        "caption": (
            f"Questo trend mostra l’evoluzione aggregata di {numeric_column} nel tempo: "
            "serve a capire se il valore cresce, cala o resta stabile nel periodo osservato."
        ),
        "points": [{"label": normalize_value(row["__time__"]), "value": normalize_value(row["__value__"]), "raw_value": float(row["__value__"])} for _, row in grouped.iterrows()],
        "markers": {
            "first": normalize_value(first_value),
            "last": normalize_value(last_value),
            "delta_pct": normalize_value(delta_pct),
        },
        "explanation": {
            "title": f"Trend temporale {numeric_column}",
            "summary": (
                f"Il trend mostra una {direction} tra {normalize_value(grouped['__time__'].iloc[0])} e "
                f"{normalize_value(grouped['__time__'].iloc[-1])}."
            ),
            "technical": "La serie aggrega il valore numerico per periodo temporale e ne confronta il primo e l'ultimo punto osservato.",
            "variables": [time_column, numeric_column],
            "thresholds": {},
            "observations": [
                f"Primo valore: {normalize_value(first_value)}",
                f"Ultimo valore: {normalize_value(last_value)}",
                f"Variazione percentuale: {normalize_value(delta_pct)}%",
            ],
        },
    }


def _build_informative_category_chart(frame: pd.DataFrame, categorical_columns: list[str]) -> dict[str, Any] | None:
    for column in categorical_columns:
        counts = frame[column].dropna().astype(str).value_counts()
        if counts.empty:
            continue
        if int(counts.max()) <= 1:
            continue
        top = counts.head(8)
        return {
            "type": "ranking",
            "ranking_kind": "category_share",
            "title": f"Categorie più ricorrenti in {column}",
            "subtitle": "Mostrato solo quando esiste una concentrazione reale e non una frequenza uniforme.",
            "x_label": column,
            "y_label": "Numero di record",
            "value_format": "integer",
            "caption": "Questo grafico resta disponibile solo quando la distribuzione categorica è davvero concentrata e leggibile.",
            "points": [{"label": str(value), "value": int(count), "raw_value": int(count), "meta": ""} for value, count in top.items()],
        }
    return None


def _infer_value_format(column: str) -> str:
    lowered = str(column).lower()
    if any(keyword in lowered for keyword in ("budget", "importo", "spesa", "costo", "ricavo", "fatturato", "ammesso")):
        return "currency"
    if "%" in lowered or "percent" in lowered:
        return "percent"
    return "number"
