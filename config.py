# -*- coding: utf-8 -*-
from __future__ import annotations
import os
from pathlib import Path
from typing import Optional
from dotenv import load_dotenv

load_dotenv()


# Lettura env con fallback opzionale


def env(*keys: str, default: Optional[str] = None) -> Optional[str]:
    """Return the first non-empty environment variable among the provided keys.value."""
    # COMMENTO: Gestisce env.
    for k in keys:
        v = os.getenv(k)
        if v:
            return v
    return default


AZURE_OPENAI_DEPLOYMENT = env("AZURE_OPENAI_DEPLOYMENT")
AZURE_OPENAI_API_KEY = env("AZURE_OPENAI_API_KEY")
AZURE_OPENAI_ENDPOINT = env("AZURE_OPENAI_ENDPOINT")
AZURE_OPENAI_API_VERSION= env("AZURE_OPENAI_API_VERSION", default="2024-08-01-preview")
OPENAI_MODEL = env("OPENAI_MODEL", default="gpt-4o-mini")
OPENAI_API_KEY = env("OPENAI_API_KEY")
OPENAI_MODEL_EMBEDDING = env("OPENAI_MODEL_EMBEDDING")

#AZURE_AI_SEARCH_ENDPOINT= env("AZURE_AI_SEARCH_ENDPOINT", env("SEARCH_ENDPOINT"))
#AZURE_AI_SEARCH_INDEX = env("AZURE_AI_SEARCH_INDEX_NAME", env("SEARCH_INDEX"))
#AZURE_AI_SEARCH_API_KEY = env("AZURE_AI_SEARCH_API_KEY", env("SEARCH_API_KEY"))
AZURE_AI_SEARCH_ENDPOINT= env("AZURE_AI_SEARCH_ENDPOINT")
AZURE_AI_SEARCH_INDEX = env("AZURE_AI_SEARCH_INDEX_NAME")
AZURE_AI_SEARCH_API_KEY = env("AZURE_AI_SEARCH_API_KEY")
AZURE_AI_SEARCH_SERVICE = env("AZURE_AI_SEARCH_SERVICE_NAME")
AZURE_AI_SEARCH_SEMCONF = env("AZURE_AI_SEARCH_SEMANTIC_CONFIG", default="my-semantic-config")



MSSQL_CONN_STR = env("MSSQL_CONN_STR")
DOC_CATALOG_TABLE = env("DOC_CATALOG_TABLE", default="[dbo].[Document_Library_1]")
DOC_CATALOG_MAX_ROWS = int(env("DOC_CATALOG_MAX_ROWS", default="200"))


DEBUG_FLAG = str(env("DEBUG", default="1")).lower() in ("1","true","yes","on")
DEBUG_MAX_CHARS = int(env("DEBUG_MAX_CHARS", default="1200"))
FALLBACK_BLOB_URL = env("FALLBACK_BLOB_URL", default="")


LOCAL_DOCS_DIR = env("LOCAL_DOCS_DIR", default="docs")
LOCAL_EXCEL_PATH = env("LOCAL_EXCEL_PATH", default=os.path.join(LOCAL_DOCS_DIR, "FRT_raccoltaDati.xlsx"))
LOCAL_CACHE_DIR = env("LOCAL_CACHE_DIR", default=".cache")
LOCAL_MODE = str(env("LOCAL_MODE", default="1" if os.path.exists(LOCAL_EXCEL_PATH) else "0")).lower() in ("1", "true", "yes", "on")
PORTAL_ENCRYPTION_KEY = env("PORTAL_ENCRYPTION_KEY", default="")  # Chiave Fernet opzionale per cifratura applicativa di file e campi sensibili.
PORTAL_AUDIT_RETENTION_DAYS = int(env("PORTAL_AUDIT_RETENTION_DAYS", default="180"))  # Retention minima dei log di audit locali/server-side.
PORTAL_COMPLIANCE_VERSION = env("PORTAL_COMPLIANCE_VERSION", default="portal-compliance-v1")  # Versione corrente del consenso compliance mostrato nel portale.


BASE_DIR = Path(__file__).resolve().parent


def resolve_project_path(value: Optional[str], fallback: str) -> str:
    """Resolve configured paths against the project root when relative."""
    raw = str(value or fallback).strip()
    candidate = Path(raw)
    if not candidate.is_absolute():
        candidate = BASE_DIR / candidate
    return str(candidate.resolve())


LOCAL_DOCS_DIR = resolve_project_path(env("LOCAL_DOCS_DIR"), "docs")
LOCAL_EXCEL_PATH = resolve_project_path(env("LOCAL_EXCEL_PATH"), os.path.join("docs", "FRT_raccoltaDati.xlsx"))
LOCAL_CACHE_DIR = resolve_project_path(env("LOCAL_CACHE_DIR"), ".cache")
LOCAL_MODE = str(env("LOCAL_MODE", default="1" if os.path.exists(LOCAL_EXCEL_PATH) else "0")).lower() in ("1", "true", "yes", "on")
