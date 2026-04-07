from __future__ import annotations

import argparse
import json
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any

import pandas as pd

from config import LOCAL_CACHE_DIR, LOCAL_DOCS_DIR, LOCAL_EXCEL_PATH
from local_knowledge import get_local_knowledge_base
from local_runtime import LocalFusionRuntime


TABLE_QUERIES = {
    "cluster_landscape": "SELECT * FROM cluster_landscape WHERE cluster_label = ? LIMIT 10",
    "cluster_subject_profiles": (
        "SELECT * FROM cluster_subject_profiles "
        "WHERE cluster_label = ? ORDER BY priority_count DESC, expected_result_count DESC LIMIT 20"
    ),
    "subject_cluster_interest": (
        "SELECT * FROM subject_cluster_interest "
        "WHERE cluster_label = ? ORDER BY interest_score DESC LIMIT 20"
    ),
    "subject_cluster_intent_ai": (
        "SELECT * FROM subject_cluster_intent_ai "
        "WHERE cluster_label = ? ORDER BY intent_score_ai DESC LIMIT 20"
    ),
    "subject_cluster_interest_final": (
        "SELECT * FROM subject_cluster_interest_final "
        "WHERE cluster_label = ? ORDER BY interest_score_final DESC LIMIT 20"
    ),
    "technology_cluster_bridge": "SELECT * FROM technology_cluster_bridge WHERE cluster_label = ? LIMIT 30",
}


def _json_default(value: Any) -> str:
    """Handle the json default logic for this module."""
    # COMMENTO: Gestisce json default.
    if isinstance(value, (datetime, pd.Timestamp)):
        return value.isoformat()
    return str(value)


def main() -> int:
    """Run the module entry point and return an exit code."""
    # COMMENTO: Gestisce main.
    parser = argparse.ArgumentParser(
        description="Esporta il bundle analitico per un cluster QA-FRT, pronto per confronto in ChatGPT o con il runtime locale."
    )
    parser.add_argument("--cluster", required=True, help="Label del cluster da esportare")
    parser.add_argument(
        "--out",
        default="reports",
        help="Directory di output. Default: reports",
    )
    parser.add_argument(
        "--objective",
        default="similarity",
        choices=["similarity", "collaboration", "competences", "competence_table", "interest", "overlap"],
        help="Obiettivo guidato da confrontare. Default: similarity",
    )
    parser.add_argument(
        "--with-answer",
        action="store_true",
        help="Genera anche la risposta del runtime guidato per confronto diretto.",
    )
    args = parser.parse_args()

    cluster_label = args.cluster.strip()
    out_dir = Path(args.out) / f"cluster_export_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
    out_dir.mkdir(parents=True, exist_ok=True)

    kb = get_local_knowledge_base(LOCAL_DOCS_DIR, LOCAL_EXCEL_PATH, LOCAL_CACHE_DIR)
    sqlite_path = kb._ensure_sqlite()

    exported: dict[str, Any] = {
        "cluster_label": cluster_label,
        "objective": args.objective,
        "tables": {},
    }

    with sqlite3.connect(sqlite_path) as conn:
        for table_name, query in TABLE_QUERIES.items():
            frame = pd.read_sql_query(query, conn, params=(cluster_label,))
            records = json.loads(frame.to_json(orient="records", force_ascii=False, date_format="iso"))
            exported["tables"][table_name] = {
                "row_count": len(frame),
                "columns": list(frame.columns),
                "records": records,
            }
            frame.to_csv(out_dir / f"{table_name}.csv", index=False, encoding="utf-8")

    runtime = LocalFusionRuntime()
    bundle_text = runtime._build_guided_bundle(cluster_label)
    (out_dir / "bundle.md").write_text(bundle_text, encoding="utf-8")

    prompt_payload = {
        "cluster_label": cluster_label,
        "objective_key": args.objective,
        "instruction": runtime.guided_objectives[args.objective]["instruction"],
        "bundle_markdown_file": "bundle.md",
        "tables_json_file": "bundle_tables.json",
    }
    (out_dir / "bundle_tables.json").write_text(
        json.dumps(exported, ensure_ascii=False, indent=2, default=_json_default),
        encoding="utf-8",
    )
    (out_dir / "prompt_payload.json").write_text(
        json.dumps(prompt_payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    compare_prompt = (
        f"Cluster: {cluster_label}\n"
        f"Obiettivo: {runtime.guided_objectives[args.objective]['title']}\n"
        f"Istruzione: {runtime.guided_objectives[args.objective]['instruction']}\n\n"
        "Usa esclusivamente i dati strutturati e il bundle allegati per produrre la tua analisi. "
        "Poi confrontala con la risposta del runtime locale, evidenziando convergenze, omissioni e differenze interpretative."
    )
    (out_dir / "compare_prompt.txt").write_text(compare_prompt, encoding="utf-8")

    if args.with_answer:
        answer = runtime.guided_answer(cluster_label, args.objective)
        (out_dir / "runtime_answer.md").write_text(answer, encoding="utf-8")

    print(f"Export completato in: {out_dir}")
    print("File principali:")
    print(f"- {out_dir / 'bundle_tables.json'}")
    print(f"- {out_dir / 'bundle.md'}")
    print(f"- {out_dir / 'compare_prompt.txt'}")
    if args.with_answer:
        print(f"- {out_dir / 'runtime_answer.md'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
