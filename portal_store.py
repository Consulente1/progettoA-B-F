from __future__ import annotations

import hashlib
import io
import json
import re
import sqlite3
import textwrap
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd
from config import PORTAL_COMPLIANCE_VERSION
from ocr_fallback import extract_pdf_text_with_ocr
from persistent_rag_index import PersistedChunk, PersistentRagIndex
from portal_security import PortalSecurity
from knowledge_linking import build_actor_document_links, normalize_document_metadata

try:
    from pypdf import PdfReader
except Exception:
    PdfReader = None

OPEN_ACCESS_LICENSES = {
    "CC BY 4.0",
    "CC BY-SA 4.0",
    "CC BY-NC 4.0",
    "CC BY-NC-SA 4.0",
    "CC0 1.0",
    "Altro",
}

ACCESS_RIGHT_OPTIONS = {"open_access", "embargoed", "restricted"}


def _utc_now() -> str:
    # COMMENTO: Gestisce utc now.
    return datetime.now(timezone.utc).isoformat()


def _normalize_text(value: Any) -> str:
    # COMMENTO: Normalizza text.
    text = "" if value is None else str(value)
    text = text.replace("_x000D_", "\n").replace("\xa0", " ")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _tokenize(value: Any) -> list[str]:
    # COMMENTO: Suddivide in token.
    return re.findall(r"[a-z0-9]{2,}", _normalize_text(value).lower())


def _password_hash(password: str) -> str:
    # COMMENTO: Gestisce password hash.
    return hashlib.sha256(str(password or "").encode("utf-8")).hexdigest()


def _infer_file_family(file_name: str, mime_type: str = "") -> str:
    # COMMENTO: Inferisce la famiglia del file per filtri e gallery.
    extension = Path(str(file_name or "")).suffix.lower()
    clean_mime = str(mime_type or "").lower()
    if extension in {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"} or clean_mime.startswith("image/"):
        return "image"
    if extension in {".ppt", ".pptx"} or "presentation" in clean_mime:
        return "presentation"
    if extension in {".xlsx", ".xls", ".csv"} or "spreadsheet" in clean_mime or "excel" in clean_mime:
        return "spreadsheet"
    if extension in {".txt", ".md"} or clean_mime.startswith("text/"):
        return "text"
    if extension in {".pdf", ".doc", ".docx"} or "pdf" in clean_mime or "word" in clean_mime:
        return "document"
    return "other"


class PortalStore:
    def __init__(self, db_path: str = ".cache/user_portal.db", storage_dir: str = "portal_repository") -> None:
        # COMMENTO: Inizializza l'istanza.
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.cache_dir = self.db_path.parent  # Riusa la cartella cache del database per materializzazioni temporanee e audit locale.
        self.storage_dir = Path(storage_dir)
        self.storage_dir.mkdir(parents=True, exist_ok=True)
        self.security = PortalSecurity(cache_dir=self.db_path.parent)  # Centralizza audit, cifratura e password hashing in un helper condiviso.
        self._search_index = PersistentRagIndex(cache_dir=str(self.cache_dir))
        self._ensure_schema()
        self._ensure_hub_user()

    def _connect(self) -> sqlite3.Connection:
        # COMMENTO: Gestisce connect.
        connection = sqlite3.connect(self.db_path)
        connection.row_factory = sqlite3.Row
        return connection

    def _ensure_schema(self) -> None:
        # COMMENTO: Garantisce schema.
        with self._connect() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS portal_users (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    email TEXT NOT NULL UNIQUE,
                    password_hash TEXT NOT NULL,
                    organization TEXT DEFAULT '',
                    role TEXT NOT NULL DEFAULT 'user',
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS portal_documents (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    owner_user_id INTEGER NOT NULL,
                    title TEXT NOT NULL,
                    description TEXT DEFAULT '',
                    category TEXT DEFAULT 'Pubblicazione',
                    document_kind TEXT NOT NULL DEFAULT 'document',
                    bundle_key TEXT DEFAULT '',
                    bundle_name TEXT DEFAULT '',
                    visibility TEXT NOT NULL DEFAULT 'hub',
                    access_right TEXT NOT NULL DEFAULT 'restricted',
                    license_name TEXT DEFAULT '',
                    custom_license TEXT DEFAULT '',
                    rights_holder TEXT DEFAULT '',
                    embargo_until TEXT DEFAULT '',
                    rights_notes TEXT DEFAULT '',
                    public_share_confirmed INTEGER NOT NULL DEFAULT 0,
                    analysis_mode TEXT NOT NULL DEFAULT 'textual',
                    enabled_for_hub_rag INTEGER NOT NULL DEFAULT 1,
                    enabled_for_competenze_rag INTEGER NOT NULL DEFAULT 0,
                    visibility_level TEXT NOT NULL DEFAULT 'hub_only',
                    organization_actor TEXT DEFAULT '',
                    topic TEXT DEFAULT '',
                    keywords_json TEXT DEFAULT '[]',
                    competencies_json TEXT DEFAULT '[]',
                    needs_json TEXT DEFAULT '[]',
                    related_projects_json TEXT DEFAULT '[]',
                    contributors_json TEXT DEFAULT '[]',
                    related_document_ids_json TEXT DEFAULT '[]',
                    version_number INTEGER NOT NULL DEFAULT 1,
                    parent_document_id INTEGER,
                    origin_document_id INTEGER,
                    changelog TEXT DEFAULT '',
                    current_version INTEGER NOT NULL DEFAULT 1,
                    rights_declared INTEGER NOT NULL DEFAULT 0,
                    source_type TEXT DEFAULT 'uploaded_file',
                    file_name TEXT NOT NULL,
                    stored_name TEXT NOT NULL,
                    mime_type TEXT DEFAULT '',
                    size_bytes INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY(owner_user_id) REFERENCES portal_users(id)
                );

                CREATE TABLE IF NOT EXISTS portal_board_posts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    author_user_id INTEGER NOT NULL,
                    title TEXT NOT NULL,
                    body TEXT NOT NULL,
                    visibility TEXT NOT NULL DEFAULT 'public',
                    rights_confirmed INTEGER NOT NULL DEFAULT 0,
                    document_id INTEGER,
                    target_user_id INTEGER,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(author_user_id) REFERENCES portal_users(id),
                    FOREIGN KEY(document_id) REFERENCES portal_documents(id),
                    FOREIGN KEY(target_user_id) REFERENCES portal_users(id)
                );

                CREATE TABLE IF NOT EXISTS portal_board_comments (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    post_id INTEGER NOT NULL,
                    author_user_id INTEGER NOT NULL,
                    body TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(post_id) REFERENCES portal_board_posts(id),
                    FOREIGN KEY(author_user_id) REFERENCES portal_users(id)
                );

                CREATE TABLE IF NOT EXISTS portal_conversations (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL UNIQUE,
                    status TEXT NOT NULL DEFAULT 'open',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY(user_id) REFERENCES portal_users(id)
                );

                CREATE TABLE IF NOT EXISTS portal_messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    conversation_id INTEGER NOT NULL,
                    sender_user_id INTEGER NOT NULL,
                    sender_role TEXT NOT NULL,
                    body TEXT NOT NULL,
                    attachment_document_id INTEGER,
                    attachment_title TEXT DEFAULT '',
                    attachment_url TEXT DEFAULT '',
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(conversation_id) REFERENCES portal_conversations(id),
                    FOREIGN KEY(sender_user_id) REFERENCES portal_users(id),
                    FOREIGN KEY(attachment_document_id) REFERENCES portal_documents(id)
                );

                CREATE TABLE IF NOT EXISTS portal_message_attachments (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    message_id INTEGER NOT NULL,
                    attachment_kind TEXT NOT NULL DEFAULT 'upload',
                    portal_document_id INTEGER,
                    library_relative_path TEXT DEFAULT '',
                    file_name TEXT NOT NULL,
                    stored_name TEXT DEFAULT '',
                    mime_type TEXT DEFAULT '',
                    size_bytes INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(message_id) REFERENCES portal_messages(id),
                    FOREIGN KEY(portal_document_id) REFERENCES portal_documents(id)
                );

                CREATE TABLE IF NOT EXISTS portal_user_consents (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    consent_key TEXT NOT NULL,
                    consent_version TEXT NOT NULL,
                    accepted_at TEXT NOT NULL,
                    ip_address TEXT DEFAULT '',
                    user_agent TEXT DEFAULT '',
                    UNIQUE(user_id, consent_key),
                    FOREIGN KEY(user_id) REFERENCES portal_users(id)
                );
                """
            )
            columns = {
                str(row["name"])
                for row in connection.execute("PRAGMA table_info(portal_documents)").fetchall()
            }
            if "enabled_for_hub_rag" not in columns:
                connection.execute(
                    "ALTER TABLE portal_documents ADD COLUMN enabled_for_hub_rag INTEGER NOT NULL DEFAULT 1"
                )
            if "enabled_for_competenze_rag" not in columns:
                connection.execute(
                    "ALTER TABLE portal_documents ADD COLUMN enabled_for_competenze_rag INTEGER NOT NULL DEFAULT 0"
                )
            if "access_right" not in columns:
                connection.execute(
                    "ALTER TABLE portal_documents ADD COLUMN access_right TEXT NOT NULL DEFAULT 'restricted'"
                )
            if "license_name" not in columns:
                connection.execute(
                    "ALTER TABLE portal_documents ADD COLUMN license_name TEXT DEFAULT ''"
                )
            if "custom_license" not in columns:
                connection.execute(
                    "ALTER TABLE portal_documents ADD COLUMN custom_license TEXT DEFAULT ''"
                )
            if "rights_holder" not in columns:
                connection.execute(
                    "ALTER TABLE portal_documents ADD COLUMN rights_holder TEXT DEFAULT ''"
                )
            if "embargo_until" not in columns:
                connection.execute(
                    "ALTER TABLE portal_documents ADD COLUMN embargo_until TEXT DEFAULT ''"
                )
            if "rights_notes" not in columns:
                connection.execute(
                    "ALTER TABLE portal_documents ADD COLUMN rights_notes TEXT DEFAULT ''"
                )
            if "public_share_confirmed" not in columns:
                connection.execute(
                    "ALTER TABLE portal_documents ADD COLUMN public_share_confirmed INTEGER NOT NULL DEFAULT 0"
                )
            if "document_kind" not in columns:
                connection.execute(
                    "ALTER TABLE portal_documents ADD COLUMN document_kind TEXT NOT NULL DEFAULT 'document'"
                )
            if "bundle_key" not in columns:
                connection.execute(
                    "ALTER TABLE portal_documents ADD COLUMN bundle_key TEXT DEFAULT ''"
                )
            if "bundle_name" not in columns:
                connection.execute(
                    "ALTER TABLE portal_documents ADD COLUMN bundle_name TEXT DEFAULT ''"
                )
            if "visibility_level" not in columns:
                connection.execute("ALTER TABLE portal_documents ADD COLUMN visibility_level TEXT NOT NULL DEFAULT 'hub_only'")
            if "organization_actor" not in columns:
                connection.execute("ALTER TABLE portal_documents ADD COLUMN organization_actor TEXT DEFAULT ''")
            if "topic" not in columns:
                connection.execute("ALTER TABLE portal_documents ADD COLUMN topic TEXT DEFAULT ''")
            if "keywords_json" not in columns:
                connection.execute("ALTER TABLE portal_documents ADD COLUMN keywords_json TEXT DEFAULT '[]'")
            if "competencies_json" not in columns:
                connection.execute("ALTER TABLE portal_documents ADD COLUMN competencies_json TEXT DEFAULT '[]'")
            if "needs_json" not in columns:
                connection.execute("ALTER TABLE portal_documents ADD COLUMN needs_json TEXT DEFAULT '[]'")
            if "related_projects_json" not in columns:
                connection.execute("ALTER TABLE portal_documents ADD COLUMN related_projects_json TEXT DEFAULT '[]'")
            if "contributors_json" not in columns:
                connection.execute("ALTER TABLE portal_documents ADD COLUMN contributors_json TEXT DEFAULT '[]'")
            if "related_document_ids_json" not in columns:
                connection.execute("ALTER TABLE portal_documents ADD COLUMN related_document_ids_json TEXT DEFAULT '[]'")
            if "version_number" not in columns:
                connection.execute("ALTER TABLE portal_documents ADD COLUMN version_number INTEGER NOT NULL DEFAULT 1")
            if "parent_document_id" not in columns:
                connection.execute("ALTER TABLE portal_documents ADD COLUMN parent_document_id INTEGER")
            if "origin_document_id" not in columns:
                connection.execute("ALTER TABLE portal_documents ADD COLUMN origin_document_id INTEGER")
            if "changelog" not in columns:
                connection.execute("ALTER TABLE portal_documents ADD COLUMN changelog TEXT DEFAULT ''")
            if "current_version" not in columns:
                connection.execute("ALTER TABLE portal_documents ADD COLUMN current_version INTEGER NOT NULL DEFAULT 1")
            if "rights_declared" not in columns:
                connection.execute("ALTER TABLE portal_documents ADD COLUMN rights_declared INTEGER NOT NULL DEFAULT 0")
            if "source_type" not in columns:
                connection.execute("ALTER TABLE portal_documents ADD COLUMN source_type TEXT DEFAULT 'uploaded_file'")
            board_columns = {
                str(row["name"])
                for row in connection.execute("PRAGMA table_info(portal_board_posts)").fetchall()
            }
            if "rights_confirmed" not in board_columns:
                connection.execute(
                    "ALTER TABLE portal_board_posts ADD COLUMN rights_confirmed INTEGER NOT NULL DEFAULT 0"
                )
            connection.commit()

    @staticmethod
    def _normalize_access_right(value: str) -> str:
        clean_value = str(value or "restricted").strip().lower()
        if clean_value not in ACCESS_RIGHT_OPTIONS:
            return "restricted"
        return clean_value

    @staticmethod
    def _normalize_bool(value: Any) -> bool:
        return str(value or "").strip().lower() in {"1", "true", "yes", "on"}

    @staticmethod
    def _is_document_publicly_shareable(document: dict[str, Any]) -> bool:
        access_right = str(document.get("access_right") or "").strip().lower()
        license_name = str(document.get("license_name") or "").strip()
        custom_license = str(document.get("custom_license") or "").strip()
        rights_holder = str(document.get("rights_holder") or "").strip()
        return (
            str(document.get("visibility") or "").strip().lower() == "public"
            and access_right == "open_access"
            and bool(document.get("public_share_confirmed"))
            and bool(rights_holder)
            and bool(custom_license if license_name == "Altro" else license_name)
        )

    def _ensure_hub_user(self) -> None:
        # COMMENTO: Garantisce hub user.
        with self._connect() as connection:
            existing = connection.execute(
                "SELECT id FROM portal_users WHERE role = 'hub' ORDER BY id LIMIT 1"
            ).fetchone()
            if existing:
                return
            connection.execute(
                """
                INSERT INTO portal_users (name, email, password_hash, organization, role, created_at)
                VALUES (?, ?, ?, ?, 'hub', ?)
                """,
                ("Rome Technopole Hub", "hub@rome-technopole.local", self.security.hash_password("hub-local"), "Rome Technopole", _utc_now()),
            )
            connection.commit()

    def _row_to_user(self, row: sqlite3.Row | None) -> dict[str, Any] | None:
        # COMMENTO: Gestisce row to user.
        if row is None:
            return None
        return {
            "id": int(row["id"]),
            "name": str(row["name"]),
            "email": str(row["email"]),
            "organization": str(row["organization"] or ""),
            "role": str(row["role"]),
            "created_at": str(row["created_at"]),
        }

    def get_hub_user(self) -> dict[str, Any]:
        # COMMENTO: Restituisce hub user.
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM portal_users WHERE role = 'hub' ORDER BY id LIMIT 1"
            ).fetchone()
        hub = self._row_to_user(row)
        if hub is None:
            raise RuntimeError("Hub user not available")
        return hub

    def list_users(self, include_hub: bool = False) -> list[dict[str, Any]]:
        # COMMENTO: Elenca users.
        query = "SELECT * FROM portal_users"
        if not include_hub:
            query += " WHERE role <> 'hub'"
        query += " ORDER BY name COLLATE NOCASE"
        with self._connect() as connection:
            rows = connection.execute(query).fetchall()
        return [self._row_to_user(row) for row in rows if self._row_to_user(row) is not None]

    def get_user(self, user_id: int) -> dict[str, Any] | None:
        # COMMENTO: Restituisce user.
        with self._connect() as connection:
            row = connection.execute("SELECT * FROM portal_users WHERE id = ?", (int(user_id),)).fetchone()
        return self._row_to_user(row)

    def get_consent_status(self, user_id: int, consent_key: str = "portal_terms") -> dict[str, Any]:
        # COMMENTO: Restituisce consent status.
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM portal_user_consents WHERE user_id = ? AND consent_key = ?",
                (int(user_id), str(consent_key)),
            ).fetchone()
        return {
            "accepted": row is not None,
            "consent_key": str(consent_key),
            "consent_version": str(row["consent_version"]) if row is not None else "",
            "accepted_at": str(row["accepted_at"]) if row is not None else "",
        }

    def accept_consent(self, user_id: int, consent_key: str = "portal_terms", ip_address: str = "", user_agent: str = "") -> dict[str, Any]:
        # COMMENTO: Accetta consent.
        now = _utc_now()
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO portal_user_consents (user_id, consent_key, consent_version, accepted_at, ip_address, user_agent)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(user_id, consent_key) DO UPDATE SET
                    consent_version = excluded.consent_version,
                    accepted_at = excluded.accepted_at,
                    ip_address = excluded.ip_address,
                    user_agent = excluded.user_agent
                """,
                (int(user_id), str(consent_key), PORTAL_COMPLIANCE_VERSION, now, _normalize_text(ip_address), _normalize_text(user_agent)),
            )
            connection.commit()
        return self.get_consent_status(user_id=user_id, consent_key=consent_key)

    def audit_event(self, action: str, actor_user_id: int | None, actor_role: str, outcome: str = "success", subject_type: str = "", subject_id: str = "", ip_address: str = "", metadata: dict[str, Any] | None = None) -> None:
        # COMMENTO: Registra audit event.
        self.security.append_audit_event(
            action=action,
            actor_user_id=actor_user_id,
            actor_role=actor_role,
            outcome=outcome,
            subject_type=subject_type,
            subject_id=subject_id,
            ip_address=ip_address,
            metadata=metadata,
        )

    def export_audit_csv(self, actor_user_id: int | None = None, actor_role: str | None = None) -> str:
        # COMMENTO: Esporta audit csv.
        return self.security.export_audit_csv(actor_user_id=actor_user_id, actor_role=actor_role)

    def register_user(self, name: str, email: str, password: str, organization: str = "") -> dict[str, Any]:
        # COMMENTO: Gestisce register user.
        clean_email = _normalize_text(email).lower()
        clean_name = _normalize_text(name)
        if not clean_name or not clean_email or not password:
            raise ValueError("Nome, email e password sono obbligatori.")
        now = _utc_now()
        with self._connect() as connection:
            existing = connection.execute("SELECT id FROM portal_users WHERE email = ?", (clean_email,)).fetchone()
            if existing:
                raise ValueError("Email gia registrata.")
            connection.execute(
                """
                INSERT INTO portal_users (name, email, password_hash, organization, role, created_at)
                VALUES (?, ?, ?, ?, 'user', ?)
                """,
                (clean_name, clean_email, self.security.hash_password(password), _normalize_text(organization), now),
            )
            user_id = int(connection.execute("SELECT last_insert_rowid()").fetchone()[0])
            connection.commit()
        user = self.get_user(user_id)
        if user is None:
            raise RuntimeError("User registration failed")
        return user

    def login_user(self, email: str, password: str) -> dict[str, Any]:
        # COMMENTO: Gestisce login user.
        clean_email = _normalize_text(email).lower()
        with self._connect() as connection:
            row = connection.execute("SELECT * FROM portal_users WHERE email = ?", (clean_email,)).fetchone()
            if row is not None:
                valid, upgraded_hash = self.security.verify_password(str(row["password_hash"] or ""), password)  # Verifica Argon2 o legacy SHA-256 e propone upgrade trasparente.
                if valid and upgraded_hash:  # Se il login e valido ma l'hash va migrato, aggiorna subito lo storage server-side.
                    connection.execute("UPDATE portal_users SET password_hash = ? WHERE id = ?", (upgraded_hash, int(row["id"])))
                    connection.commit()
                if not valid:  # Se la password non e valida non deve esserci autenticazione.
                    row = None
        user = self._row_to_user(row)
        if user is None:
            raise ValueError("Credenziali non valide.")
        return user

    def _document_path(self, owner_user_id: int, stored_name: str) -> Path:
        # COMMENTO: Gestisce document path.
        folder = self.storage_dir / f"user_{int(owner_user_id)}"
        folder.mkdir(parents=True, exist_ok=True)
        return folder / stored_name

    def _message_attachment_path(self, stored_name: str) -> Path:
        # COMMENTO: Gestisce message attachment path.
        folder = self.storage_dir / "message_attachments"
        folder.mkdir(parents=True, exist_ok=True)
        return folder / stored_name

    def _base_document_query(self) -> str:
        # COMMENTO: Gestisce base document query.
        return textwrap.dedent(
            """
            SELECT
                d.*,
                u.name AS owner_name,
                u.organization AS owner_organization,
                u.role AS owner_role
            FROM portal_documents d
            JOIN portal_users u ON u.id = d.owner_user_id
            """
        )

    def _serialize_document(self, row: sqlite3.Row) -> dict[str, Any]:
        # COMMENTO: Serializza document.
        file_name = str(row["file_name"])
        mime_type = str(row["mime_type"] or "")
        bundle_key = str(row["bundle_key"] or "")
        metadata = normalize_document_metadata(
            {
                "organization_actor": row["organization_actor"],
                "topic": row["topic"],
                "keywords": json.loads(str(row["keywords_json"] or "[]")),
                "competencies": json.loads(str(row["competencies_json"] or "[]")),
                "needs": json.loads(str(row["needs_json"] or "[]")),
                "related_projects": json.loads(str(row["related_projects_json"] or "[]")),
                "contributors": json.loads(str(row["contributors_json"] or "[]")),
                "related_documents": json.loads(str(row["related_document_ids_json"] or "[]")),
                "visibility_level": row["visibility_level"],
                "rights_declared": bool(row["rights_declared"]),
                "source_type": row["source_type"],
                "version_number": row["version_number"],
                "parent_document_id": row["parent_document_id"],
                "origin_document_id": row["origin_document_id"],
                "changelog": row["changelog"],
                "current_version": bool(row["current_version"]),
            }
        )
        legacy_visibility = "public" if metadata["visibility_level"] in {"ecosystem_shared", "public_open_access"} else "hub"
        document = {
            "id": int(row["id"]),
            "owner_user_id": int(row["owner_user_id"]),
            "owner_name": str(row["owner_name"]),
            "owner_organization": str(row["owner_organization"] or ""),
            "owner_role": str(row["owner_role"]),
            "title": str(row["title"]),
            "description": self.security.decrypt_text(str(row["description"] or "")),  # Decifra trasparentemente la descrizione se salvata cifrata a riposo.
            "category": str(row["category"] or ""),
            "document_kind": str(row["document_kind"] or ("bundle_item" if bundle_key else "document")),
            "bundle_key": bundle_key,
            "bundle_name": str(row["bundle_name"] or ""),
            "is_bundle_item": bool(bundle_key),
            "visibility": legacy_visibility,
            "visibility_level": metadata["visibility_level"],
            "access_right": str(row["access_right"] or "restricted"),
            "license_name": str(row["license_name"] or ""),
            "custom_license": str(row["custom_license"] or ""),
            "rights_holder": str(row["rights_holder"] or ""),
            "embargo_until": str(row["embargo_until"] or ""),
            "rights_notes": self.security.decrypt_text(str(row["rights_notes"] or "")),  # Decifra trasparentemente le note di compliance se sono cifrate.
            "rights_declared": bool(metadata["rights_declared"]),
            "public_share_confirmed": bool(row["public_share_confirmed"]),
            "analysis_mode": str(row["analysis_mode"]),
            "enabled_for_rag": bool(row["enabled_for_hub_rag"]),
            "enabled_for_competenze_rag": bool(row["enabled_for_competenze_rag"]),
            "file_name": file_name,
            "mime_type": mime_type,
            "file_family": _infer_file_family(file_name, mime_type),
            "size_bytes": int(row["size_bytes"] or 0),
            "size_kb": round(int(row["size_bytes"] or 0) / 1024, 1),
            "created_at": str(row["created_at"]),
            "updated_at": str(row["updated_at"]),
            "source_key": f"portal::{int(row['id'])}",
            "metadata": metadata,
            "versioning": {
                "version_number": metadata["version_number"],
                "parent_document_id": metadata["parent_document_id"],
                "origin_document_id": metadata["origin_document_id"],
                "current_version": metadata["current_version"],
                "last_updated": str(row["updated_at"]),
                "changelog": metadata["changelog"],
            },
            "policy": {
                "visibility_level": metadata["visibility_level"],
                "access_right": str(row["access_right"] or "restricted"),
                "license_name": str(row["license_name"] or ""),
                "embargo_until": str(row["embargo_until"] or ""),
                "rights_declared": bool(metadata["rights_declared"]),
            },
        }
        document["knowledge_links"] = build_actor_document_links(document)
        return document

    def _visibility_clause(self, requester_user_id: int | None, requester_role: str) -> tuple[str, list[Any]]:
        # COMMENTO: Gestisce visibility clause.
        if requester_role == "hub":
            return "", []
        if requester_user_id:
            return " WHERE (d.owner_user_id = ? OR d.visibility_level IN ('ecosystem_shared', 'public_open_access'))", [int(requester_user_id)]
        return " WHERE d.visibility_level = 'public_open_access'", []

    def upload_document(
        self,
        owner_user_id: int,
        file_name: str,
        body: bytes,
        title: str,
        description: str = "",
        category: str = "Pubblicazione",
        visibility: str = "hub",
        access_right: str = "restricted",
        license_name: str = "",
        custom_license: str = "",
        rights_holder: str = "",
        embargo_until: str = "",
        rights_notes: str = "",
        public_share_confirmed: bool = False,
        analysis_mode: str = "textual",
        mime_type: str = "",
        document_kind: str = "document",
        bundle_key: str = "",
        bundle_name: str = "",
        visibility_level: str = "",
        organization_actor: str = "",
        topic: str = "",
        keywords: list[str] | None = None,
        competencies: list[str] | None = None,
        needs: list[str] | None = None,
        related_projects: list[str] | None = None,
        contributors: list[str] | None = None,
        related_document_ids: list[int] | None = None,
        version_number: int = 1,
        parent_document_id: int | None = None,
        origin_document_id: int | None = None,
        changelog: str = "",
        current_version: bool = True,
        rights_declared: bool = False,
        source_type: str = "uploaded_file",
    ) -> dict[str, Any]:
        # COMMENTO: Carica document.
        owner = self.get_user(owner_user_id)
        if owner is None:
            raise ValueError("Utente non valido.")
        clean_file_name = Path(str(file_name or "documento.bin")).name
        clean_title = _normalize_text(title) or clean_file_name
        clean_visibility = "public" if str(visibility or "").strip().lower() == "public" else "hub"
        clean_access_right = self._normalize_access_right(access_right)
        clean_license_name = _normalize_text(license_name)
        clean_custom_license = _normalize_text(custom_license)
        clean_rights_holder = _normalize_text(rights_holder)
        clean_embargo_until = _normalize_text(embargo_until)
        clean_rights_notes = _normalize_text(rights_notes)
        clean_public_share_confirmed = bool(public_share_confirmed)
        clean_mode = str(analysis_mode or "textual").strip().lower()
        clean_document_kind = "bundle_item" if str(document_kind or "").strip().lower() == "bundle_item" else "document"
        clean_bundle_key = _normalize_text(bundle_key)
        clean_bundle_name = _normalize_text(bundle_name)
        metadata = normalize_document_metadata(
            {
                "visibility_level": visibility_level or ("public_open_access" if clean_visibility == "public" else "hub_only"),
                "organization_actor": organization_actor or owner.get("organization"),
                "topic": topic or category,
                "keywords": keywords or [],
                "competencies": competencies or [],
                "needs": needs or [],
                "related_projects": related_projects or [],
                "contributors": contributors or [],
                "related_documents": related_document_ids or [],
                "version_number": version_number,
                "parent_document_id": parent_document_id,
                "origin_document_id": origin_document_id,
                "changelog": changelog,
                "current_version": current_version,
                "rights_declared": rights_declared or clean_public_share_confirmed,
                "source_type": source_type,
            }
        )
        if clean_mode not in {"textual", "numeric", "hybrid"}:
            clean_mode = "textual"
        if clean_document_kind == "bundle_item" and not clean_bundle_key:
            raise ValueError("Per un fascicolo e necessario un identificativo bundle valido.")
        if clean_license_name and clean_license_name not in OPEN_ACCESS_LICENSES:
            clean_license_name = "Altro" if clean_custom_license else ""
        if clean_visibility == "public":
            effective_license = clean_custom_license if clean_license_name == "Altro" else clean_license_name
            if clean_access_right != "open_access":
                raise ValueError("Per la visibilita pubblica il documento deve essere dichiarato in Open Access.")
            if not effective_license:
                raise ValueError("Per la visibilita pubblica indica una licenza open access.")
            if not clean_rights_holder:
                raise ValueError("Per la visibilita pubblica indica il titolare dei diritti.")
            if not clean_public_share_confirmed:
                raise ValueError("Conferma di avere i diritti necessari prima di pubblicare il documento.")
        now = _utc_now()
        stored_name = f"{int(datetime.now().timestamp() * 1000)}_{clean_file_name}"

        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO portal_documents (
                    owner_user_id, title, description, category, document_kind, bundle_key, bundle_name, visibility, access_right, license_name,
                    custom_license, rights_holder, embargo_until, rights_notes, public_share_confirmed,
                    analysis_mode, enabled_for_hub_rag, file_name, stored_name, mime_type, size_bytes, created_at, updated_at,
                    enabled_for_competenze_rag, visibility_level, organization_actor, topic, keywords_json, competencies_json, needs_json,
                    related_projects_json, contributors_json, related_document_ids_json, version_number, parent_document_id, origin_document_id,
                    changelog, current_version, rights_declared, source_type
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    int(owner_user_id),
                    clean_title,
                    self.security.encrypt_text(_normalize_text(description)),  # Protegge a riposo la descrizione applicativa se la chiave e disponibile.
                    _normalize_text(category) or "Pubblicazione",
                    clean_document_kind,
                    clean_bundle_key,
                    clean_bundle_name,
                    clean_visibility,
                    clean_access_right,
                    clean_license_name,
                    clean_custom_license,
                    clean_rights_holder,
                    clean_embargo_until,
                    self.security.encrypt_text(clean_rights_notes),  # Protegge a riposo le note diritti, che possono contenere informazioni sensibili.
                    1 if clean_public_share_confirmed else 0,
                    clean_mode,
                    1,
                    clean_file_name,
                    stored_name,
                    _normalize_text(mime_type),
                    int(len(body)),
                    now,
                    now,
                    0,
                    metadata["visibility_level"],
                    metadata["organization_actor"],
                    metadata["topic"],
                    json.dumps(metadata["keywords"], ensure_ascii=True),
                    json.dumps(metadata["competencies"], ensure_ascii=True),
                    json.dumps(metadata["needs"], ensure_ascii=True),
                    json.dumps(metadata["related_projects"], ensure_ascii=True),
                    json.dumps(metadata["contributors"], ensure_ascii=True),
                    json.dumps(metadata["related_documents"], ensure_ascii=True),
                    int(metadata["version_number"]),
                    metadata["parent_document_id"],
                    metadata["origin_document_id"],
                    metadata["changelog"],
                    1 if metadata["current_version"] else 0,
                    1 if metadata["rights_declared"] else 0,
                    metadata["source_type"],
                ),
            )
            document_id = int(connection.execute("SELECT last_insert_rowid()").fetchone()[0])
            connection.commit()

        target = self._document_path(owner_user_id, stored_name)
        target.write_bytes(self.security.encrypt_bytes(body))  # Cifra il file a riposo lato applicazione quando la chiave e configurata.
        document = self.get_document(document_id, requester_user_id=owner_user_id, requester_role=owner["role"])
        if document is None:
            raise RuntimeError("Document upload failed")
        return document

    def list_documents(self, requester_user_id: int | None = None, requester_role: str = "user") -> list[dict[str, Any]]:
        # COMMENTO: Elenca documents.
        clause, params = self._visibility_clause(requester_user_id, requester_role)
        query = self._base_document_query() + clause + " ORDER BY d.created_at DESC"
        with self._connect() as connection:
            rows = connection.execute(query, params).fetchall()
        return [self._serialize_document(row) for row in rows]

    def list_owner_documents(self, owner_user_id: int) -> list[dict[str, Any]]:
        # COMMENTO: Elenca owner documents.
        query = self._base_document_query() + " WHERE d.owner_user_id = ? ORDER BY d.created_at DESC"
        with self._connect() as connection:
            rows = connection.execute(query, (int(owner_user_id),)).fetchall()
        return [self._serialize_document(row) for row in rows]

    def get_document(
        self,
        document_id: int,
        requester_user_id: int | None = None,
        requester_role: str = "user",
    ) -> dict[str, Any] | None:
        # COMMENTO: Restituisce document.
        query = self._base_document_query() + " WHERE d.id = ?"
        with self._connect() as connection:
            row = connection.execute(query, (int(document_id),)).fetchone()
        if row is None:
            return None
        payload = self._serialize_document(row)
        if requester_role == "hub":
            return payload
        if requester_user_id and int(payload["owner_user_id"]) == int(requester_user_id):
            return payload
        if payload["visibility_level"] in {"ecosystem_shared", "public_open_access"}:
            return payload
        return None

    def _stored_name_for(self, document_id: int) -> str:
        # COMMENTO: Gestisce stored name for.
        with self._connect() as connection:
            row = connection.execute(
                "SELECT stored_name FROM portal_documents WHERE id = ?",
                (int(document_id),),
            ).fetchone()
        return str(row["stored_name"]) if row else ""

    def delete_document(self, document_id: int, requester_user_id: int, requester_role: str) -> bool:
        # COMMENTO: Elimina document.
        document = self.get_document(document_id, requester_user_id=requester_user_id, requester_role="hub")
        if document is None:
            return False
        if requester_role != "hub" and int(document["owner_user_id"]) != int(requester_user_id):
            return False
        target = self._document_path(document["owner_user_id"], self._stored_name_for(document_id))
        with self._connect() as connection:
            connection.execute("DELETE FROM portal_documents WHERE id = ?", (int(document_id),))
            connection.execute("UPDATE portal_board_posts SET document_id = NULL WHERE document_id = ?", (int(document_id),))
            connection.execute(
                "UPDATE portal_messages SET attachment_document_id = NULL WHERE attachment_document_id = ?",
                (int(document_id),),
            )
            connection.commit()
        if target.exists():
            target.unlink()
        materialized_target = self.cache_dir / "portal_materialized" / f"{document_id}_{document['file_name']}"  # Individua l'eventuale copia locale decifrata usata dai flussi legacy.
        if materialized_target.exists():  # Verifica se esiste una materializzazione temporanea da rimuovere.
            materialized_target.unlink()  # Elimina anche la copia decifrata per ridurre residui sensibili su disco.
        return True

    def get_document_file(self, document_id: int) -> tuple[Path, dict[str, Any]]:
        # COMMENTO: Restituisce document file.
        with self._connect() as connection:
            row = connection.execute(self._base_document_query() + " WHERE d.id = ?", (int(document_id),)).fetchone()
        if row is None:
            raise FileNotFoundError("Documento non trovato.")
        document = self._serialize_document(row)
        target = self._document_path(document["owner_user_id"], str(row["stored_name"]))
        if not target.exists():
            raise FileNotFoundError("File documento non trovato.")
        encrypted_payload = target.read_bytes()  # Legge il contenuto reale dal repository locale per capire se il file e cifrato.
        if encrypted_payload.startswith(b"FRTENC1:"):  # Se il file e cifrato a riposo crea una copia temporanea decifrata solo per il processo locale.
            materialized_dir = self.cache_dir / "portal_materialized"  # Usa una cartella locale di cache fuori dal repository condiviso.
            materialized_dir.mkdir(parents=True, exist_ok=True)  # Garantisce l'esistenza della cartella temporanea.
            materialized_path = materialized_dir / f"{document_id}_{document['file_name']}"  # Costruisce un nome stabile per la copia decifrata.
            materialized_path.write_bytes(self.security.decrypt_bytes(encrypted_payload))  # Scrive la versione decifrata solo nell'area temporanea locale.
            return materialized_path, document  # Restituisce il path materiale compatibile con i flussi legacy che leggono da file.
        return target, document  # Se il file non e cifrato mantiene il comportamento precedente.

    def get_document_bytes(self, document_id: int) -> tuple[bytes, dict[str, Any]]:
        # COMMENTO: Restituisce document bytes.
        target, document = self.get_document_file(document_id)
        encrypted_payload = target.read_bytes()  # Legge i byte dallo storage locale cosi come sono conservati a riposo.
        decrypted_payload = self.security.decrypt_bytes(encrypted_payload)  # Decifra il payload solo se e stato salvato nel formato protetto.
        return decrypted_payload, document

    def read_document_preview(self, document_id: int, max_chars: int = 3000) -> str:
        # COMMENTO: Legge document preview.
        payload_bytes, document = self.get_document_bytes(document_id)
        suffix = Path(str(document.get("file_name") or "")).suffix.lower()
        if suffix == ".pdf" and PdfReader is not None:
            try:
                reader = PdfReader(io.BytesIO(payload_bytes))
                text = "\n".join((page.extract_text() or "") for page in reader.pages[:3])
                normalized = _normalize_text(text)
                if normalized:
                    return normalized[:max_chars]
                ocr_text = _normalize_text(extract_pdf_text_with_ocr(io.BytesIO(payload_bytes)))
                return ocr_text[:max_chars] or "Anteprima PDF non disponibile."
            except Exception:
                ocr_text = _normalize_text(extract_pdf_text_with_ocr(io.BytesIO(payload_bytes)))
                return ocr_text[:max_chars] or "Anteprima PDF non disponibile."
        if suffix == ".txt":
            try:
                return _normalize_text(payload_bytes.decode("utf-8", errors="ignore"))[:max_chars]
            except Exception:
                return "Anteprima testo non disponibile."
        if suffix == ".xlsx":
            try:
                frame = pd.read_excel(io.BytesIO(payload_bytes)).head(20).fillna("")
                return frame.to_string(index=False)[:max_chars]
            except Exception:
                return "Anteprima XLSX non disponibile."
        if suffix in {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"}:
            return f"Immagine {document['file_name']} caricata correttamente."
        if suffix in {".ppt", ".pptx"}:
            return f"Presentazione {document['file_name']} caricata correttamente."
        return f"Documento {document['file_name']} caricato correttamente."

    def list_hub_sources(self) -> list[dict[str, Any]]:
        # COMMENTO: Elenca hub sources.
        return self.list_documents(requester_role="hub")

    def set_hub_rag_enabled(self, document_id: int, enabled: bool) -> None:
        # COMMENTO: Imposta hub rag enabled.
        with self._connect() as connection:
            connection.execute(
                "UPDATE portal_documents SET enabled_for_hub_rag = ?, updated_at = ? WHERE id = ?",
                (1 if enabled else 0, _utc_now(), int(document_id)),
            )
            connection.commit()

    def set_competenze_rag_enabled(self, document_id: int, enabled: bool) -> None:
        # COMMENTO: Imposta competenze rag enabled.
        with self._connect() as connection:
            connection.execute(
                "UPDATE portal_documents SET enabled_for_competenze_rag = ?, updated_at = ? WHERE id = ?",
                (1 if enabled else 0, _utc_now(), int(document_id)),
            )
            connection.commit()

    def _document_to_search_text(self, document: dict[str, Any]) -> str:
        # COMMENTO: Gestisce document to search text.
        preview = self.read_document_preview(document["id"], max_chars=5000)
        return "\n".join(
            [
                document["title"],
                document["description"],
                document["category"],
                document["file_name"],
                preview,
            ]
        )

    def _build_search_signature(self, docs: list[dict[str, Any]], rag_profile: str = "library") -> str:
        # COMMENTO: Costruisce search signature.
        enabled_key = "enabled_for_competenze_rag" if str(rag_profile or "").strip().lower() == "competenze" else "enabled_for_rag"
        parts = []
        for doc in docs:
            parts.append(
                f"{doc['id']}:{doc.get('updated_at', '')}:{doc.get('size_bytes', 0)}:{doc.get(enabled_key)}:{doc.get('analysis_mode', 'textual')}"
            )
        return "|".join(parts)

    def _ensure_search_index(self, docs: list[dict[str, Any]], rag_profile: str = "library") -> str:
        # COMMENTO: Garantisce search index.
        signature = self._build_search_signature(docs, rag_profile=rag_profile)
        index_name = f"portal_{str(rag_profile or 'library').strip().lower()}"
        if self._search_index.has_signature(index_name, signature):
            self._search_index.ensure_index(index_name=index_name, signature=signature, chunks=[])
            return signature
        self._search_index.ensure_index(
            index_name=index_name,
            signature=signature,
            chunks=[
                PersistedChunk(
                    chunk_id=str(doc["id"]),
                    content=self._document_to_search_text(doc)[:5000],
                    document_name=str(doc["title"]),
                    source=str(doc["source_key"]),
                    metadata={
                        "document_id": int(doc["id"]),
                        "relative_path": str(doc["source_key"]),
                        "analysis_mode": str(doc.get("analysis_mode") or "textual"),
                    },
                )
                for doc in docs
            ],
        )
        return signature

    def semantic_search(
        self,
        question: str,
        top_k: int = 6,
        analysis_mode: str = "hybrid",
        document_id: int | None = None,
        document_ids: list[int] | None = None,
        rag_profile: str = "library",
    ) -> list[dict[str, Any]]:
        # COMMENTO: Esegue una ricerca semantica su search.
        docs = self.list_hub_sources()
        selected_document_ids = {int(item) for item in (document_ids or [])}
        if selected_document_ids:
            docs = [item for item in docs if int(item["id"]) in selected_document_ids]
        elif document_id is not None:
            docs = [item for item in docs if int(item["id"]) == int(document_id)]
        if not docs:
            return []
        signature = self._ensure_search_index(docs, rag_profile=rag_profile)
        question_tokens = set(_tokenize(question))
        hits: list[dict[str, Any]] = []
        doc_map = {int(doc["id"]): doc for doc in docs}
        persisted_hits = self._search_index.search(
            index_name=f"portal_{str(rag_profile or 'library').strip().lower()}",
            signature=signature,
            query_text=question,
            top_k=max(top_k * 3, 18),
            predicate=lambda item: (
                analysis_mode == "hybrid"
                or str(item.metadata.get("analysis_mode") or "textual") in {analysis_mode, "hybrid"}
            ),
        )
        for vector_score, persisted in persisted_hits:
            doc = doc_map.get(int(persisted.metadata.get("document_id") or 0))
            if doc is None:
                continue
            enabled_key = "enabled_for_competenze_rag" if str(rag_profile or "").strip().lower() == "competenze" else "enabled_for_rag"
            if not bool(doc.get(enabled_key)):
                continue
            if analysis_mode != "hybrid" and str(doc.get("analysis_mode") or "textual") not in {analysis_mode, "hybrid"}:
                continue
            corpus = str(persisted.content or "")
            corpus_tokens = set(_tokenize(corpus))
            overlap = len(question_tokens & corpus_tokens)
            score = float(vector_score) + (overlap / max(1, len(question_tokens)) if question_tokens else 0.0)
            if score <= 0:
                continue
            hits.append(
                {
                    "document_name": doc["title"],
                    "content": corpus[:2200],
                    "content_kind": "numeric" if doc.get("analysis_mode") == "numeric" else "text",
                    "document_id": doc["id"],
                    "relative_path": doc["source_key"],
                    "relevance_score": score,
                }
            )
        hits.sort(key=lambda item: float(item.get("relevance_score", 0.0)), reverse=True)
        return hits[: max(1, int(top_k))]

    def warm_search_index(self, rag_profile: str = "library") -> None:
        # COMMENTO: Precarica portal search index.
        docs = self.list_hub_sources()
        if not docs:
            return
        self._ensure_search_index(docs, rag_profile=rag_profile)

    def build_bundle_zip(self, bundle_key: str) -> tuple[bytes, str]:
        # COMMENTO: Costruisce uno ZIP in memoria con tutti i file del fascicolo richiesto.
        clean_bundle_key = _normalize_text(bundle_key)
        # COMMENTO: Valida la presenza dell'identificativo fascicolo.
        if not clean_bundle_key:
            raise ValueError("Identificativo fascicolo non valido.")
        # COMMENTO: Recupera i documenti appartenenti al fascicolo.
        docs = [item for item in self.list_hub_sources() if str(item.get("bundle_key") or "") == clean_bundle_key]
        # COMMENTO: Se non esistono file associati, interrompe.
        if not docs:
            raise ValueError("Fascicolo non trovato.")
        # COMMENTO: Usa il nome fascicolo del primo file come base del nome archivio.
        bundle_name = _normalize_text(docs[0].get("bundle_name") or "fascicolo") or "fascicolo"
        # COMMENTO: Alloca il buffer in memoria per lo ZIP.
        zip_buffer = io.BytesIO()
        # COMMENTO: Scrive tutti i documenti nello ZIP senza passare da file temporanei.
        with zipfile.ZipFile(zip_buffer, mode="w", compression=zipfile.ZIP_DEFLATED) as archive:
            for doc in docs:
                # COMMENTO: Legge e decifra i byte del documento corrente.
                payload_bytes, payload = self.get_document_bytes(int(doc["id"]))
                # COMMENTO: Usa il nome file originale come entry dello ZIP.
                archive.writestr(str(payload.get("file_name") or f"document_{doc['id']}"), payload_bytes)
        # COMMENTO: Restituisce i byte dello ZIP e un nome file coerente.
        return zip_buffer.getvalue(), f"{bundle_name}.zip"

    def create_board_post(
        self,
        author_user_id: int,
        title: str,
        body: str,
        visibility: str = "public",
        rights_confirmed: bool = False,
        document_id: int | None = None,
        target_user_id: int | None = None,
    ) -> dict[str, Any]:
        # COMMENTO: Crea board post.
        author = self.get_user(author_user_id)
        if author is None:
            raise ValueError("Autore non valido.")
        clean_visibility = str(visibility or "public").strip().lower()
        if clean_visibility not in {"public", "hub", "private"}:
            clean_visibility = "public"
        clean_rights_confirmed = bool(rights_confirmed)
        linked_document: dict[str, Any] | None = None
        if document_id:
            linked_document = self.get_document(int(document_id), requester_user_id=author_user_id, requester_role=author["role"])
            if linked_document is None:
                raise ValueError("Documento allegato non disponibile.")
        if clean_visibility == "public":
            if not clean_rights_confirmed:
                raise ValueError("Conferma i diritti di condivisione prima di pubblicare in bacheca.")
            if linked_document is not None and not self._is_document_publicly_shareable(linked_document):
                raise ValueError("Il documento allegato non e configurato per la condivisione open access pubblica.")
        now = _utc_now()
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO portal_board_posts (
                    author_user_id, title, body, visibility, rights_confirmed, document_id, target_user_id, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    int(author_user_id),
                    _normalize_text(title) or "Contributo",
                    _normalize_text(body),
                    clean_visibility,
                    1 if clean_rights_confirmed else 0,
                    int(document_id) if document_id else None,
                    int(target_user_id) if target_user_id else None,
                    now,
                ),
            )
            post_id = int(connection.execute("SELECT last_insert_rowid()").fetchone()[0])
            connection.commit()
        posts = self.get_board_posts(requester_user_id=author_user_id, requester_role=author["role"])
        return next((item for item in posts if int(item["id"]) == post_id), {})

    def get_board_posts(self, requester_user_id: int | None = None, requester_role: str = "user") -> list[dict[str, Any]]:
        # COMMENTO: Restituisce board posts.
        query = textwrap.dedent(
            """
            SELECT
                p.*,
                u.name AS author_name,
                u.organization AS author_organization,
                u.role AS author_role,
                d.title AS document_title,
                d.file_name AS document_file_name
            FROM portal_board_posts p
            JOIN portal_users u ON u.id = p.author_user_id
            LEFT JOIN portal_documents d ON d.id = p.document_id
            """
        )
        params: list[Any] = []
        if requester_role == "hub":
            query += " ORDER BY p.created_at DESC"
        elif requester_user_id:
            query += (
                " WHERE p.visibility = 'public' OR p.author_user_id = ? OR p.target_user_id = ?"
                " ORDER BY p.created_at DESC"
            )
            params.extend([int(requester_user_id), int(requester_user_id)])
        else:
            query += " WHERE p.visibility = 'public' ORDER BY p.created_at DESC"

        with self._connect() as connection:
            posts = connection.execute(query, params).fetchall()
            comments = connection.execute(
                """
                SELECT c.*, u.name AS author_name
                FROM portal_board_comments c
                JOIN portal_users u ON u.id = c.author_user_id
                ORDER BY c.created_at ASC
                """
            ).fetchall()

        comments_by_post: dict[int, list[dict[str, Any]]] = {}
        for row in comments:
            comments_by_post.setdefault(int(row["post_id"]), []).append(
                {
                    "id": int(row["id"]),
                    "author_user_id": int(row["author_user_id"]),
                    "author_name": str(row["author_name"]),
                    "body": str(row["body"]),
                    "created_at": str(row["created_at"]),
                }
            )

        payload: list[dict[str, Any]] = []
        for row in posts:
            payload.append(
                {
                    "id": int(row["id"]),
                    "author_user_id": int(row["author_user_id"]),
                    "author_name": str(row["author_name"]),
                    "author_role": str(row["author_role"]),
                    "author_organization": str(row["author_organization"] or ""),
                    "title": str(row["title"]),
                    "body": str(row["body"]),
                    "visibility": str(row["visibility"]),
                    "rights_confirmed": bool(row["rights_confirmed"]),
                    "document_id": int(row["document_id"]) if row["document_id"] is not None else None,
                    "document_title": str(row["document_title"] or ""),
                    "document_file_name": str(row["document_file_name"] or ""),
                    "target_user_id": int(row["target_user_id"]) if row["target_user_id"] is not None else None,
                    "created_at": str(row["created_at"]),
                    "comments": comments_by_post.get(int(row["id"]), []),
                }
            )
        return payload

    def add_board_comment(self, post_id: int, author_user_id: int, body: str) -> dict[str, Any]:
        # COMMENTO: Gestisce add board comment.
        author = self.get_user(author_user_id)
        if author is None:
            raise ValueError("Utente commentatore non valido.")
        clean_body = _normalize_text(body)
        if not clean_body:
            raise ValueError("Commento vuoto.")
        created_at = _utc_now()
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO portal_board_comments (post_id, author_user_id, body, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (int(post_id), int(author_user_id), clean_body, created_at),
            )
            comment_id = int(connection.execute("SELECT last_insert_rowid()").fetchone()[0])
            connection.commit()
        return {
            "id": comment_id,
            "post_id": int(post_id),
            "author_user_id": int(author_user_id),
            "author_name": author["name"],
            "body": clean_body,
            "created_at": created_at,
        }

    def delete_board_post(self, post_id: int, requester_user_id: int, requester_role: str) -> bool:
        # COMMENTO: Elimina board post.
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM portal_board_posts WHERE id = ?",
                (int(post_id),),
            ).fetchone()
            if row is None:
                return False
            author_user_id = int(row["author_user_id"])
            if author_user_id != int(requester_user_id):
                raise ValueError("Non puoi eliminare questo post.")
            connection.execute("DELETE FROM portal_board_comments WHERE post_id = ?", (int(post_id),))
            connection.execute("DELETE FROM portal_board_posts WHERE id = ?", (int(post_id),))
            connection.commit()
        return True

    def update_board_comment(self, comment_id: int, requester_user_id: int, requester_role: str, body: str) -> dict[str, Any]:
        # COMMENTO: Aggiorna board comment.
        clean_body = _normalize_text(body)
        if not clean_body:
            raise ValueError("Commento vuoto.")
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT c.*, u.name AS author_name
                FROM portal_board_comments c
                JOIN portal_users u ON u.id = c.author_user_id
                WHERE c.id = ?
                """,
                (int(comment_id),),
            ).fetchone()
            if row is None:
                raise ValueError("Commento non trovato.")
            author_user_id = int(row["author_user_id"])
            if author_user_id != int(requester_user_id):
                raise ValueError("Non puoi modificare questo commento.")
            connection.execute(
                "UPDATE portal_board_comments SET body = ? WHERE id = ?",
                (clean_body, int(comment_id)),
            )
            connection.commit()
        return {
            "id": int(comment_id),
            "post_id": int(row["post_id"]),
            "author_user_id": author_user_id,
            "author_name": str(row["author_name"]),
            "body": clean_body,
            "created_at": str(row["created_at"]),
        }

    def delete_board_comment(self, comment_id: int, requester_user_id: int, requester_role: str) -> bool:
        # COMMENTO: Elimina board comment.
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM portal_board_comments WHERE id = ?",
                (int(comment_id),),
            ).fetchone()
            if row is None:
                return False
            author_user_id = int(row["author_user_id"])
            if author_user_id != int(requester_user_id):
                raise ValueError("Non puoi eliminare questo commento.")
            connection.execute("DELETE FROM portal_board_comments WHERE id = ?", (int(comment_id),))
            connection.commit()
        return True

    def _ensure_conversation(self, user_id: int) -> int:
        # COMMENTO: Garantisce conversation.
        with self._connect() as connection:
            row = connection.execute(
                "SELECT id FROM portal_conversations WHERE user_id = ?",
                (int(user_id),),
            ).fetchone()
            if row:
                return int(row["id"])
            now = _utc_now()
            connection.execute(
                "INSERT INTO portal_conversations (user_id, status, created_at, updated_at) VALUES (?, 'open', ?, ?)",
                (int(user_id), now, now),
            )
            conversation_id = int(connection.execute("SELECT last_insert_rowid()").fetchone()[0])
            connection.commit()
        return conversation_id

    def list_conversations_for_hub(self) -> list[dict[str, Any]]:
        # COMMENTO: Elenca conversations for hub.
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT c.*, u.name AS user_name, u.organization AS user_organization
                FROM portal_conversations c
                JOIN portal_users u ON u.id = c.user_id
                ORDER BY c.updated_at DESC
                """
            ).fetchall()
        return [
            {
                "id": int(row["id"]),
                "user_id": int(row["user_id"]),
                "user_name": str(row["user_name"]),
                "user_organization": str(row["user_organization"] or ""),
                "status": str(row["status"]),
                "created_at": str(row["created_at"]),
                "updated_at": str(row["updated_at"]),
            }
            for row in rows
        ]

    def get_dialogue(self, user_id: int, requester_role: str = "user", requester_user_id: int | None = None) -> dict[str, Any]:
        # COMMENTO: Restituisce dialogue.
        if requester_role != "hub" and int(user_id) != int(requester_user_id or 0):
            raise ValueError("Non autorizzato a leggere questa conversazione.")
        conversation_id = self._ensure_conversation(user_id)
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT c.*, u.name AS user_name, u.organization AS user_organization
                FROM portal_conversations c
                JOIN portal_users u ON u.id = c.user_id
                WHERE c.id = ?
                """,
                (conversation_id,),
            ).fetchone()
            messages = connection.execute(
                """
                SELECT
                    m.*,
                    u.name AS sender_name,
                    d.title AS attachment_document_title
                FROM portal_messages m
                JOIN portal_users u ON u.id = m.sender_user_id
                LEFT JOIN portal_documents d ON d.id = m.attachment_document_id
                WHERE m.conversation_id = ?
                ORDER BY m.created_at ASC
                """,
                (conversation_id,),
            ).fetchall()
            message_ids = [int(item["id"]) for item in messages]
            attachment_rows = connection.execute(
                """
                SELECT
                    a.*,
                    d.title AS portal_document_title
                FROM portal_message_attachments a
                LEFT JOIN portal_documents d ON d.id = a.portal_document_id
                WHERE a.message_id IN ({placeholders})
                ORDER BY a.created_at ASC, a.id ASC
                """.format(placeholders=",".join("?" for _ in message_ids) if message_ids else "0"),
                message_ids,
            ).fetchall() if message_ids else []

        attachment_map: dict[int, list[dict[str, Any]]] = {}
        for row_attachment in attachment_rows:
            message_id = int(row_attachment["message_id"])
            attachment_map.setdefault(message_id, []).append(
                {
                    "id": int(row_attachment["id"]),
                    "kind": str(row_attachment["attachment_kind"] or "upload"),
                    "file_name": str(row_attachment["file_name"] or ""),
                    "portal_document_id": int(row_attachment["portal_document_id"]) if row_attachment["portal_document_id"] is not None else None,
                    "portal_document_title": str(row_attachment["portal_document_title"] or ""),
                    "library_relative_path": str(row_attachment["library_relative_path"] or ""),
                    "mime_type": str(row_attachment["mime_type"] or ""),
                    "size_bytes": int(row_attachment["size_bytes"] or 0),
                }
            )

        return {
            "conversation": {
                "id": int(row["id"]),
                "user_id": int(row["user_id"]),
                "user_name": str(row["user_name"]),
                "user_organization": str(row["user_organization"] or ""),
                "status": str(row["status"]),
                "updated_at": str(row["updated_at"]),
            },
            "messages": [
                {
                    "id": int(item["id"]),
                    "sender_user_id": int(item["sender_user_id"]),
                    "sender_role": str(item["sender_role"]),
                    "sender_name": str(item["sender_name"]),
                    "body": str(item["body"]),
                    "attachment_document_id": int(item["attachment_document_id"]) if item["attachment_document_id"] is not None else None,
                    "attachment_document_title": str(item["attachment_document_title"] or ""),
                    "attachment_title": str(item["attachment_title"] or ""),
                    "attachment_url": str(item["attachment_url"] or ""),
                    "attachments": attachment_map.get(int(item["id"]), []),
                    "created_at": str(item["created_at"]),
                }
                for item in messages
            ],
        }

    def send_message(
        self,
        user_id: int,
        sender_user_id: int,
        sender_role: str,
        body: str,
        attachment_document_id: int | None = None,
        attachment_title: str = "",
        attachment_url: str = "",
        library_relative_path: str = "",
        uploaded_files: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        # COMMENTO: Gestisce send message.
        sender = self.get_user(sender_user_id)
        if sender is None:
            raise ValueError("Mittente non valido.")
        sender_role = sender["role"] if sender["role"] == "hub" else str(sender_role or sender["role"])
        clean_body = _normalize_text(body)
        if not clean_body:
            raise ValueError("Messaggio vuoto.")
        clean_library_relative_path = _normalize_text(library_relative_path)
        conversation_id = self._ensure_conversation(user_id)
        now = _utc_now()
        attachments: list[dict[str, Any]] = []
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO portal_messages (
                    conversation_id, sender_user_id, sender_role, body,
                    attachment_document_id, attachment_title, attachment_url, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    conversation_id,
                    int(sender_user_id),
                    sender_role,
                    clean_body,
                    int(attachment_document_id) if attachment_document_id else None,
                    _normalize_text(attachment_title),
                    _normalize_text(attachment_url),
                    now,
                ),
            )
            connection.execute(
                "UPDATE portal_conversations SET updated_at = ? WHERE id = ?",
                (now, conversation_id),
            )
            message_id = int(connection.execute("SELECT last_insert_rowid()").fetchone()[0])

            if attachment_document_id:
                document_row = connection.execute(
                    "SELECT id, title, file_name, mime_type, size_bytes FROM portal_documents WHERE id = ?",
                    (int(attachment_document_id),),
                ).fetchone()
                if document_row is None:
                    raise ValueError("Documento del portale non valido.")
                connection.execute(
                    """
                    INSERT INTO portal_message_attachments (
                        message_id, attachment_kind, portal_document_id, file_name, stored_name, mime_type, size_bytes, created_at
                    ) VALUES (?, 'portal_document', ?, ?, '', ?, ?, ?)
                    """,
                    (
                        message_id,
                        int(attachment_document_id),
                        str(document_row["title"] or document_row["file_name"] or "Documento portale"),
                        str(document_row["mime_type"] or ""),
                        int(document_row["size_bytes"] or 0),
                        now,
                    ),
                )
                attachments.append(
                    {
                        "id": int(connection.execute("SELECT last_insert_rowid()").fetchone()[0]),
                        "kind": "portal_document",
                        "file_name": str(document_row["title"] or document_row["file_name"] or "Documento portale"),
                        "portal_document_id": int(attachment_document_id),
                        "library_relative_path": "",
                        "mime_type": str(document_row["mime_type"] or ""),
                        "size_bytes": int(document_row["size_bytes"] or 0),
                    }
                )

            if clean_library_relative_path:
                from user_library import UserLibraryStore

                store = UserLibraryStore()
                target = store._resolve_rel_path(clean_library_relative_path)
                if target is None or not target.exists() or not target.is_file():
                    raise ValueError("Documento libreria non valido.")
                connection.execute(
                    """
                    INSERT INTO portal_message_attachments (
                        message_id, attachment_kind, portal_document_id, library_relative_path, file_name, stored_name, mime_type, size_bytes, created_at
                    ) VALUES (?, 'library_file', NULL, ?, ?, '', ?, ?, ?)
                    """,
                    (
                        message_id,
                        clean_library_relative_path,
                        target.name,
                        "",
                        int(target.stat().st_size),
                        now,
                    ),
                )
                attachments.append(
                    {
                        "id": int(connection.execute("SELECT last_insert_rowid()").fetchone()[0]),
                        "kind": "library_file",
                        "file_name": target.name,
                        "portal_document_id": None,
                        "library_relative_path": clean_library_relative_path,
                        "mime_type": "",
                        "size_bytes": int(target.stat().st_size),
                    }
                )

            for index, item in enumerate(uploaded_files or [], start=1):
                file_name = _normalize_text(item.get("file_name") or f"allegato_{index}")
                if not file_name:
                    continue
                body_bytes = bytes(item.get("body") or b"")
                stored_name = f"{int(datetime.now().timestamp() * 1000)}_{message_id}_{index}_{file_name}"
                target = self._message_attachment_path(stored_name)
                target.write_bytes(self.security.encrypt_bytes(body_bytes))
                connection.execute(
                    """
                    INSERT INTO portal_message_attachments (
                        message_id, attachment_kind, portal_document_id, library_relative_path, file_name, stored_name, mime_type, size_bytes, created_at
                    ) VALUES (?, 'upload', NULL, '', ?, ?, ?, ?, ?)
                    """,
                    (
                        message_id,
                        file_name,
                        stored_name,
                        _normalize_text(item.get("mime_type") or ""),
                        int(item.get("size_bytes") or len(body_bytes)),
                        now,
                    ),
                )
                attachments.append(
                    {
                        "id": int(connection.execute("SELECT last_insert_rowid()").fetchone()[0]),
                        "kind": "upload",
                        "file_name": file_name,
                        "portal_document_id": None,
                        "library_relative_path": "",
                        "mime_type": _normalize_text(item.get("mime_type") or ""),
                        "size_bytes": int(item.get("size_bytes") or len(body_bytes)),
                    }
                )
            connection.commit()
        return {
            "id": message_id,
            "conversation_id": conversation_id,
            "sender_user_id": int(sender_user_id),
            "sender_role": sender_role,
            "body": clean_body,
            "attachment_document_id": int(attachment_document_id) if attachment_document_id else None,
            "attachment_title": _normalize_text(attachment_title),
            "attachment_url": _normalize_text(attachment_url),
            "attachments": attachments,
            "created_at": now,
        }

    def get_message_attachment_bytes(
        self,
        attachment_id: int,
        requester_role: str = "user",
        requester_user_id: int | None = None,
    ) -> tuple[bytes, dict[str, Any]]:
        # COMMENTO: Restituisce i bytes di un allegato messaggio.
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT
                    a.*,
                    m.conversation_id,
                    c.user_id AS conversation_user_id
                FROM portal_message_attachments a
                JOIN portal_messages m ON m.id = a.message_id
                JOIN portal_conversations c ON c.id = m.conversation_id
                WHERE a.id = ?
                """,
                (int(attachment_id),),
            ).fetchone()
        if row is None:
            raise ValueError("Allegato non trovato.")
        if requester_role != "hub" and int(row["conversation_user_id"]) != int(requester_user_id or 0):
            raise ValueError("Non autorizzato a scaricare questo allegato.")

        attachment_kind = str(row["attachment_kind"] or "upload")
        if attachment_kind == "portal_document" and row["portal_document_id"] is not None:
            return self.get_document_bytes(int(row["portal_document_id"]))
        if attachment_kind == "library_file":
            from user_library import UserLibraryStore

            store = UserLibraryStore()
            target = store._resolve_rel_path(str(row["library_relative_path"] or ""))
            if target is None or not target.exists() or not target.is_file():
                raise ValueError("File libreria non disponibile.")
            return target.read_bytes(), {"file_name": target.name, "mime_type": "application/octet-stream"}

        target = self._message_attachment_path(str(row["stored_name"] or ""))
        if not target.exists():
            raise ValueError("File allegato non disponibile.")
        encrypted_payload = target.read_bytes()
        return self.security.decrypt_bytes(encrypted_payload), {
            "file_name": str(row["file_name"] or "allegato"),
            "mime_type": str(row["mime_type"] or "application/octet-stream"),
        }
