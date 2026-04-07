from __future__ import annotations

from typing import Any


def attach_insight_explanations(insights: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Attach reusable explanation payloads to insights."""
    enriched: list[dict[str, Any]] = []
    for item in insights or []:
        enriched.append(
            {
                **item,
                "explanation": {
                    "title": item.get("title") or "Insight",
                    "summary": item.get("message") or "Insight generato sui dati correnti.",
                    "technical": "L'insight deriva dall'interpretazione di KPI, profili colonna e segnali statistici sul sottoinsieme filtrato.",
                    "variables": item.get("variables") or [],
                    "thresholds": item.get("thresholds") or {},
                    "observations": item.get("observations") or [item.get("message")] if item.get("message") else [],
                },
            }
        )
    return enriched


def attach_kpi_explanations(kpis: dict[str, Any]) -> dict[str, Any]:
    """Attach explanation blocks to KPI payloads."""
    payload = dict(kpis or {})
    overview = dict(payload.get("overview") or {})
    overview["explanation"] = {
        "title": "KPI di overview",
        "summary": "Indicatori di sintesi sulla base analizzata.",
        "technical": "L'overview riassume osservazioni, colonne e distribuzioni principali del dataset filtrato.",
        "variables": [],
        "thresholds": {},
        "observations": [f"Osservazioni analizzate: {overview.get('observation_count')}"],
    }
    payload["overview"] = overview

    payload["numeric"] = [
        {
            **item,
            "explanation": {
                "title": f"KPI numerico {item.get('column')}",
                "summary": f"Media {item.get('mean')}, mediana {item.get('median')} e dispersione {item.get('std')}.",
                "technical": "Il KPI numerico usa count, media, mediana, quartili, deviazione standard e coefficiente di variazione.",
                "variables": [item.get("column")],
                "thresholds": {"q1": item.get("p25"), "q3": item.get("p75")},
                "observations": [
                    f"Min: {item.get('min')}",
                    f"Max: {item.get('max')}",
                    f"CV: {item.get('cv')}",
                ],
            },
        }
        for item in payload.get("numeric") or []
    ]

    business = dict(payload.get("business") or {})
    business["growth"] = [
        {
            **item,
            "explanation": {
                "title": f"Crescita di {item.get('metric_column')}",
                "summary": f"Direzione: {item.get('direction')} con variazione {item.get('growth_pct')}%.",
                "technical": "La crescita confronta il primo e l'ultimo valore aggregato sulla dimensione temporale.",
                "variables": [item.get("time_column"), item.get("metric_column")],
                "thresholds": {},
                "observations": [
                    f"Inizio: {item.get('start_value')}",
                    f"Fine: {item.get('end_value')}",
                ],
            },
        }
        for item in business.get("growth") or []
    ]
    business["ranking"] = [
        {
            **item,
            "explanation": {
                "title": f"Ranking {item.get('category')}",
                "summary": f"La categoria vale {item.get('value')} e rappresenta il {item.get('share_pct')}% del totale.",
                "technical": "Il ranking ordina categorie per somma del principale valore numerico o per frequenza.",
                "variables": [item.get("category_column"), item.get("value_column")],
                "thresholds": {},
                "observations": [f"Posizione in classifica: {item.get('rank')}"],
            },
        }
        for item in business.get("ranking") or []
    ]
    payload["business"] = business
    return payload
