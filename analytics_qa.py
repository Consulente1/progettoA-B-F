from __future__ import annotations

from typing import Any


def answer_analytics_question(question: str, analysis: dict[str, Any]) -> dict[str, Any]:
    """Return a grounded natural-language answer using the current analytics context."""
    text = " ".join(str(question or "").lower().split())
    if not text:
        return {"answer": "Scrivi una domanda sui dati correnti per ottenere un'analisi contestuale.", "suggestions": _default_suggestions()}

    if any(keyword in text for keyword in ("rischio", "score", "critico")):
        return {"answer": _answer_risk_question(analysis), "suggestions": _default_suggestions()}
    if any(keyword in text for keyword in ("anom", "outlier", "sospett")):
        return {"answer": _answer_anomaly_question(analysis), "suggestions": _default_suggestions()}
    if any(keyword in text for keyword in ("trend", "previs", "forecast", "crescita", "calo")):
        return {"answer": _answer_forecast_question(analysis), "suggestions": _default_suggestions()}
    if any(keyword in text for keyword in ("spes", "speso", "spende", "spesa", "importo", "tipologia", "attivit")):
        return {"answer": _answer_spending_question(analysis), "suggestions": _default_suggestions()}
    if any(keyword in text for keyword in ("categoria", "grupp", "segment", "cluster", "confront")):
        return {"answer": _answer_comparison_question(analysis), "suggestions": _default_suggestions()}
    if any(keyword in text for keyword in ("kpi", "media", "mediana", "quartil", "statistic")):
        return {"answer": _answer_kpi_question(analysis), "suggestions": _default_suggestions()}
    return {"answer": _answer_overview_question(analysis), "suggestions": _default_suggestions()}


def _answer_overview_question(analysis: dict[str, Any]) -> str:
    filtered_rows = analysis.get("filtered_row_count")
    total_rows = analysis.get("row_count")
    column_count = analysis.get("column_count")
    active_filters = analysis.get("active_filters") or []
    insights = analysis.get("insights") or []
    summary = [
        f"Sto analizzando {filtered_rows} righe su {total_rows} totali e {column_count} colonne.",
        f"Filtri attivi: {', '.join(item.get('label', '') for item in active_filters) if active_filters else 'nessuno'}.",
        f"Insight automatici disponibili: {len(insights)}.",
    ]
    if insights:
        summary.append(f"Il segnale principale al momento è: {insights[0].get('message')}.")
    return "\n".join(summary)


def _answer_kpi_question(analysis: dict[str, Any]) -> str:
    numeric = (analysis.get("kpis") or {}).get("numeric") or []
    if not numeric:
        return "Nel sottoinsieme corrente non ci sono KPI numerici disponibili."
    top = numeric[0]
    return (
        f"Per la colonna {top.get('column')} la media è {top.get('mean')}, "
        f"la mediana è {top.get('median')}, il minimo è {top.get('min')} e il massimo è {top.get('max')}. "
        f"La deviazione standard è {top.get('std')}, quindi puoi leggere la dispersione rispetto al valore medio."
    )


def _answer_risk_question(analysis: dict[str, Any]) -> str:
    scoring = (analysis.get("advanced") or {}).get("scoring") or {}
    summary = scoring.get("summary") or {}
    records = scoring.get("records") or []
    if not records:
        return "Non sono disponibili score interpretabili sul campione corrente, probabilmente per mancanza di dati numerici sufficienti."
    top = records[0]
    return (
        f"Lo score medio del campione è {summary.get('average_score')} su 100. "
        f"I record ad alto rischio sono {summary.get('high_risk_count')}. "
        f"Il caso più critico visibile è {top.get('entity_label')} con score {top.get('score')} ({top.get('risk_level')}). "
        f"Motivazione principale: {' '.join(top.get('reasons') or [])}"
    )


def _answer_anomaly_question(analysis: dict[str, Any]) -> str:
    anomalies = (analysis.get("advanced") or {}).get("anomalies") or {}
    columns = anomalies.get("columns") or []
    if not columns:
        return "Nel sottoinsieme corrente non sono state rilevate anomalie forti con le regole z-score e IQR."
    top = columns[0]
    return (
        f"La colonna con più anomalie è {top.get('column')}: {top.get('flagged_count')} record flaggati "
        f"({top.get('zscore_count')} via z-score, {top.get('iqr_count')} via IQR). "
        f"Intervallo atteso stimato: da {top.get('lower_bound')} a {top.get('upper_bound')}."
    )


def _answer_comparison_question(analysis: dict[str, Any]) -> str:
    comparisons = ((analysis.get("advanced") or {}).get("segmentation") or {}).get("comparisons") or []
    if comparisons:
        top = comparisons[0]
        parts = [f"{row.get('group')}: media {row.get('mean')} su {row.get('metric_column')}" for row in (top.get("rows") or [])[:3]]
        return f"{top.get('title')}. Confronto sintetico: {' | '.join(parts)}."

    ranking = ((analysis.get("kpis") or {}).get("business") or {}).get("ranking") or []
    if ranking:
        top = ranking[0]
        return f"La categoria più rilevante nel contesto corrente è {top.get('category')} con valore {top.get('value')} e quota {top.get('share_pct')}%."
    return "Al momento non ho confronti fra gruppi sufficientemente robusti nel contesto corrente."


def _answer_forecast_question(analysis: dict[str, Any]) -> str:
    forecasts = ((analysis.get("advanced") or {}).get("forecasts") or {}).get("items") or []
    if not forecasts:
        return "Non posso formulare una previsione nel contesto corrente perché manca una serie temporale numerica con storico sufficiente."
    top = forecasts[0]
    return (
        f"Per {top.get('metric_column')} osservo una {top.get('direction')} sul periodo disponibile. "
        f"Ultimo valore: {top.get('last_observation', {}).get('value')}. "
        f"Stima semplice per il periodo successivo: {top.get('next_estimate', {}).get('value')}. "
        f"Affidabilità: {top.get('reliability') or 'media'}."
    )


def _answer_spending_question(analysis: dict[str, Any]) -> str:
    charts = analysis.get("charts") or []
    amount_chart = next((item for item in charts if item.get("ranking_kind") == "amount"), None)
    business_ranking = ((analysis.get("kpis") or {}).get("business") or {}).get("ranking") or []

    if amount_chart and (amount_chart.get("points") or []):
        points = amount_chart.get("points") or []
        leader = points[0]
        lines = [f"Il soggetto con maggiore spesa aggregata è {leader.get('label')} con {leader.get('value')}."]
        if len(points) > 1:
            lines.append("Top soggetti per importo: " + " | ".join(f"{item.get('label')}: {item.get('value')}" for item in points[:3]) + ".")
        if business_ranking:
            top_category = business_ranking[0]
            lines.append(
                f"La tipologia/categoria più rilevante nel contesto corrente è {top_category.get('category')} con valore {top_category.get('value')} e quota {top_category.get('share_pct')}%."
            )
        return "\n".join(lines)

    if business_ranking:
        top_category = business_ranking[0]
        return (
            f"Non ho un ranking soggetto-importo già pronto, ma la categoria più pesante nel dataset corrente è "
            f"{top_category.get('category')} con valore {top_category.get('value')} e quota {top_category.get('share_pct')}%."
        )

    return "Nel contesto corrente non riesco a costruire un ranking di spesa leggibile. Verifica che il dataset abbia una colonna soggetto e una colonna importo/spesa."


def _default_suggestions() -> list[str]:
    return [
        "Quali sono i record più rischiosi?",
        "Dove vedi le anomalie principali?",
        "Che trend emerge dai dati?",
        "Chi ha speso di più e per quale tipologia?",
    ]
