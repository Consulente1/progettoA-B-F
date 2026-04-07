from __future__ import annotations

import json
from typing import Any

from llm import LLMClient, SystemMessageT as SystemMessage, UserMessageT as UserMessage


def generate_survey_suggestions(
    questionnaire: dict[str, Any],
    focus_prompt: str = "",
    llm: LLMClient | None = None,
) -> dict[str, Any]:
    sections = questionnaire.get("sections") or []
    existing_questions = []
    for section in sections:
        for question in section.get("questions") or []:
            existing_questions.append(
                {
                    "id": question.get("id"),
                    "section_title": section.get("title"),
                    "prompt": question.get("prompt"),
                    "question_type": question.get("question_type"),
                }
            )
    heuristic = _heuristic_suggestions(questionnaire, focus_prompt=focus_prompt)
    if llm is None:
        return heuristic
    try:
        response = llm.complete_chat(
            [
                SystemMessage(
                    content=(
                        "Genera suggerimenti opzionali per estendere un questionario esistente senza sostituirlo. "
                        "Rispondi solo in JSON con chiavi: suggestions, emerging_topics, detected_gaps. "
                        "Ogni suggestion deve avere: suggested_question_id, source_question_id, section_title, prompt, rationale, theme, competence_signal, need_signal, optional."
                    )
                ),
                UserMessage(
                    content=json.dumps(
                        {
                            "title": questionnaire.get("title"),
                            "description": questionnaire.get("description"),
                            "focus_prompt": focus_prompt,
                            "questions": existing_questions[:40],
                        },
                        ensure_ascii=False,
                    )
                ),
            ]
        )
        content = str(response.choices[0].message.content or "").strip()
        parsed = json.loads(content)
        suggestions = parsed.get("suggestions") or []
        if not isinstance(suggestions, list) or not suggestions:
            return heuristic
        return {
            "suggestions": [
                {
                    "suggested_question_id": str(item.get("suggested_question_id") or f"ai_{index+1}"),
                    "source_question_id": str(item.get("source_question_id") or ""),
                    "section_title": str(item.get("section_title") or questionnaire.get("title") or "Approfondimenti AI"),
                    "prompt": str(item.get("prompt") or ""),
                    "rationale": str(item.get("rationale") or ""),
                    "theme": str(item.get("theme") or ""),
                    "competence_signal": str(item.get("competence_signal") or ""),
                    "need_signal": str(item.get("need_signal") or ""),
                    "optional": bool(item.get("optional", True)),
                    "generated_by": "llm",
                }
                for index, item in enumerate(suggestions)
                if str(item.get("prompt") or "").strip()
            ],
            "emerging_topics": [str(item) for item in (parsed.get("emerging_topics") or []) if str(item).strip()],
            "detected_gaps": [str(item) for item in (parsed.get("detected_gaps") or []) if str(item).strip()],
        }
    except Exception:
        return heuristic


def _heuristic_suggestions(questionnaire: dict[str, Any], focus_prompt: str = "") -> dict[str, Any]:
    suggestions: list[dict[str, Any]] = []
    emerging_topics: list[str] = []
    detected_gaps: list[str] = []
    lower_focus = str(focus_prompt or "").lower()
    for section in questionnaire.get("sections") or []:
        section_title = str(section.get("title") or "Sezione")
        questions = section.get("questions") or []
        prompts = [str(item.get("prompt") or "") for item in questions]
        joined = " ".join(prompts).lower()
        if "competen" not in joined:
            detected_gaps.append(f"Nella sezione '{section_title}' manca un passaggio esplicito sulle competenze.")
            suggestions.append(
                {
                    "suggested_question_id": f"ai_{len(suggestions)+1}",
                    "source_question_id": str(questions[0].get("id") or "") if questions else "",
                    "section_title": section_title,
                    "prompt": "Quali competenze specifiche ritieni già disponibili e quali vanno rafforzate per raggiungere questo obiettivo?",
                    "rationale": "Aiuta a trasformare risposte descrittive in segnali utilizzabili per matching, cluster e gap analysis.",
                    "theme": "competenze",
                    "competence_signal": "competenze dichiarate e competenze da sviluppare",
                    "need_signal": "gap di capacità",
                    "optional": True,
                    "generated_by": "heuristic",
                }
            )
            emerging_topics.append("competenze")
        if "bisogn" not in joined and "fabbisogn" not in joined:
            detected_gaps.append(f"Nella sezione '{section_title}' non emerge chiaramente il bisogno operativo o progettuale.")
            suggestions.append(
                {
                    "suggested_question_id": f"ai_{len(suggestions)+1}",
                    "source_question_id": str(questions[0].get("id") or "") if questions else "",
                    "section_title": section_title,
                    "prompt": "Quale bisogno concreto o criticità rende prioritario questo intervento nei prossimi 12 mesi?",
                    "rationale": "Rende più leggibile il legame tra intenzioni, urgenza e possibili priorità dell'Hub.",
                    "theme": "needs",
                    "competence_signal": "",
                    "need_signal": "priorità e urgenza del bisogno",
                    "optional": True,
                    "generated_by": "heuristic",
                }
            )
            emerging_topics.append("needs")
    if "coerenz" in lower_focus or "incoerenz" in lower_focus:
        suggestions.append(
            {
                "suggested_question_id": f"ai_{len(suggestions)+1}",
                "source_question_id": "",
                "section_title": questionnaire.get("title") or "Approfondimenti AI",
                "prompt": "Ci sono vincoli, dipendenze o condizioni che potrebbero rendere incoerenti le risposte fornite in altre sezioni?",
                "rationale": "Utile per far emergere incoerenze auto-dichiarate senza bloccare la compilazione.",
                "theme": "consistency",
                "competence_signal": "",
                "need_signal": "rischio di incoerenza",
                "optional": True,
                "generated_by": "heuristic",
            }
        )
        emerging_topics.append("consistency")
    return {
        "suggestions": suggestions[:8],
        "emerging_topics": sorted({item for item in emerging_topics if item}),
        "detected_gaps": detected_gaps[:6],
    }
