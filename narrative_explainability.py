from __future__ import annotations

from typing import Any


def build_storytelling_payload(
    insights: list[dict[str, Any]],
    analysis: dict[str, Any],
    reference_map: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    storytelling: list[dict[str, Any]] = []
    reference_map = reference_map or {}
    linked_documents = reference_map.get("linked_documents") or []
    linked_entities = reference_map.get("linked_entities") or []
    scoring = ((analysis.get("advanced") or {}).get("scoring") or {}).get("summary") or {}
    anomalies = ((analysis.get("advanced") or {}).get("anomalies") or {}).get("summary") or {}

    for item in insights[:6]:
        kind = str(item.get("kind") or "insight")
        message = str(item.get("message") or "Insight disponibile.")
        risk_level = "opportunity"
        suggested_actions = ["Verifica il segmento o i record che stanno trainando il segnale."]
        if kind in {"quality", "variability", "concentration"}:
            risk_level = "risk"
            suggested_actions = [
                "Controlla le fonti più influenti prima di prendere decisioni operative.",
                "Valuta se serve un approfondimento documentale o un questionario mirato.",
            ]
        elif kind == "trend":
            suggested_actions = [
                "Confronta il trend con i soggetti o periodi che spiegano la variazione.",
                "Valuta se il cambiamento suggerisce priorità di investimento o presidio.",
            ]
        storytelling.append(
            {
                "title": item.get("title") or "Insight",
                "observation": message,
                "interpretation": _interpretation_for(kind, analysis),
                "supporting_evidence": [
                    f"Righe analizzate: {analysis.get('filtered_row_count')} su {analysis.get('row_count')}",
                    f"Record ad alto rischio: {scoring.get('high_risk_count', 0)}",
                    f"Record anomali: {anomalies.get('flagged_record_count', 0)}",
                ],
                "impacted_entities": linked_entities[:4],
                "related_documents": linked_documents[:3],
                "risk_or_opportunity": risk_level,
                "suggested_actions": suggested_actions,
                "confidence": "medium" if linked_documents else "medium-low",
                "traceability": {
                    "insight_kind": kind,
                    "variables": item.get("variables") or [],
                    "thresholds": item.get("thresholds") or {},
                },
            }
        )
    return storytelling


def _interpretation_for(kind: str, analysis: dict[str, Any]) -> str:
    if kind == "quality":
        return "La qualità del dato può ridurre affidabilità e comparabilità degli insight successivi."
    if kind == "variability":
        return "La dispersione elevata indica eterogeneità rilevante: il valore medio da solo rischia di essere fuorviante."
    if kind == "concentration":
        return "La concentrazione suggerisce dipendenza da pochi soggetti o classi, con possibili squilibri di esposizione."
    if kind == "trend":
        return "La dinamica temporale segnala un cambiamento da monitorare perché può impattare priorità e allocazione delle risorse."
    if kind == "filter":
        return f"L'interpretazione vale per il perimetro filtrato corrente e non per l'intero dataset di {analysis.get('row_count')} righe."
    return "Questo segnale aiuta a leggere il dataset in chiave decisionale, non solo descrittiva."
