from __future__ import annotations

from typing import Any


def build_insights(
    column_profiles: list[dict[str, Any]],
    kpis: dict[str, Any],
    filtered_row_count: int,
    total_row_count: int,
) -> list[dict[str, Any]]:
    """Generate compact business-readable insights from profiles and KPIs."""
    # COMMENTO: Traduce KPI e profili colonna in insight sintetici e leggibili lato business.
    insights: list[dict[str, Any]] = []

    if filtered_row_count != total_row_count:
        insights.append(
            {
                "kind": "filter",
                "title": "Analisi sul sottoinsieme filtrato",
                "message": f"L'analisi corrente considera {filtered_row_count} righe su {total_row_count} totali.",
            }
        )

    for column in column_profiles:
        null_count = int(column.get("null_count") or 0)
        non_null_count = int(column.get("non_null_count") or 0)
        total = null_count + non_null_count
        if total <= 0:
            continue
        null_ratio = null_count / total
        if null_ratio >= 0.25:
            insights.append(
                {
                    "kind": "quality",
                    "title": f"Valori nulli rilevanti in {column['name']}",
                    "message": f"La colonna {column['name']} ha {null_count} valori nulli ({round(null_ratio * 100, 1)}% del campione analizzato).",
                }
            )

    for item in kpis.get("numeric") or []:
        cv = item.get("cv")
        if isinstance(cv, (int, float)) and cv >= 0.75:
            insights.append(
                {
                    "kind": "variability",
                    "title": f"Alta variabilita in {item['column']}",
                    "message": f"La colonna {item['column']} mostra forte dispersione: deviazione standard {item.get('std')} e coefficiente di variazione {round(cv, 2)}.",
                }
            )

    for item in (kpis.get("business") or {}).get("concentration") or []:
        top_1_share = item.get("top_1_share_pct")
        if isinstance(top_1_share, (int, float)) and top_1_share >= 50:
            insights.append(
                {
                    "kind": "concentration",
                    "title": "Forte concentrazione su una categoria",
                    "message": f"La categoria {item.get('leader')} pesa da sola per il {round(top_1_share, 1)}% del totale nella colonna {item.get('category_column')}.",
                }
            )

    for item in (kpis.get("business") or {}).get("growth") or []:
        growth_pct = item.get("growth_pct")
        if isinstance(growth_pct, (int, float)):
            direction = "crescita" if growth_pct > 0 else "calo" if growth_pct < 0 else "stabilita"
            insights.append(
                {
                    "kind": "trend",
                    "title": f"Andamento temporale per {item.get('metric_column')}",
                    "message": f"Si osserva una {direction} del {round(growth_pct, 1)}% tra {item.get('start')} e {item.get('end')}.",
                }
            )

    if not insights:
        insights.append(
            {
                "kind": "overview",
                "title": "Profilo pronto per analisi successive",
                "message": "Il dataset e stato profilato correttamente; puoi usare KPI, filtri e preview per interpretare il contenuto e preparare benchmark o scoring futuri.",
            }
        )

    return insights[:8]

