from __future__ import annotations

import csv
import io
import json
import re
import sqlite3
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd
from ocr_fallback import extract_pdf_text_with_ocr
from persistent_rag_index import PersistedChunk, PersistentRagIndex

try:
    from pypdf import PdfReader
except Exception:
    PdfReader = None


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _clean(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _tokens(value: Any) -> list[str]:
    return re.findall(r"[a-z0-9]{3,}", _clean(value).lower())


def _questionnaire_signals(sections: list[dict[str, Any]]) -> dict[str, list[str]]:
    competencies: list[str] = []
    needs: list[str] = []
    topics: list[str] = []
    for section in sections or []:
        section_title = _clean(section.get("title"))
        if section_title:
            topics.append(section_title)
        for question in section.get("questions") or []:
            prompt = _clean(question.get("prompt"))
            if not prompt:
                continue
            lowered = prompt.lower()
            if "competen" in lowered:
                competencies.append(prompt)
            if "bisogn" in lowered or "fabbisogn" in lowered or "critic" in lowered:
                needs.append(prompt)
    return {
        "topics": topics[:12],
        "competency_questions": competencies[:8],
        "need_questions": needs[:8],
    }


class QuestionnaireStore:
    def __init__(self, db_path: str = ".cache/user_questionnaires.db", storage_dir: str = "questionnaire_repository") -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.storage_dir = Path(storage_dir)
        self.storage_dir.mkdir(parents=True, exist_ok=True)
        self._search_index = PersistentRagIndex(cache_dir=str(self.db_path.parent))
        self._ensure_schema()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.db_path)
        connection.row_factory = sqlite3.Row
        return connection

    def _ensure_schema(self) -> None:
        with self._connect() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS questionnaires (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL,
                    description TEXT DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'draft',
                    allow_user_edit_submission INTEGER NOT NULL DEFAULT 1,
                    allow_multiple_submissions INTEGER NOT NULL DEFAULT 0,
                    max_user_submissions INTEGER NOT NULL DEFAULT 1,
                    max_completed_submission_edits INTEGER NOT NULL DEFAULT 0,
                    structure_json TEXT NOT NULL DEFAULT '{"sections":[]}',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS questionnaire_submissions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    questionnaire_id INTEGER NOT NULL,
                    user_id INTEGER NOT NULL,
                    status TEXT NOT NULL DEFAULT 'draft',
                    answers_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    completed_at TEXT DEFAULT '',
                    completed_edit_count INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS questionnaire_documents (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    questionnaire_id INTEGER NOT NULL,
                    submission_id INTEGER NOT NULL,
                    question_key TEXT NOT NULL,
                    user_id INTEGER NOT NULL,
                    file_name TEXT NOT NULL,
                    stored_name TEXT NOT NULL,
                    mime_type TEXT DEFAULT '',
                    size_bytes INTEGER NOT NULL DEFAULT 0,
                    enabled_for_hub_rag INTEGER NOT NULL DEFAULT 1,
                    enabled_for_competenze_rag INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS questionnaire_support_documents (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    questionnaire_id INTEGER NOT NULL,
                    file_name TEXT NOT NULL,
                    stored_name TEXT NOT NULL,
                    mime_type TEXT DEFAULT '',
                    size_bytes INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                );
                """
            )
            questionnaire_columns = {
                str(row["name"])
                for row in connection.execute("PRAGMA table_info(questionnaires)").fetchall()
            }
            if "allow_user_edit_submission" not in questionnaire_columns:
                connection.execute(
                    "ALTER TABLE questionnaires ADD COLUMN allow_user_edit_submission INTEGER NOT NULL DEFAULT 1"
                )
            if "allow_multiple_submissions" not in questionnaire_columns:
                connection.execute(
                    "ALTER TABLE questionnaires ADD COLUMN allow_multiple_submissions INTEGER NOT NULL DEFAULT 0"
                )
            if "max_user_submissions" not in questionnaire_columns:
                connection.execute(
                    "ALTER TABLE questionnaires ADD COLUMN max_user_submissions INTEGER NOT NULL DEFAULT 1"
                )
            if "max_completed_submission_edits" not in questionnaire_columns:
                connection.execute(
                    "ALTER TABLE questionnaires ADD COLUMN max_completed_submission_edits INTEGER NOT NULL DEFAULT 0"
                )
            submission_columns = {
                str(row["name"])
                for row in connection.execute("PRAGMA table_info(questionnaire_submissions)").fetchall()
            }
            if "completed_edit_count" not in submission_columns:
                connection.execute(
                    "ALTER TABLE questionnaire_submissions ADD COLUMN completed_edit_count INTEGER NOT NULL DEFAULT 0"
                )
            columns = {
                str(row["name"])
                for row in connection.execute("PRAGMA table_info(questionnaire_documents)").fetchall()
            }
            if "enabled_for_competenze_rag" not in columns:
                connection.execute(
                    "ALTER TABLE questionnaire_documents ADD COLUMN enabled_for_competenze_rag INTEGER NOT NULL DEFAULT 0"
                )
            submission_indexes = connection.execute("PRAGMA index_list(questionnaire_submissions)").fetchall()
            if any(int(index["unique"]) == 1 for index in submission_indexes):
                connection.executescript(
                    """
                    ALTER TABLE questionnaire_submissions RENAME TO questionnaire_submissions_legacy;
                    CREATE TABLE questionnaire_submissions (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        questionnaire_id INTEGER NOT NULL,
                        user_id INTEGER NOT NULL,
                        status TEXT NOT NULL DEFAULT 'draft',
                        answers_json TEXT NOT NULL DEFAULT '{}',
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL,
                        completed_at TEXT DEFAULT '',
                        completed_edit_count INTEGER NOT NULL DEFAULT 0
                    );
                    INSERT INTO questionnaire_submissions (id, questionnaire_id, user_id, status, answers_json, created_at, updated_at, completed_at, completed_edit_count)
                    SELECT id, questionnaire_id, user_id, status, answers_json, created_at, updated_at, completed_at, 0
                    FROM questionnaire_submissions_legacy;
                    DROP TABLE questionnaire_submissions_legacy;
                    """
                )
            connection.commit()

    def _file_path(self, user_id: int, stored_name: str) -> Path:
        folder = self.storage_dir / f"user_{int(user_id)}"
        folder.mkdir(parents=True, exist_ok=True)
        return folder / stored_name

    def _support_file_path(self, questionnaire_id: int, stored_name: str) -> Path:
        folder = self.storage_dir / "support_docs" / f"questionnaire_{int(questionnaire_id)}"
        folder.mkdir(parents=True, exist_ok=True)
        return folder / stored_name

    def list_questionnaires(self, requester_role: str = "hub", user_id: int | None = None) -> list[dict[str, Any]]:
        with self._connect() as connection:
            query = "SELECT * FROM questionnaires"
            if requester_role != "hub":
                query += " WHERE status = 'published'"
            query += " ORDER BY updated_at DESC"
            rows = connection.execute(query).fetchall()
            submissions = connection.execute(
                "SELECT questionnaire_id, status, updated_at, completed_at FROM questionnaire_submissions WHERE user_id = ? ORDER BY updated_at DESC, id DESC",
                (int(user_id or 0),),
            ).fetchall() if user_id is not None else []
        submission_map: dict[int, sqlite3.Row] = {}
        submission_counts: dict[int, int] = {}
        completed_counts: dict[int, int] = {}
        for row in submissions:
            submission_map.setdefault(int(row["questionnaire_id"]), row)
            questionnaire_key = int(row["questionnaire_id"])
            submission_counts[questionnaire_key] = submission_counts.get(questionnaire_key, 0) + 1
            if str(row["status"]) == "completed":
                completed_counts[questionnaire_key] = completed_counts.get(questionnaire_key, 0) + 1
        items = []
        for row in rows:
            raw_max_submissions = int(row["max_user_submissions"]) if row["max_user_submissions"] is not None else 1
            raw_max_edits = int(row["max_completed_submission_edits"]) if row["max_completed_submission_edits"] is not None else 0
            item = {
                "id": int(row["id"]),
                "title": str(row["title"]),
                "description": str(row["description"] or ""),
                "status": str(row["status"]),
                "allow_user_edit_submission": bool(row["allow_user_edit_submission"]),
                "allow_multiple_submissions": bool(row["allow_multiple_submissions"]),
                "max_user_submissions": raw_max_submissions,
                "max_completed_submission_edits": raw_max_edits,
                "created_at": str(row["created_at"]),
                "updated_at": str(row["updated_at"]),
            }
            submission = submission_map.get(item["id"])
            item["submission_status"] = str(submission["status"]) if submission is not None else "not_started"
            item["submission_updated_at"] = str(submission["updated_at"]) if submission is not None else ""
            item["completed_at"] = str(submission["completed_at"]) if submission is not None else ""
            item["user_submission_count"] = submission_counts.get(item["id"], 0)
            item["user_completed_submission_count"] = completed_counts.get(item["id"], 0)
            items.append(item)
        return items

    def get_questionnaire(self, questionnaire_id: int) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute("SELECT * FROM questionnaires WHERE id = ?", (int(questionnaire_id),)).fetchone()
        if row is None:
            return None
        structure = json.loads(str(row["structure_json"] or '{"sections":[]}'))
        return {
            "id": int(row["id"]),
            "title": str(row["title"]),
            "description": str(row["description"] or ""),
            "status": str(row["status"]),
            "allow_user_edit_submission": bool(row["allow_user_edit_submission"]),
            "allow_multiple_submissions": bool(row["allow_multiple_submissions"]),
            "max_user_submissions": int(row["max_user_submissions"]) if row["max_user_submissions"] is not None else 1,
            "max_completed_submission_edits": int(row["max_completed_submission_edits"]) if row["max_completed_submission_edits"] is not None else 0,
            "sections": structure.get("sections", []),
            "knowledge_profile": _questionnaire_signals(structure.get("sections", [])),
            "support_documents": self.list_support_documents(int(row["id"])),
            "created_at": str(row["created_at"]),
            "updated_at": str(row["updated_at"]),
        }

    def save_questionnaire(self, payload: dict[str, Any]) -> dict[str, Any]:
        questionnaire_id = int(payload.get("id") or 0)
        title = _clean(payload.get("title"))
        sections = payload.get("sections") or []
        if not title:
            raise ValueError("Titolo questionario obbligatorio.")
        if not sections:
            raise ValueError("Aggiungi almeno una sezione.")
        now = _utc_now()
        structure = json.dumps({"sections": sections}, ensure_ascii=True)
        with self._connect() as connection:
            if questionnaire_id:
                connection.execute(
                    "UPDATE questionnaires SET title = ?, description = ?, status = ?, allow_user_edit_submission = ?, allow_multiple_submissions = ?, max_user_submissions = ?, max_completed_submission_edits = ?, structure_json = ?, updated_at = ? WHERE id = ?",
                    (
                        title,
                        _clean(payload.get("description")),
                        "published" if payload.get("status") == "published" else "draft",
                        1 if int(payload.get("max_completed_submission_edits", 0) or 0) != 0 else 0,
                        1 if int(payload.get("max_user_submissions", 1) or 1) != 1 else 0,
                        int(payload.get("max_user_submissions", 1) or 1),
                        int(payload.get("max_completed_submission_edits", 0) or 0),
                        structure,
                        now,
                        questionnaire_id,
                    ),
                )
            else:
                connection.execute(
                    "INSERT INTO questionnaires (title, description, status, allow_user_edit_submission, allow_multiple_submissions, max_user_submissions, max_completed_submission_edits, structure_json, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        title,
                        _clean(payload.get("description")),
                        "published" if payload.get("status") == "published" else "draft",
                        1 if int(payload.get("max_completed_submission_edits", 0) or 0) != 0 else 0,
                        1 if int(payload.get("max_user_submissions", 1) or 1) != 1 else 0,
                        int(payload.get("max_user_submissions", 1) or 1),
                        int(payload.get("max_completed_submission_edits", 0) or 0),
                        structure,
                        now,
                        now,
                    ),
                )
                questionnaire_id = int(connection.execute("SELECT last_insert_rowid()").fetchone()[0])
            connection.commit()
        questionnaire = self.get_questionnaire(questionnaire_id)
        if questionnaire is None:
            raise RuntimeError("Salvataggio questionario fallito.")
        return questionnaire

    def set_status(self, questionnaire_id: int, status: str) -> dict[str, Any]:
        with self._connect() as connection:
            connection.execute("UPDATE questionnaires SET status = ?, updated_at = ? WHERE id = ?", ("published" if status == "published" else "draft", _utc_now(), int(questionnaire_id)))
            connection.commit()
        questionnaire = self.get_questionnaire(questionnaire_id)
        if questionnaire is None:
            raise ValueError("Questionario non trovato.")
        return questionnaire

    def delete_questionnaire(self, questionnaire_id: int) -> bool:
        with self._connect() as connection:
            docs = connection.execute("SELECT * FROM questionnaire_documents WHERE questionnaire_id = ?", (int(questionnaire_id),)).fetchall()
            for doc in docs:
                self._file_path(int(doc["user_id"]), str(doc["stored_name"])).unlink(missing_ok=True)
            support_docs = connection.execute("SELECT * FROM questionnaire_support_documents WHERE questionnaire_id = ?", (int(questionnaire_id),)).fetchall()
            for doc in support_docs:
                self._support_file_path(int(questionnaire_id), str(doc["stored_name"])).unlink(missing_ok=True)
            connection.execute("DELETE FROM questionnaire_documents WHERE questionnaire_id = ?", (int(questionnaire_id),))
            connection.execute("DELETE FROM questionnaire_support_documents WHERE questionnaire_id = ?", (int(questionnaire_id),))
            connection.execute("DELETE FROM questionnaire_submissions WHERE questionnaire_id = ?", (int(questionnaire_id),))
            deleted = connection.execute("DELETE FROM questionnaires WHERE id = ?", (int(questionnaire_id),)).rowcount > 0
            connection.commit()
        return deleted

    def list_support_documents(self, questionnaire_id: int) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM questionnaire_support_documents WHERE questionnaire_id = ? ORDER BY created_at DESC, id DESC",
                (int(questionnaire_id),),
            ).fetchall()
        return [
            {
                "id": int(row["id"]),
                "questionnaire_id": int(row["questionnaire_id"]),
                "file_name": str(row["file_name"]),
                "mime_type": str(row["mime_type"] or ""),
                "size_bytes": int(row["size_bytes"]),
                "size_kb": round(int(row["size_bytes"]) / 1024, 1),
                "created_at": str(row["created_at"]),
            }
            for row in rows
        ]

    def add_support_documents(self, questionnaire_id: int, uploaded_files: list[dict[str, Any]]) -> list[dict[str, Any]]:
        questionnaire = self.get_questionnaire(questionnaire_id)
        if questionnaire is None:
            raise ValueError("Questionario non trovato.")
        if not uploaded_files:
            raise ValueError("Seleziona almeno un documento di supporto.")
        now = _utc_now()
        with self._connect() as connection:
            for index, item in enumerate(uploaded_files, start=1):
                original_name = Path(str(item.get("file_name") or "support.bin")).name
                stored_name = f"{int(questionnaire_id)}_{int(datetime.now(timezone.utc).timestamp())}_{index}_{original_name}"
                self._support_file_path(questionnaire_id, stored_name).write_bytes(bytes(item.get("body") or b""))
                connection.execute(
                    "INSERT INTO questionnaire_support_documents (questionnaire_id, file_name, stored_name, mime_type, size_bytes, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                    (
                        int(questionnaire_id),
                        original_name,
                        stored_name,
                        str(item.get("mime_type") or ""),
                        int(item.get("size_bytes") or 0),
                        now,
                    ),
                )
            connection.commit()
        return self.list_support_documents(questionnaire_id)

    def delete_support_document(self, questionnaire_id: int, document_id: int) -> bool:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM questionnaire_support_documents WHERE questionnaire_id = ? AND id = ?",
                (int(questionnaire_id), int(document_id)),
            ).fetchone()
            if row is None:
                return False
            self._support_file_path(int(questionnaire_id), str(row["stored_name"])).unlink(missing_ok=True)
            deleted = connection.execute(
                "DELETE FROM questionnaire_support_documents WHERE questionnaire_id = ? AND id = ?",
                (int(questionnaire_id), int(document_id)),
            ).rowcount > 0
            connection.commit()
        return deleted

    def get_support_document_bytes(self, questionnaire_id: int, document_id: int) -> tuple[bytes, dict[str, Any]]:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM questionnaire_support_documents WHERE questionnaire_id = ? AND id = ?",
                (int(questionnaire_id), int(document_id)),
            ).fetchone()
        if row is None:
            raise ValueError("Documento di supporto non trovato.")
        target = self._support_file_path(int(questionnaire_id), str(row["stored_name"]))
        if not target.exists():
            raise ValueError("File di supporto non disponibile.")
        return target.read_bytes(), {"file_name": str(row["file_name"]), "mime_type": str(row["mime_type"] or "application/octet-stream")}

    def get_submission(self, questionnaire_id: int, user_id: int) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM questionnaire_submissions WHERE questionnaire_id = ? AND user_id = ? ORDER BY updated_at DESC, id DESC LIMIT 1",
                (int(questionnaire_id), int(user_id)),
            ).fetchone()
            docs = connection.execute(
                "SELECT * FROM questionnaire_documents WHERE questionnaire_id = ? AND user_id = ? AND submission_id = ? ORDER BY created_at ASC",
                (int(questionnaire_id), int(user_id), int(row["id"]) if row is not None else 0),
            ).fetchall() if row is not None else []
        if row is None:
            return None
        documents: dict[str, list[dict[str, Any]]] = {}
        for doc in docs:
            documents.setdefault(str(doc["question_key"]), []).append({"id": int(doc["id"]), "file_name": str(doc["file_name"]), "size_bytes": int(doc["size_bytes"]), "enabled_for_hub_rag": bool(doc["enabled_for_hub_rag"])})
        return {
            "id": int(row["id"]),
            "questionnaire_id": int(row["questionnaire_id"]),
            "user_id": int(row["user_id"]),
            "status": str(row["status"]),
            "answers": json.loads(str(row["answers_json"] or "{}")),
            "documents": documents,
            "actor_links": {
                "user_id": int(row["user_id"]),
                "questionnaire_id": int(row["questionnaire_id"]),
                "document_question_keys": list(documents.keys()),
            },
            "updated_at": str(row["updated_at"]),
            "completed_at": str(row["completed_at"] or ""),
            "completed_edit_count": int(row["completed_edit_count"] or 0),
        }

    def save_submission(self, questionnaire_id: int, user_id: int, status: str, answers: dict[str, Any], uploaded_files: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
        questionnaire = self.get_questionnaire(questionnaire_id)
        if questionnaire is None:
            raise ValueError("Questionario non trovato.")
        now = _utc_now()
        clean_status = "completed" if status == "completed" else "draft"
        max_submissions = int(questionnaire.get("max_user_submissions", 1) or 1)
        max_completed_edits = int(questionnaire.get("max_completed_submission_edits", 0) or 0)
        with self._connect() as connection:
            submission_rows = connection.execute(
                "SELECT * FROM questionnaire_submissions WHERE questionnaire_id = ? AND user_id = ? ORDER BY updated_at DESC, id DESC",
                (int(questionnaire_id), int(user_id)),
            ).fetchall()
            row = connection.execute(
                "SELECT * FROM questionnaire_submissions WHERE questionnaire_id = ? AND user_id = ? ORDER BY updated_at DESC, id DESC LIMIT 1",
                (int(questionnaire_id), int(user_id)),
            ).fetchone()
            create_new_submission = row is None
            if row is not None and str(row["status"]) == "completed":
                completed_submissions = sum(1 for item in submission_rows if str(item["status"]) == "completed")
                remaining_submissions = max_submissions < 0 or completed_submissions < max_submissions
                remaining_edits = max_completed_edits < 0 or int(row["completed_edit_count"] or 0) < max_completed_edits
                if remaining_submissions and clean_status == "draft":
                    create_new_submission = True
                elif clean_status == "draft" and not remaining_submissions:
                    raise ValueError("Hai raggiunto il numero massimo di risposte consentite per questo questionario.")
                elif remaining_edits:
                    create_new_submission = False
                else:
                    raise ValueError("Questo questionario non puo piu essere modificato e non accetta ulteriori risposte.")
            elif row is not None and str(row["status"]) == "draft":
                create_new_submission = False
            if create_new_submission:
                connection.execute("INSERT INTO questionnaire_submissions (questionnaire_id, user_id, status, answers_json, created_at, updated_at, completed_at, completed_edit_count) VALUES (?, ?, ?, ?, ?, ?, ?, 0)", (int(questionnaire_id), int(user_id), clean_status, json.dumps(answers, ensure_ascii=True), now, now, now if clean_status == "completed" else ""))
                submission_id = int(connection.execute("SELECT last_insert_rowid()").fetchone()[0])
            else:
                submission_id = int(row["id"])
                next_completed_edit_count = int(row["completed_edit_count"] or 0)
                if str(row["status"]) == "completed":
                    next_completed_edit_count += 1
                connection.execute("UPDATE questionnaire_submissions SET status = ?, answers_json = ?, updated_at = ?, completed_at = ?, completed_edit_count = ? WHERE id = ?", (clean_status, json.dumps(answers, ensure_ascii=True), now, now if clean_status == "completed" else str(row["completed_at"] or ""), next_completed_edit_count, submission_id))
            for question_key, file_items in uploaded_files.items():
                existing = connection.execute("SELECT * FROM questionnaire_documents WHERE submission_id = ? AND question_key = ?", (submission_id, str(question_key))).fetchall()
                for doc in existing:
                    self._file_path(int(doc["user_id"]), str(doc["stored_name"])).unlink(missing_ok=True)
                connection.execute("DELETE FROM questionnaire_documents WHERE submission_id = ? AND question_key = ?", (submission_id, str(question_key)))
                for index, item in enumerate(file_items, start=1):
                    stored_name = f"{submission_id}_{question_key}_{index}_{Path(item['file_name']).name}"
                    self._file_path(user_id, stored_name).write_bytes(item["body"])
                    connection.execute("INSERT INTO questionnaire_documents (questionnaire_id, submission_id, question_key, user_id, file_name, stored_name, mime_type, size_bytes, enabled_for_hub_rag, enabled_for_competenze_rag, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, 0, ?)", (int(questionnaire_id), submission_id, str(question_key), int(user_id), str(item["file_name"]), stored_name, str(item.get("mime_type") or ""), int(item.get("size_bytes") or 0), now))
            connection.commit()
        submission = self.get_submission(questionnaire_id, user_id)
        if submission is None:
            raise RuntimeError("Salvataggio risposte fallito.")
        return submission

    def list_library_documents(self) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT d.*, q.title AS questionnaire_title
                FROM questionnaire_documents d
                JOIN questionnaires q ON q.id = d.questionnaire_id
                ORDER BY d.created_at DESC
                """
            ).fetchall()
        return [
            {
                "id": int(row["id"]),
                "questionnaire_id": int(row["questionnaire_id"]),
                "question_key": str(row["question_key"]),
                "user_id": int(row["user_id"]),
                "file_name": str(row["file_name"]),
                "size_bytes": int(row["size_bytes"]),
                "size_kb": round(int(row["size_bytes"]) / 1024, 1),
                "mime_type": str(row["mime_type"] or ""),
                "enabled_for_rag": bool(row["enabled_for_hub_rag"]),
                "enabled_for_competenze_rag": bool(row["enabled_for_competenze_rag"]),
                "source_key": f"questionnaire::{int(row['id'])}",
                "questionnaire_title": str(row["questionnaire_title"] or ""),
                "created_at": str(row["created_at"]),
            }
            for row in rows
        ]

    def set_library_rag_enabled(self, document_id: int, enabled: bool) -> None:
        with self._connect() as connection:
            connection.execute("UPDATE questionnaire_documents SET enabled_for_hub_rag = ? WHERE id = ?", (1 if enabled else 0, int(document_id)))
            connection.commit()

    def set_competenze_rag_enabled(self, document_id: int, enabled: bool) -> None:
        with self._connect() as connection:
            connection.execute("UPDATE questionnaire_documents SET enabled_for_competenze_rag = ? WHERE id = ?", (1 if enabled else 0, int(document_id)))
            connection.commit()

    def get_document_bytes(self, document_id: int) -> tuple[bytes, dict[str, Any]]:
        with self._connect() as connection:
            row = connection.execute("SELECT * FROM questionnaire_documents WHERE id = ?", (int(document_id),)).fetchone()
        if row is None:
            raise ValueError("Documento questionario non trovato.")
        target = self._file_path(int(row["user_id"]), str(row["stored_name"]))
        if not target.exists():
            raise ValueError("File questionario non disponibile.")
        return target.read_bytes(), {"file_name": str(row["file_name"]), "mime_type": str(row["mime_type"] or "application/octet-stream")}

    def read_document_preview(self, document_id: int, max_chars: int = 3000) -> str:
        body, payload = self.get_document_bytes(document_id)
        suffix = Path(str(payload["file_name"])).suffix.lower()
        if suffix == ".pdf" and PdfReader is not None:
            try:
                reader = PdfReader(io.BytesIO(body))
                extracted = "\n".join((page.extract_text() or "") for page in reader.pages[:3]).strip()
                if extracted:
                    return extracted[:max_chars]
                ocr_text = extract_pdf_text_with_ocr(io.BytesIO(body))
                return ocr_text[:max_chars] or "Anteprima PDF non disponibile."
            except Exception:
                ocr_text = extract_pdf_text_with_ocr(io.BytesIO(body))
                return ocr_text[:max_chars] or "Anteprima PDF non disponibile."
        if suffix == ".txt":
            return body.decode("utf-8", errors="ignore")[:max_chars]
        if suffix == ".xlsx":
            try:
                return pd.read_excel(io.BytesIO(body)).head(20).fillna("").to_string(index=False)[:max_chars]
            except Exception:
                return "Anteprima XLSX non disponibile."
        return f"Documento questionario {payload['file_name']} caricato correttamente."

    def _build_search_signature(self, docs: list[dict[str, Any]], rag_profile: str = "library") -> str:
        # COMMENTO: Costruisce questionnaire search signature.
        enabled_key = "enabled_for_competenze_rag" if str(rag_profile or "").strip().lower() == "competenze" else "enabled_for_rag"
        return "|".join(
            f"{doc['id']}:{doc.get('created_at', '')}:{doc.get('size_bytes', 0)}:{doc.get(enabled_key)}"
            for doc in docs
        )

    def _ensure_search_index(self, docs: list[dict[str, Any]], rag_profile: str = "library") -> str:
        # COMMENTO: Garantisce questionnaire search index.
        signature = self._build_search_signature(docs, rag_profile=rag_profile)
        index_name = f"questionnaire_{str(rag_profile or 'library').strip().lower()}"
        if self._search_index.has_signature(index_name, signature):
            self._search_index.ensure_index(index_name=index_name, signature=signature, chunks=[])
            return signature
        self._search_index.ensure_index(
            index_name=index_name,
            signature=signature,
            chunks=[
                PersistedChunk(
                    chunk_id=str(doc["id"]),
                    content="\n".join([doc["file_name"], doc["questionnaire_title"], self.read_document_preview(int(doc["id"]), 2200)])[:2200],
                    document_name=str(doc["file_name"]),
                    source=str(doc["source_key"]),
                    metadata={
                        "document_id": int(doc["id"]),
                        "relative_path": str(doc["source_key"]),
                    },
                )
                for doc in docs
            ],
        )
        return signature

    def semantic_search(self, question: str, top_k: int = 6, document_ids: list[int] | None = None, rag_profile: str = "library") -> list[dict[str, Any]]:
        docs = self.list_library_documents()
        allowed = {int(item) for item in (document_ids or [])}
        if allowed:
            docs = [item for item in docs if int(item["id"]) in allowed]
        if not docs:
            return []
        signature = self._ensure_search_index(docs, rag_profile=rag_profile)
        terms = set(_tokens(question))
        hits = []
        doc_map = {int(doc["id"]): doc for doc in docs}
        persisted_hits = self._search_index.search(
            index_name=f"questionnaire_{str(rag_profile or 'library').strip().lower()}",
            signature=signature,
            query_text=question,
            top_k=max(top_k * 3, 18),
        )
        for vector_score, persisted in persisted_hits:
            doc = doc_map.get(int(persisted.metadata.get("document_id") or 0))
            if doc is None:
                continue
            enabled_key = "enabled_for_competenze_rag" if str(rag_profile or "").strip().lower() == "competenze" else "enabled_for_rag"
            if not bool(doc.get(enabled_key)):
                continue
            corpus = str(persisted.content or "")
            score = float(vector_score) + len(terms & set(_tokens(corpus)))
            if terms and score <= 0:
                continue
            hits.append({"document_name": doc["file_name"], "content": corpus[:2200], "content_kind": "text", "relative_path": doc["source_key"], "relevance_score": float(score or 0.1)})
        hits.sort(key=lambda item: float(item["relevance_score"]), reverse=True)
        return hits[: max(1, int(top_k))]

    def warm_search_index(self, rag_profile: str = "library") -> None:
        # COMMENTO: Precarica questionnaire search index.
        docs = self.list_library_documents()
        if not docs:
            return
        self._ensure_search_index(docs, rag_profile=rag_profile)

    def get_stats(self, questionnaire_id: int) -> dict[str, Any]:
        with self._connect() as connection:
            row = connection.execute("SELECT * FROM questionnaires WHERE id = ?", (int(questionnaire_id),)).fetchone()
            submissions = connection.execute("SELECT * FROM questionnaire_submissions WHERE questionnaire_id = ?", (int(questionnaire_id),)).fetchall()
        if row is None:
            raise ValueError("Questionario non trovato.")
        words = Counter()
        for submission in submissions:
            for value in json.loads(str(submission["answers_json"] or "{}")).values():
                if isinstance(value, str):
                    words.update(_tokens(value))
                elif isinstance(value, list):
                    words.update(_tokens(" ".join(str(item) for item in value)))
        return {"questionnaire_id": int(questionnaire_id), "title": str(row["title"]), "total_submissions": len(submissions), "completed_submissions": sum(1 for item in submissions if str(item["status"]) == "completed"), "draft_submissions": sum(1 for item in submissions if str(item["status"]) == "draft"), "top_keywords": [{"keyword": key, "count": value} for key, value in words.most_common(12)]}

    def export_responses_csv(self, questionnaire_id: int) -> str:
        questionnaire = self.get_questionnaire(questionnaire_id)
        if questionnaire is None:
            raise ValueError("Questionario non trovato.")
        questions = [question for section in questionnaire["sections"] for question in section.get("questions", [])]
        with self._connect() as connection:
            submissions = connection.execute("SELECT * FROM questionnaire_submissions WHERE questionnaire_id = ? ORDER BY updated_at DESC", (int(questionnaire_id),)).fetchall()
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow(["submission_id", "user_id", "status", "updated_at", *[str(question.get("prompt") or question.get("label") or question.get("id")) for question in questions]])
        for row in submissions:
            answers = json.loads(str(row["answers_json"] or "{}"))
            writer.writerow([int(row["id"]), int(row["user_id"]), str(row["status"]), str(row["updated_at"]), *[json.dumps(answers.get(str(question.get("id")), ""), ensure_ascii=False) if isinstance(answers.get(str(question.get("id"))), (list, dict)) else answers.get(str(question.get("id")), "") for question in questions]])
        return buffer.getvalue()
