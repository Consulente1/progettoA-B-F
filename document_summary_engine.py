from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Literal, Optional

from llm import LLMClient, SystemMessageT as SystemMessage, UserMessageT as UserMessage


QueryMode = Literal["textual", "numeric", "hybrid"]


INTENT_SIGNAL_MAP: dict[str, tuple[str, ...]] = {
    "general_summary": (
        "sintesi",
        "riassunto",
        "overview",
        "summary",
        "abstract",
        "quadro generale",
        "in breve",
        "panoramica",
    ),
    "progress_status": (
        "progresso",
        "avanzamento",
        "stato di avanzamento",
        "stato attuale",
        "current status",
        "progress",
        "ongoing",
        "milestone",
        "milestones",
        "timeline",
        "roadmap",
        "attivita svolte",
        "attivita in corso",
    ),
    "results_outcomes": (
        "risultati",
        "esiti",
        "outcome",
        "deliverable",
        "achievement",
        "achievements",
        "target raggiunti",
        "main findings",
    ),
    "risks_constraints": (
        "criticita",
        "criticit",
        "rischi",
        "vincoli",
        "constraint",
        "constraints",
        "risk",
        "risks",
        "issues",
        "limitations",
        "delay",
        "delays",
        "dipendenze",
        "dependencies",
        "ostacoli",
    ),
    "economic_numerical": (
        "costo",
        "costi",
        "budget",
        "spesa",
        "spese",
        "expenses",
        "funding",
        "allocation",
        "allocazione",
        "importi",
        "numeri",
        "dati economici",
        "financial",
        "euro",
        "totale",
        "tabella",
    ),
    "organization_governance": (
        "organizzazione",
        "governance",
        "management",
        "struttura",
        "ruoli",
        "staff",
        "staffing",
        "personale",
        "recruitment",
        "assunzioni",
        "organico",
        "coordinamento",
    ),
    "timeline_chronology": (
        "cronologia",
        "timeline",
        "sequenza",
        "date",
        "scadenze",
        "deadline",
        "fasi",
        "periodi",
        "periodo",
    ),
    "requirements_decisions": (
        "obblighi",
        "requisiti",
        "requirement",
        "requirements",
        "decisioni",
        "decision",
        "compliance",
        "must",
        "deve",
        "devono",
        "mandatory",
    ),
    "comparison": (
        "confronto",
        "compare",
        "comparison",
        "rispetto a",
        "vs",
        "differenza",
        "scostamento",
        "sezioni",
        "periodi",
    ),
}


SECTION_HINTS: dict[str, tuple[str, ...]] = {
    "general_summary": ("summary", "overview", "executive", "introduction", "conclusion", "abstract"),
    "progress_status": ("progress", "status", "ongoing", "completed", "milestone", "timeline", "update"),
    "results_outcomes": ("results", "outcomes", "deliverable", "achievement", "impact"),
    "risks_constraints": ("risk", "issue", "constraint", "limitation", "dependency", "delay"),
    "economic_numerical": ("budget", "cost", "expense", "financial", "allocation", "funding", "table"),
    "organization_governance": ("governance", "organization", "management", "staff", "role", "recruit"),
    "timeline_chronology": ("timeline", "schedule", "date", "period", "phase", "roadmap"),
    "requirements_decisions": ("requirement", "obligation", "decision", "compliance", "approval"),
    "comparison": ("comparison", "versus", "difference", "change", "delta"),
}


@dataclass
class QuestionProfile:
    scores: dict[str, float]
    primary_intent: str
    secondary_intents: list[str]
    focus_terms: list[str]
    expected_elements: list[str]
    structure_hint: str
    numeric_focus: bool


def _clean_text(value: Any) -> str:
    # COMMENTO: Pulisce text.
    text = "" if value is None else str(value)
    text = text.replace("_x000D_", "\n").replace("\xa0", " ")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return re.sub(r"[ \t]+", " ", text).strip()


def _normalize_for_match(text: str) -> str:
    # COMMENTO: Normalizza for match.
    lowered = _clean_text(text).lower()
    return re.sub(r"[^a-z0-9àèéìòù/\-\s]", " ", lowered)


def _tokenize(text: str) -> list[str]:
    # COMMENTO: Suddivide in token.
    return re.findall(r"[a-z0-9àèéìòù]{2,}", _normalize_for_match(text))


def _unique_preserve(values: list[str]) -> list[str]:
    # COMMENTO: Gestisce unique preserve.
    seen: set[str] = set()
    out: list[str] = []
    for value in values:
        if value not in seen:
            seen.add(value)
            out.append(value)
    return out


def infer_question_profile(question: str, query_mode: QueryMode) -> QuestionProfile:
    # COMMENTO: Determina question profile.
    normalized = _normalize_for_match(question)
    tokens = _tokenize(question)
    scores: dict[str, float] = {}

    for intent, signals in INTENT_SIGNAL_MAP.items():
        score = 0.0
        for signal in signals:
            signal_norm = _normalize_for_match(signal)
            if signal_norm and signal_norm in normalized:
                score += 2.5 if " " in signal_norm else 1.5
        scores[intent] = score

    if query_mode == "numeric":
        scores["economic_numerical"] = scores.get("economic_numerical", 0.0) + 2.0
    elif query_mode == "textual":
        scores["general_summary"] = scores.get("general_summary", 0.0) + 0.6

    ranked = sorted(scores.items(), key=lambda item: item[1], reverse=True)
    primary_intent = ranked[0][0] if ranked and ranked[0][1] > 0 else "general_summary"
    secondary_intents = [name for name, score in ranked[1:4] if score > 0]

    expected_map = {
        "general_summary": ["overview", "key points", "conclusion"],
        "progress_status": ["current status", "completed or ongoing activities", "critical issues if present"],
        "results_outcomes": ["main results", "supporting evidence", "implications"],
        "risks_constraints": ["constraints or risks", "impact", "mitigation or status if present"],
        "economic_numerical": ["economic frame", "key figures", "interpretation of numbers"],
        "organization_governance": ["organizational setup", "roles or staffing", "operational implications"],
        "timeline_chronology": ["time sequence", "phases or milestones", "current point in time"],
        "requirements_decisions": ["requirements or decisions", "scope", "implications"],
        "comparison": ["comparison frame", "main differences", "interpretation"],
    }
    structure_map = {
        "general_summary": "overview + essential points + closing takeaway",
        "progress_status": "current status + completed/ongoing activities + issues or next steps if present",
        "results_outcomes": "results + evidence + concise interpretation",
        "risks_constraints": "critical points + impact + management status if present",
        "economic_numerical": "economic frame + numbers that matter + interpretation",
        "organization_governance": "organizational picture + roles/staffing + operational significance",
        "timeline_chronology": "sequence of phases + current stage + relevant transitions",
        "requirements_decisions": "requirements/decisions + scope + consequences",
        "comparison": "shared frame + differences + synthesis",
    }

    stopwords = {
        "del", "della", "dello", "delle", "degli", "dei", "nel", "nella", "nelle", "negli", "che", "per", "con",
        "una", "uno", "dati", "documento", "dammi", "fammi", "riportando", "sintesi", "summary", "please",
    }
    focus_terms = [token for token in tokens if token not in stopwords][:10]

    numeric_focus = primary_intent == "economic_numerical" or any(
        intent == "economic_numerical" for intent in secondary_intents
    )
    return QuestionProfile(
        scores=scores,
        primary_intent=primary_intent,
        secondary_intents=secondary_intents,
        focus_terms=_unique_preserve(focus_terms),
        expected_elements=expected_map.get(primary_intent, expected_map["general_summary"]),
        structure_hint=structure_map.get(primary_intent, structure_map["general_summary"]),
        numeric_focus=numeric_focus,
    )


def _score_chunk_for_profile(chunk: dict[str, Any], question: str, profile: QuestionProfile) -> float:
    # COMMENTO: Calcola il punteggio di chunk for profile.
    content = _normalize_for_match(chunk.get("content", ""))
    title = _normalize_for_match(chunk.get("document_name", ""))
    base_score = float(chunk.get("relevance_score", 0.0) or 0.0)
    score = base_score * 3.0

    for term in profile.focus_terms:
        if term in content:
            score += 1.2
        if term in title:
            score += 0.8

    intent_stack = [profile.primary_intent] + profile.secondary_intents
    for idx, intent in enumerate(intent_stack):
        weight = 2.4 if idx == 0 else 1.1
        for hint in SECTION_HINTS.get(intent, ()):
            hint_norm = _normalize_for_match(hint)
            if hint_norm in content:
                score += weight
            if hint_norm in title:
                score += weight + 0.3

    if profile.numeric_focus:
        numeric_matches = len(re.findall(r"\b\d[\d.,%]*\b", str(chunk.get("content", ""))))
        score += min(2.5, numeric_matches * 0.2)

    if profile.primary_intent == "progress_status":
        progress_markers = ("completed", "ongoing", "current", "status", "milestone", "phase", "progress", "update")
        score += sum(0.5 for marker in progress_markers if marker in content)

    return score


def rank_chunks_by_intent(
    question: str,
    chunks: list[dict[str, Any]],
    profile: QuestionProfile,
    top_primary: int = 3,
    top_secondary: int = 2,
) -> dict[str, list[dict[str, Any]]]:
    # COMMENTO: Ordina chunks by intent.
    scored = []
    for chunk in chunks:
        enriched = dict(chunk)
        enriched["intent_score"] = round(_score_chunk_for_profile(chunk, question, profile), 4)
        scored.append(enriched)

    ranked = sorted(scored, key=lambda item: float(item.get("intent_score", 0.0)), reverse=True)
    primary = ranked[: max(1, top_primary)]
    secondary = ranked[max(1, top_primary): max(1, top_primary) + max(0, top_secondary)]
    return {"primary": primary, "secondary": secondary, "all_ranked": ranked}


def _format_evidence_block(label: str, chunks: list[dict[str, Any]], max_chars: int) -> str:
    # COMMENTO: Formatta evidence block.
    if not chunks:
        return f"## {label}\nNessuna evidenza disponibile."
    lines: list[str] = [f"## {label}"]
    for idx, chunk in enumerate(chunks, start=1):
        excerpt = _clean_text(chunk.get("content", ""))[:max_chars]
        lines.append(
            f"[{idx}] source={chunk.get('document_name', 'Unknown')} | kind={chunk.get('content_kind', 'text')} | "
            f"base_score={chunk.get('relevance_score', 0.0)} | intent_score={chunk.get('intent_score', 0.0)}\n{excerpt}"
        )
    return "\n\n".join(lines)


def build_ranked_context(question: str, chunks: list[dict[str, Any]], profile: QuestionProfile) -> dict[str, Any]:
    # COMMENTO: Costruisce ranked context.
    ranked = rank_chunks_by_intent(question, chunks, profile)
    return {
        "profile": profile,
        "primary_chunks": ranked["primary"],
        "secondary_chunks": ranked["secondary"],
        "context": "\n\n".join(
            [
                _format_evidence_block("Primary Evidence", ranked["primary"], max_chars=700),
                _format_evidence_block("Secondary Evidence", ranked["secondary"], max_chars=350),
            ]
        ),
    }


def build_summary_system_prompt(query_mode: QueryMode) -> str:
    # COMMENTO: Costruisce summary system prompt.
    mode_specific = {
        "textual": "Privilegia contenuto descrittivo, passaggi logici e formulazioni aderenti al testo.",
        "numeric": "Quando usi numeri, non limitarli a elencarli: collegali al significato richiesto dalla domanda.",
        "hybrid": "Integra testo e numeri distinguendo fatti, interpretazioni caute e limiti del contesto.",
    }[query_mode]
    return (
        "Sei un assistente di sintesi documentale guidata dall'intento. "
        "Devi rispondere solo sulla base delle evidenze fornite, senza inventare. "
        "Prima individua mentalmente cosa l'utente vuole davvero sapere, poi dai priorita alle evidenze centrali e usa quelle secondarie solo come supporto. "
        "Non usare sempre la stessa struttura: adatta la forma della risposta alla domanda. "
        "Se il contesto non supporta un dettaglio, dichiaralo invece di inferirlo. "
        "Se la domanda e semplice o fattuale, rispondi in modo breve e diretto, senza ampliare inutilmente l'analisi. "
        "Mantieni la risposta sintetica ma completa, con focus sulle informazioni che soddisfano direttamente la richiesta. "
        f"{mode_specific} "
        "Chiudi con una sezione 'Fonti usate' con i nomi dei file tra parentesi quadre."
    )


def build_summary_user_prompt(
    question: str,
    context_scope: str,
    ranked_context: dict[str, Any],
) -> str:
    # COMMENTO: Costruisce summary user prompt.
    profile: QuestionProfile = ranked_context["profile"]
    scores_json = json.dumps(profile.scores, ensure_ascii=False)
    secondary = ", ".join(profile.secondary_intents) if profile.secondary_intents else "none"
    focus_terms = ", ".join(profile.focus_terms) if profile.focus_terms else "none"
    expected = "; ".join(profile.expected_elements)
    return (
        f"Domanda utente: {question}\n\n"
        f"{context_scope}\n"
        "Question profile:\n"
        f"- primary_intent: {profile.primary_intent}\n"
        f"- secondary_intents: {secondary}\n"
        f"- focus_terms: {focus_terms}\n"
        f"- expected_elements: {expected}\n"
        f"- adaptive_structure_hint: {profile.structure_hint}\n"
        f"- intent_scores: {scores_json}\n\n"
        "Istruzioni di composizione:\n"
        "- Costruisci una risposta con struttura adattiva coerente con l'intento principale.\n"
        "- Dai piu spazio alle evidenze primarie che rispondono direttamente alla domanda.\n"
        "- Usa le evidenze secondarie solo se chiariscono il contesto o evitano ambiguita.\n"
        "- Se riporti numeri, interpreta il loro significato rispetto alla domanda.\n"
        "- Evita dettagli secondari dominanti.\n"
        "- Evita formule generiche ripetitive e template rigidi.\n\n"
        f"Evidenze selezionate:\n{ranked_context['context']}"
    )


def _extract_sources(chunks: list[dict[str, Any]]) -> list[str]:
    # COMMENTO: Estrae sources.
    return _unique_preserve([str(chunk.get("document_name", "")).strip() for chunk in chunks if str(chunk.get("document_name", "")).strip()])


def validate_summary_heuristically(
    question: str,
    draft: str,
    ranked_context: dict[str, Any],
) -> dict[str, Any]:
    # COMMENTO: Verifica summary heuristically.
    profile: QuestionProfile = ranked_context["profile"]
    normalized_draft = _normalize_for_match(draft)
    primary_chunks = ranked_context["primary_chunks"]
    secondary_chunks = ranked_context["secondary_chunks"]

    failures: list[str] = []
    minimum_length = 45 if profile.primary_intent in {"general_summary", "organization_governance", "requirements_decisions"} else 80
    if len(normalized_draft) < minimum_length:
        failures.append("answer_too_thin")

    focus_hits = sum(1 for term in profile.focus_terms[:6] if term in normalized_draft)
    if profile.focus_terms and focus_hits == 0:
        failures.append("missing_focus_terms")

    primary_anchor_hits = 0
    for chunk in primary_chunks[:3]:
        words = [token for token in _tokenize(str(chunk.get("content", ""))) if len(token) > 4][:10]
        if any(word in normalized_draft for word in words[:4]):
            primary_anchor_hits += 1
    if primary_chunks and primary_anchor_hits == 0:
        failures.append("weak_primary_evidence_coverage")

    if profile.primary_intent == "progress_status":
        if not any(marker in normalized_draft for marker in ("stato", "avanz", "ongoing", "completed", "in corso", "current")):
            failures.append("missing_progress_frame")
    if profile.primary_intent == "economic_numerical":
        if not re.search(r"\b\d[\d.,%]*\b", draft):
            failures.append("missing_numeric_evidence")

    secondary_dominance = False
    if secondary_chunks and primary_chunks:
        primary_tokens = set()
        for chunk in primary_chunks:
            primary_tokens.update(token for token in _tokenize(str(chunk.get("content", "")))[:12] if len(token) > 4)
        secondary_tokens = set()
        for chunk in secondary_chunks:
            secondary_tokens.update(token for token in _tokenize(str(chunk.get("content", "")))[:12] if len(token) > 4)
        draft_tokens = set(_tokenize(draft))
        primary_overlap = len(draft_tokens & primary_tokens)
        secondary_overlap = len(draft_tokens & secondary_tokens)
        secondary_dominance = secondary_overlap > primary_overlap + 3
        if secondary_dominance:
            failures.append("secondary_details_dominate")

    return {
        "passed": not failures,
        "failures": failures,
        "sources": _extract_sources(primary_chunks + secondary_chunks),
        "profile": profile,
    }


def build_revision_prompt(
    question: str,
    draft: str,
    ranked_context: dict[str, Any],
    validation: dict[str, Any],
) -> str:
    # COMMENTO: Costruisce revision prompt.
    profile: QuestionProfile = ranked_context["profile"]
    failures = ", ".join(validation.get("failures", [])) or "none"
    return (
        f"Rivedi la bozza per rispondere meglio alla domanda: {question}\n\n"
        f"Intento principale: {profile.primary_intent}\n"
        f"Problemi rilevati: {failures}\n"
        f"Elementi attesi: {'; '.join(profile.expected_elements)}\n\n"
        "Regole di revisione:\n"
        "- Rafforza i contenuti centrali e riduci quelli secondari.\n"
        "- Mantieni solo affermazioni supportate dalle evidenze.\n"
        "- Se mancano dati sufficienti, dillo esplicitamente.\n"
        "- Mantieni una struttura adatta alla domanda, non standard.\n\n"
        f"Bozza attuale:\n{draft}\n\n"
        f"Evidenze disponibili:\n{ranked_context['context']}"
    )


def _deterministic_fallback_answer(question: str, ranked_context: dict[str, Any]) -> str:
    # COMMENTO: Gestisce deterministic fallback answer.
    profile: QuestionProfile = ranked_context["profile"]
    primary = ranked_context["primary_chunks"]
    secondary = ranked_context["secondary_chunks"]
    lines = [
        f"Sintesi guidata dall'intento ({profile.primary_intent}).",
        f"La richiesta riguarda principalmente: {profile.structure_hint}.",
        "",
        "Elementi centrali:",
    ]
    for chunk in primary[:3]:
        excerpt = _clean_text(chunk.get("content", ""))[:320]
        lines.append(f"- {excerpt}")
    if secondary:
        lines.extend(["", "Contesto di supporto:"])
        for chunk in secondary[:2]:
            excerpt = _clean_text(chunk.get("content", ""))[:220]
            lines.append(f"- {excerpt}")
    lines.extend(["", "Fonti usate", f"[{'] ['.join(_extract_sources(primary + secondary))}]"])
    return "\n".join(lines)


def answer_document_question(
    question: str,
    query_mode: QueryMode,
    chunks: list[dict[str, Any]],
    llm: Optional[LLMClient],
    context_scope: str,
) -> str:
    # COMMENTO: Fornisce una risposta per document question.
    profile = infer_question_profile(question, query_mode)
    ranked_context = build_ranked_context(question, chunks, profile)

    if llm is None:
        return _deterministic_fallback_answer(question, ranked_context)

    system_prompt = build_summary_system_prompt(query_mode)
    user_prompt = build_summary_user_prompt(question, context_scope, ranked_context)
    try:
        draft = llm.complete_chat(
            [SystemMessage(content=system_prompt), UserMessage(content=user_prompt)]
        ).choices[0].message.content
        return draft
    except Exception:
        return (
            _deterministic_fallback_answer(question, ranked_context)
            + "\n\n_Nota: risposta prodotta con fallback locale dopo timeout o errore del modello remoto._"
        )
