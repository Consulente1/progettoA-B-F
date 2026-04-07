from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set
import json
import re
import unicodedata

import pandas as pd
from ocr_fallback import extract_pdf_text_with_ocr
from persistent_rag_index import PersistedChunk, PersistentRagIndex

try:
    from pypdf import PdfReader
except Exception:
    PdfReader = None


DOC_ANALYSIS_MODES = ("textual", "numeric", "hybrid")
DOC_ANALYSIS_LABELS = {
    "textual": "Testuale",
    "numeric": "Numerica",
    "hybrid": "Ibrida",
}
MODE_COMPATIBILITY = {
    "textual": {"textual", "hybrid"},
    "numeric": {"numeric", "hybrid"},
    "hybrid": {"textual", "numeric", "hybrid"},
}
KIND_COMPATIBILITY = {
    "textual": {"text"},
    "numeric": {"numeric"},
    "hybrid": {"text", "numeric"},
}


def _clean_text(value: Any) -> str:
    """Handle the clean text logic for this module."""
    # COMMENTO: Pulisce text.
    text = "" if value is None else str(value)
    text = text.replace("_x000D_", "\n").replace("\xa0", " ")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _tokenize(text: str) -> List[str]:
    """Handle the tokenize logic for this module."""
    # COMMENTO: Suddivide in token.
    return re.findall(r"[a-z0-9]{2,}", _clean_text(text).lower())


def _safe_rel(rel_path: str) -> str:
    """Handle the safe rel logic for this module."""
    # COMMENTO: Gestisce safe rel.
    rel = str(rel_path).replace("\\", "/").strip("/")
    if not rel or ".." in rel.split("/"):
        return ""
    return rel


def _sanitize_columns(df: pd.DataFrame) -> pd.DataFrame:
    """Handle the sanitize columns logic for this module."""
    # COMMENTO: Sanifica columns.
    cleaned = df.copy()
    columns: List[str] = []
    seen: Dict[str, int] = {}
    for idx, raw in enumerate(cleaned.columns, start=1):
        base = _clean_text(raw) or f"colonna_{idx}"
        count = seen.get(base, 0)
        seen[base] = count + 1
        columns.append(base if count == 0 else f"{base}_{count + 1}")
    cleaned.columns = columns
    return cleaned


def _normalize_numeric_string(value: Any) -> str:
    """Handle the normalize numeric string logic for this module."""
    # COMMENTO: Normalizza numeric string.
    text = _clean_text(value)
    if not text:
        return ""
    text = text.replace(" ", "")
    if "," in text and "." in text:
        return text.replace(".", "").replace(",", ".")
    if "," in text:
        return text.replace(",", ".")
    return text


def _normalize_label(value: Any) -> str:
    """Handle the normalize label logic for this module."""
    # COMMENTO: Normalizza label.
    text = _clean_text(value).lower()
    if not text:
        return ""
    return "".join(ch for ch in unicodedata.normalize("NFKD", text) if not unicodedata.combining(ch))


def _pick_first(columns: List[str], keywords: List[str], fallback_to_first: bool = True) -> Optional[str]:
    """Handle the pick first logic for this module."""
    # COMMENTO: Gestisce pick first.
    lowered = [(column, _normalize_label(column)) for column in columns]
    for keyword in keywords:
        for column, normalized in lowered:
            if _normalize_label(keyword) in normalized:
                return column
    return columns[0] if columns and fallback_to_first else None


@dataclass
class UserChunk:
    content: str
    document_name: str
    source: str
    relative_path: str
    id: str
    token_set: frozenset[str]
    analysis_mode: str
    content_kind: str


class UserLibraryStore:
    def __init__(self, root_dir: str = "user_library", cache_dir: str = ".cache"):
        """Initialize the user-library storage, registry, and lightweight in-memory caches."""
        # COMMENTO: Inizializza l'istanza.
        self.root_dir = Path(root_dir)
        self.root_dir.mkdir(parents=True, exist_ok=True)
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.registry_path = self.cache_dir / "user_library_registry.json"
        self._doc_chunks: Optional[List[UserChunk]] = None
        self._index_signature: str = ""
        self._registry_cache: Optional[Dict[str, Any]] = None
        self._registry_mtime_ns: Optional[int] = None
        self._files_cache: Optional[List[Dict[str, Any]]] = None
        self._files_signature: str = ""
        self._file_bytes_cache: Dict[tuple[str, int, int], bytes] = {}
        self._preview_cache: Dict[tuple[str, int, int, int], str] = {}
        self._persistent_index = PersistentRagIndex(cache_dir=str(self.cache_dir))

    def _invalidate_runtime_caches(self) -> None:
        """Drop derived caches after any filesystem or registry mutation."""
        # COMMENTO: Gestisce invalidate runtime caches.
        self._doc_chunks = None
        self._index_signature = ""
        self._registry_cache = None
        self._registry_mtime_ns = None
        self._files_cache = None
        self._files_signature = ""
        self._file_bytes_cache.clear()
        self._preview_cache.clear()

    @staticmethod
    def get_analysis_modes() -> List[str]:
        """Return the analysis modes."""
        # COMMENTO: Restituisce analysis modes.
        return list(DOC_ANALYSIS_MODES)

    @staticmethod
    def get_analysis_label(mode: str) -> str:
        """Return the analysis label."""
        # COMMENTO: Restituisce analysis label.
        return DOC_ANALYSIS_LABELS.get(mode, DOC_ANALYSIS_LABELS["textual"])

    def list_folders(self) -> List[str]:
        """List the folders."""
        # COMMENTO: Elenca folders.
        folders: Set[str] = set()
        for p in self.root_dir.rglob("*"):
            if p.is_dir():
                rel = p.relative_to(self.root_dir)
                folders.add(rel.as_posix())
        out = sorted(v for v in folders if v)
        return ["/"] + out

    def create_folder(self, folder: str) -> bool:
        """Create the folder."""
        # COMMENTO: Crea folder.
        rel = _safe_rel(folder)
        if not rel:
            return False
        (self.root_dir / rel).mkdir(parents=True, exist_ok=True)
        return True

    def list_files(self) -> List[Dict[str, Any]]:
        """Return the file catalog, reusing a cached snapshot while the library is unchanged."""
        # COMMENTO: Elenca files.
        file_entries: List[tuple[Path, int]] = []
        signature_parts: List[str] = []
        for p in sorted(self.root_dir.rglob("*")):
            if not p.is_file():
                continue
            stat = p.stat()
            size_bytes = int(stat.st_size)
            signature_parts.append(f"{p.relative_to(self.root_dir).as_posix()}|{size_bytes}|{stat.st_mtime_ns}")
            file_entries.append((p, size_bytes))

        signature = "||".join(signature_parts)
        if self._files_cache is not None and signature == self._files_signature:
            return [dict(row) for row in self._files_cache]

        enabled = self.get_enabled_docs()
        competenze_enabled = self.get_competenze_enabled_docs()
        gallery = self.get_gallery_docs()
        modes = self.get_analysis_modes_map()
        rows: List[Dict[str, Any]] = []
        for p, size_bytes in file_entries:
            rel = p.relative_to(self.root_dir).as_posix()
            analysis_mode = self.get_doc_mode(rel, modes)
            rows.append(
                {
                    "relative_path": rel,
                    "folder": p.parent.relative_to(self.root_dir).as_posix() or "/",
                    "name": p.name,
                    "extension": p.suffix.lower() or "",
                    "size_bytes": size_bytes,
                    "size_kb": round(size_bytes / 1024, 1),
                    "enabled_for_rag": rel in enabled,
                    "enabled_for_competenze_rag": rel in competenze_enabled,
                    "in_gallery": rel in gallery,
                    "analysis_mode": analysis_mode,
                    "analysis_mode_label": self.get_analysis_label(analysis_mode),
                }
            )
        self._files_signature = signature
        self._files_cache = [dict(row) for row in rows]
        return rows

    def save_uploads(self, files: List[Any], folder: str = "/", analysis_mode: str = "textual") -> List[str]:
        """Persist uploaded files and their analysis mode, then invalidate dependent caches."""
        # COMMENTO: Salva uploads.
        saved: List[str] = []
        rel_folder = _safe_rel(folder)
        target = self.root_dir / rel_folder if rel_folder else self.root_dir
        target.mkdir(parents=True, exist_ok=True)

        normalized_mode = analysis_mode if analysis_mode in DOC_ANALYSIS_MODES else "textual"
        modes = self.get_analysis_modes_map()
        for f in files:
            name = Path(f.name).name
            dest = target / name
            dest.write_bytes(f.getbuffer())
            rel = dest.relative_to(self.root_dir).as_posix()
            modes[rel] = normalized_mode
            saved.append(rel)

        self.set_analysis_modes_map(modes)
        self._invalidate_runtime_caches()
        return saved

    def delete_file(self, rel_path: str) -> bool:
        """Delete a file and remove every related registry flag if it still exists."""
        # COMMENTO: Elimina file.
        rel = _safe_rel(rel_path)
        if not rel:
            return False
        p = self.root_dir / rel
        if not p.exists() or not p.is_file():
            return False
        p.unlink()
        enabled = self.get_enabled_docs()
        if rel in enabled:
            enabled.remove(rel)
            self.set_enabled_docs(enabled)
        competenze_enabled = self.get_competenze_enabled_docs()
        if rel in competenze_enabled:
            competenze_enabled.remove(rel)
            self.set_competenze_enabled_docs(competenze_enabled)
        gallery = self.get_gallery_docs()
        if rel in gallery:
            gallery.remove(rel)
            self.set_gallery_docs(gallery)
        modes = self.get_analysis_modes_map()
        if rel in modes:
            del modes[rel]
            self.set_analysis_modes_map(modes)
        self._invalidate_runtime_caches()
        return True

    def _read_registry(self) -> Dict[str, Any]:
        """Load and normalize the registry once until the file changes on disk."""
        # COMMENTO: Legge registry.
        if self.registry_path.exists():
            current_mtime_ns = self.registry_path.stat().st_mtime_ns
            if self._registry_cache is not None and self._registry_mtime_ns == current_mtime_ns:
                return json.loads(json.dumps(self._registry_cache))
        if not self.registry_path.exists():
            return {"enabled": [], "competenze_enabled": [], "gallery": [], "analysis_modes": {}}
        try:
            payload = json.loads(self.registry_path.read_text(encoding="utf-8"))
            if not isinstance(payload, dict):
                return {"enabled": [], "competenze_enabled": [], "gallery": [], "analysis_modes": {}}
            enabled = payload.get("enabled") or []
            competenze_enabled = payload.get("competenze_enabled") or []
            gallery = payload.get("gallery") or []
            analysis_modes = payload.get("analysis_modes") or {}
            payload["enabled"] = [_safe_rel(v) for v in enabled if _safe_rel(v)]
            payload["competenze_enabled"] = [_safe_rel(v) for v in competenze_enabled if _safe_rel(v)]
            payload["gallery"] = [_safe_rel(v) for v in gallery if _safe_rel(v)]
            payload["analysis_modes"] = {
                _safe_rel(key): value
                for key, value in analysis_modes.items()
                if _safe_rel(key) and value in DOC_ANALYSIS_MODES
            }
            self._registry_cache = payload
            self._registry_mtime_ns = self.registry_path.stat().st_mtime_ns
            return json.loads(json.dumps(payload))
        except Exception:
            return {"enabled": [], "competenze_enabled": [], "gallery": [], "analysis_modes": {}}

    def _write_registry(self, payload: Dict[str, Any]) -> None:
        """Persist the registry and invalidate runtime caches that depend on it."""
        # COMMENTO: Gestisce write registry.
        self.registry_path.write_text(json.dumps(payload, ensure_ascii=True, indent=2), encoding="utf-8")
        self._invalidate_runtime_caches()

    def get_enabled_docs(self) -> Set[str]:
        """Return the enabled docs."""
        # COMMENTO: Restituisce enabled docs.
        payload = self._read_registry()
        return set(payload.get("enabled", []))

    def set_enabled_docs(self, rel_paths: Iterable[str]) -> None:
        """Set the enabled docs."""
        # COMMENTO: Imposta enabled docs.
        cleaned = sorted({_safe_rel(v) for v in rel_paths if _safe_rel(v)})
        payload = self._read_registry()
        payload["enabled"] = cleaned
        self._write_registry(payload)
        self._doc_chunks = None
        self._index_signature = ""

    def set_doc_enabled(self, rel_path: str, enabled: bool) -> None:
        """Set the doc enabled."""
        # COMMENTO: Imposta doc enabled.
        rel = _safe_rel(rel_path)
        if not rel:
            return
        docs = self.get_enabled_docs()
        if enabled:
            docs.add(rel)
        else:
            docs.discard(rel)
        self.set_enabled_docs(docs)

    def get_competenze_enabled_docs(self) -> Set[str]:
        """Return the docs enabled for competenze retrieval."""
        # COMMENTO: Restituisce competenze enabled docs.
        payload = self._read_registry()
        return set(payload.get("competenze_enabled", []))

    def set_competenze_enabled_docs(self, rel_paths: Iterable[str]) -> None:
        """Set the docs enabled for competenze retrieval."""
        # COMMENTO: Imposta competenze enabled docs.
        cleaned = sorted({_safe_rel(v) for v in rel_paths if _safe_rel(v)})
        payload = self._read_registry()
        payload["competenze_enabled"] = cleaned
        self._write_registry(payload)

    def set_doc_competenze_enabled(self, rel_path: str, enabled: bool) -> None:
        """Toggle one doc for competenze retrieval."""
        # COMMENTO: Imposta doc competenze enabled.
        rel = _safe_rel(rel_path)
        if not rel:
            return
        docs = self.get_competenze_enabled_docs()
        if enabled:
            docs.add(rel)
        else:
            docs.discard(rel)
        self.set_competenze_enabled_docs(docs)

    def get_gallery_docs(self) -> Set[str]:
        """Return the gallery docs."""
        # COMMENTO: Restituisce gallery docs.
        payload = self._read_registry()
        return set(payload.get("gallery", []))

    def set_gallery_docs(self, rel_paths: Iterable[str]) -> None:
        """Set the gallery docs."""
        # COMMENTO: Imposta gallery docs.
        cleaned = sorted({_safe_rel(v) for v in rel_paths if _safe_rel(v)})
        payload = self._read_registry()
        payload["gallery"] = cleaned
        self._write_registry(payload)

    def set_doc_in_gallery(self, rel_path: str, in_gallery: bool) -> None:
        """Set the doc in gallery."""
        # COMMENTO: Imposta doc in gallery.
        rel = _safe_rel(rel_path)
        if not rel:
            return
        docs = self.get_gallery_docs()
        if in_gallery:
            docs.add(rel)
        else:
            docs.discard(rel)
        self.set_gallery_docs(docs)

    def get_analysis_modes_map(self) -> Dict[str, str]:
        """Return the analysis modes map."""
        # COMMENTO: Restituisce analysis modes map.
        payload = self._read_registry()
        return dict(payload.get("analysis_modes", {}))

    def set_analysis_modes_map(self, modes: Dict[str, str]) -> None:
        """Set the analysis modes map."""
        # COMMENTO: Imposta analysis modes map.
        payload = self._read_registry()
        payload["analysis_modes"] = {
            _safe_rel(key): value
            for key, value in modes.items()
            if _safe_rel(key) and value in DOC_ANALYSIS_MODES
        }
        self._write_registry(payload)
        self._doc_chunks = None
        self._index_signature = ""

    def get_doc_mode(self, rel_path: str, modes: Optional[Dict[str, str]] = None) -> str:
        """Return the doc mode."""
        # COMMENTO: Restituisce doc mode.
        rel = _safe_rel(rel_path)
        if not rel:
            return "textual"
        known_modes = modes if modes is not None else self.get_analysis_modes_map()
        stored = known_modes.get(rel)
        if stored in DOC_ANALYSIS_MODES:
            return stored
        suffix = Path(rel).suffix.lower()
        return "numeric" if suffix == ".xlsx" else "textual"

    def set_doc_mode(self, rel_path: str, analysis_mode: str) -> None:
        """Set the doc mode."""
        # COMMENTO: Imposta doc mode.
        rel = _safe_rel(rel_path)
        if not rel or analysis_mode not in DOC_ANALYSIS_MODES:
            return
        modes = self.get_analysis_modes_map()
        modes[rel] = analysis_mode
        self.set_analysis_modes_map(modes)

    def _resolve_rel_path(self, rel_path: str) -> Optional[Path]:
        """Handle the resolve rel path logic for this module."""
        # COMMENTO: Gestisce resolve rel path.
        rel = _safe_rel(rel_path)
        if not rel:
            return None
        target = (self.root_dir / rel).resolve()
        try:
            target.relative_to(self.root_dir.resolve())
        except Exception:
            return None
        return target

    def read_file_bytes(self, rel_path: str) -> Optional[bytes]:
        """Read raw file bytes with a cache keyed by path, size, and mtime."""
        # COMMENTO: Legge file bytes.
        target = self._resolve_rel_path(rel_path)
        if target is None or not target.exists() or not target.is_file():
            return None
        try:
            stat = target.stat()
            cache_key = (str(target), int(stat.st_size), int(stat.st_mtime_ns))
            cached = self._file_bytes_cache.get(cache_key)
            if cached is not None:
                return cached
            payload = target.read_bytes()
            self._file_bytes_cache = {cache_key: payload}
            return payload
        except Exception:
            return None

    def read_preview_text(self, rel_path: str, max_chars: int = 3000) -> str:
        """Return a cached text preview so repeated renders do not re-parse the same file."""
        # COMMENTO: Legge preview text.
        target = self._resolve_rel_path(rel_path)
        if target is None or not target.exists() or not target.is_file():
            return ""
        stat = target.stat()
        cache_key = (str(target), int(stat.st_size), int(stat.st_mtime_ns), int(max_chars))
        cached = self._preview_cache.get(cache_key)
        if cached is not None:
            return cached
        text = self._extract_text(target)
        cleaned = _clean_text(text)
        if not cleaned:
            return ""
        if len(cleaned) <= max_chars:
            self._preview_cache[cache_key] = cleaned
            return cleaned
        preview = cleaned[:max_chars] + "\n...[anteprima troncata]"
        self._preview_cache[cache_key] = preview
        return preview

    @staticmethod
    def guess_mime_type(file_name: str) -> str:
        """Handle the guess mime type logic for this module."""
        # COMMENTO: Gestisce guess mime type.
        name = str(file_name).lower()
        if name.endswith(".pdf"):
            return "application/pdf"
        if name.endswith(".txt"):
            return "text/plain"
        if name.endswith(".xlsx"):
            return "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        return "application/octet-stream"

    def _chunk_text(self, text: str, chunk_size: int = 1400, overlap: int = 220) -> Iterable[str]:
        """Handle the chunk text logic for this module."""
        # COMMENTO: Gestisce chunk text.
        cleaned = _clean_text(text)
        if len(cleaned) <= chunk_size:
            yield cleaned
            return
        start = 0
        while start < len(cleaned):
            end = min(len(cleaned), start + chunk_size)
            yield cleaned[start:end]
            if end >= len(cleaned):
                break
            start = max(0, end - overlap)

    def _extract_text(self, path: Path) -> str:
        """Handle the extract text logic for this module."""
        # COMMENTO: Estrae text.
        suffix = path.suffix.lower()
        if suffix == ".txt":
            try:
                return path.read_text(encoding="utf-8", errors="ignore")
            except Exception:
                return path.read_text(errors="ignore")
        if suffix == ".pdf" and PdfReader is not None:
            try:
                reader = PdfReader(str(path))
                extracted = "\n".join((page.extract_text() or "") for page in reader.pages).strip()
                return extracted or extract_pdf_text_with_ocr(path)
            except Exception:
                return extract_pdf_text_with_ocr(path)
        if suffix == ".xlsx":
            return self._extract_xlsx_preview_text(path)
        return ""

    def _read_excel_book(self, path: Path) -> Dict[str, pd.DataFrame]:
        """Read the excel book."""
        # COMMENTO: Legge excel book.
        try:
            raw = pd.read_excel(path, sheet_name=None)
        except Exception:
            return {}
        sheets: Dict[str, pd.DataFrame] = {}
        for sheet_name, frame in raw.items():
            if frame is None:
                continue
            cleaned = frame.dropna(axis=0, how="all").dropna(axis=1, how="all")
            cleaned = _sanitize_columns(cleaned)
            sheets[str(sheet_name)] = cleaned
        return sheets

    def _extract_xlsx_preview_text(self, path: Path) -> str:
        """Handle the extract xlsx preview text logic for this module."""
        # COMMENTO: Estrae xlsx preview text.
        sheets = self._read_excel_book(path)
        if not sheets:
            return ""
        lines = [f"Workbook: {path.name}", f"Fogli: {len(sheets)}"]
        for sheet_name, df in list(sheets.items())[:3]:
            lines.append(f"\n[{sheet_name}] {len(df)} righe x {len(df.columns)} colonne")
            if df.empty:
                lines.append("Foglio vuoto.")
                continue
            preview = df.head(5).fillna("")
            lines.append(preview.to_string(index=False))
        return "\n".join(lines)

    def _series_to_numeric(self, series: pd.Series) -> pd.Series:
        """Handle the series to numeric logic for this module."""
        # COMMENTO: Gestisce series to numeric.
        if pd.api.types.is_numeric_dtype(series):
            return pd.to_numeric(series, errors="coerce")
        normalized = series.map(_normalize_numeric_string)
        return pd.to_numeric(normalized, errors="coerce")

    def _infer_date_columns(self, df: pd.DataFrame) -> List[str]:
        """Handle the infer date columns logic for this module."""
        # COMMENTO: Determina date columns.
        date_cols: List[str] = []
        for column in df.columns:
            series = df[column]
            if pd.api.types.is_datetime64_any_dtype(series):
                date_cols.append(column)
                continue
            sample = series.dropna().astype(str).head(12)
            if sample.empty:
                continue
            plausible = sample.map(lambda value: bool(re.search(r"\b\d{1,4}[/-]\d{1,2}[/-]\d{1,4}\b", value.strip()))).mean()
            if plausible < 0.5:
                continue
            parsed = self._parse_date_series(series)
            valid_ratio = float(parsed.notna().mean()) if len(parsed) else 0.0
            if valid_ratio >= 0.6:
                date_cols.append(column)
        return date_cols

    def _parse_date_series(self, series: pd.Series) -> pd.Series:
        """Handle the parse date series logic for this module."""
        # COMMENTO: Analizza date series.
        if pd.api.types.is_datetime64_any_dtype(series):
            return pd.to_datetime(series, errors="coerce")
        text = series.astype(str).map(_clean_text)
        sample = [value for value in text.head(12).tolist() if value]
        if not sample:
            return pd.to_datetime(series, errors="coerce")
        if all(re.fullmatch(r"\d{2}/\d{2}/\d{4}", value) for value in sample):
            return pd.to_datetime(text, errors="coerce", format="%d/%m/%Y")
        if all(re.fullmatch(r"\d{4}-\d{2}-\d{2}", value) for value in sample):
            return pd.to_datetime(text, errors="coerce", format="%Y-%m-%d")
        if all(re.fullmatch(r"\d{2}-\d{2}-\d{4}", value) for value in sample):
            return pd.to_datetime(text, errors="coerce", format="%d-%m-%Y")
        if all(re.fullmatch(r"\d{2}/\d{2}/\d{2}", value) for value in sample):
            return pd.to_datetime(text, errors="coerce", format="%d/%m/%y")
        parsed = pd.Series(pd.NaT, index=text.index, dtype="datetime64[ns]")
        supported_formats = ("%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y", "%d/%m/%y", "%Y/%m/%d")
        for date_format in supported_formats:
            missing_mask = parsed.isna() & text.ne("")
            if not bool(missing_mask.any()):
                break
            parsed.loc[missing_mask] = pd.to_datetime(text.loc[missing_mask], errors="coerce", format=date_format)
        return parsed

    def _infer_numeric_columns(self, df: pd.DataFrame, excluded: Optional[set[str]] = None) -> List[str]:
        """Handle the infer numeric columns logic for this module."""
        # COMMENTO: Determina numeric columns.
        blocked = excluded or set()
        cols: List[str] = []
        for column in df.columns:
            if column in blocked:
                continue
            converted = self._series_to_numeric(df[column])
            valid_ratio = float(converted.notna().mean()) if len(converted) else 0.0
            if valid_ratio >= 0.6:
                cols.append(column)
        return cols

    def _infer_category_columns(self, df: pd.DataFrame, excluded: Optional[set[str]] = None) -> List[str]:
        """Handle the infer category columns logic for this module."""
        # COMMENTO: Determina category columns.
        blocked = excluded or set()
        cols: List[str] = []
        for column in df.columns:
            if column in blocked:
                continue
            series = df[column].fillna("").astype(str).map(_clean_text)
            distinct = series[series != ""].nunique()
            if 1 < distinct <= max(12, int(len(df) * 0.4)):
                cols.append(column)
        return cols

    def _pick_preferred_numeric_columns(self, numeric_columns: List[str], limit: int = 4) -> List[str]:
        """Return numeric columns ordered by business relevance for aggregate reporting."""
        # COMMENTO: Ordina le metriche numeriche con priorita semantica utile al retrieval.
        preferred: List[str] = []
        # COMMENTO: Daiamo precedenza alle metriche richieste piu spesso dagli utenti, come importi richiesti e pagati.
        for keywords in [
            ["importo richiesto"],
            ["importo totale del pagamento"],
            ["importo totale"],
            ["pagamento"],
            ["costo"],
            ["spesa"],
            ["importo"],
        ]:
            # COMMENTO: Cerchiamo la prima colonna che matcha ogni gruppo di parole chiave.
            column = _pick_first(numeric_columns, keywords, fallback_to_first=False)
            # COMMENTO: Evitiamo duplicati e manteniamo solo le colonne realmente trovate.
            if column and column not in preferred:
                preferred.append(column)
        # COMMENTO: Completiamo con le altre colonne numeriche disponibili fino al limite richiesto.
        for column in numeric_columns:
            # COMMENTO: Interrompiamo quando abbiamo gia raccolto abbastanza metriche.
            if len(preferred) >= limit:
                break
            # COMMENTO: Inseriamo solo colonne non ancora selezionate.
            if column not in preferred:
                preferred.append(column)
        # COMMENTO: Restituiamo la lista finale ordinata per priorita.
        return preferred[:limit]

    def _pick_preferred_category_columns(self, categorical_candidates: List[str], limit: int = 5) -> List[str]:
        """Return category columns ordered by likely analytical usefulness."""
        # COMMENTO: Ordina le dimensioni categoriali privilegiando milestone, attivita e chiavi di aggregazione frequenti.
        preferred: List[str] = []
        # COMMENTO: Le keyword includono sia varianti con accenti sia sinonimi operativi visti nei file Excel.
        for keywords in [
            ["milestone"],
            ["linea di attivita", "linea di attività"],
            ["tipologia di attivita", "tipologia di attività"],
            ["codice attivita", "codice attività"],
            ["codpag"],
            ["soggetto"],
            ["percettore"],
            ["ruolo"],
            ["progetto"],
            ["tipologia spesa"],
            ["regione"],
            ["stato"],
        ]:
            # COMMENTO: Per ogni famiglia semantica cerchiamo la prima colonna compatibile.
            column = None
            # COMMENTO: Alcune famiglie hanno piu varianti lessicali da provare in cascata.
            for keyword in keywords:
                # COMMENTO: Cerchiamo senza fallback automatico, cosi non prendiamo colonne arbitrarie.
                column = _pick_first(categorical_candidates, [keyword], fallback_to_first=False)
                # COMMENTO: Appena troviamo una corrispondenza utile usciamo dal ciclo interno.
                if column:
                    break
            # COMMENTO: Aggiungiamo la colonna trovata solo se non e gia presente.
            if column and column not in preferred:
                preferred.append(column)
        # COMMENTO: Completiamo con altre dimensioni categoriali rilevate automaticamente.
        for column in categorical_candidates:
            # COMMENTO: Rispettiamo il limite richiesto per contenere la lunghezza del report numerico.
            if len(preferred) >= limit:
                break
            # COMMENTO: Evitiamo duplicazioni.
            if column not in preferred:
                preferred.append(column)
        # COMMENTO: Restituiamo l'elenco finale delle dimensioni preferite.
        return preferred[:limit]

    def _build_sheet_cross_aggregate_lines(
        self,
        sheet_name: str,
        df: pd.DataFrame,
        date_columns: List[str],
        numeric_columns: List[str],
        categorical_candidates: List[str],
    ) -> List[str]:
        """Build aggregate lines across the full sheet for date/category/value questions."""
        # COMMENTO: Costruiamo aggregazioni mirate su tutto il foglio per domande tipo data + milestone + importo.
        lines: List[str] = []
        # COMMENTO: Se manca una delle tre dimensioni chiave non possiamo fare aggregazioni incrociate affidabili.
        if not date_columns or not numeric_columns or not categorical_candidates:
            return lines

        # COMMENTO: Cerchiamo la colonna data piu rappresentativa per ricostruire la cronologia economica.
        date_column = _pick_first(date_columns, ["data pagamento", "data", "periodo"], fallback_to_first=False)
        # COMMENTO: Cerchiamo la dimensione che piu probabilmente rappresenta milestone o attivita.
        milestone_column = _pick_first(
            categorical_candidates,
            ["milestone", "linea di attivita", "linea di attività", "codice attivita", "codice attività", "codpag"],
            fallback_to_first=False,
        )
        # COMMENTO: Se non troviamo una vera chiave di milestone, fermiamo questa sezione per evitare aggregazioni ambigue.
        if date_column is None or milestone_column is None:
            return lines

        # COMMENTO: Convertiamo una sola volta la colonna data per riusarci poi in tutte le metriche.
        parsed_dates = self._parse_date_series(df[date_column])
        # COMMENTO: Ordiniamo le metriche numeriche con priorita verso importo richiesto e importo pagato.
        preferred_metrics = self._pick_preferred_numeric_columns(numeric_columns, limit=3)
        # COMMENTO: Puliamo la colonna milestone una sola volta per ottenere etichette consistenti.
        cleaned_milestones = df[milestone_column].fillna("").astype(str).map(_clean_text)

        # COMMENTO: Costruiamo aggregazioni separate per ciascuna metrica economica importante.
        for value_column in preferred_metrics:
            # COMMENTO: Convertiamo la metrica numerica in float dove possibile.
            metric_values = self._series_to_numeric(df[value_column])
            # COMMENTO: Prepariamo un frame di lavoro omogeneo con dimensione, data e valore.
            frame = pd.DataFrame(
                {
                    "__milestone__": cleaned_milestones,
                    "__date__": parsed_dates,
                    "__value__": metric_values,
                }
            )
            # COMMENTO: Manteniamo solo record con milestone valorizzata e valore numerico valido.
            frame = frame[(frame["__milestone__"] != "") & frame["__value__"].notna()].copy()
            # COMMENTO: Se non restano record, saltiamo la metrica corrente.
            if frame.empty:
                continue

            # COMMENTO: Sommiamo tutte le righe del foglio per milestone, cosi il RAG ha una vista completa e non campionata.
            totals_by_milestone = frame.groupby("__milestone__")["__value__"].sum().sort_values(ascending=False)
            # COMMENTO: Se il numero di milestone e contenuto possiamo elencarle tutte, altrimenti mostriamo le principali.
            milestone_limit = len(totals_by_milestone) if len(totals_by_milestone) <= 18 else 12
            # COMMENTO: Serializziamo i risultati in testo compatto ma informativo.
            totals_summary = "; ".join(
                f"{label}: {value:,.2f}" for label, value in totals_by_milestone.head(milestone_limit).items()
            )
            # COMMENTO: Rendiamo esplicito che l'aggregazione usa l'intero foglio e la colonna milestone trovata.
            lines.append(
                f"Foglio {sheet_name}, aggregazione completa su tutte le righe per {milestone_column} e {value_column}: "
                f"{totals_summary}."
            )

            # COMMENTO: Se abbiamo date affidabili, aggiungiamo una vista temporale per milestone utile alle richieste 'alla data'.
            dated_frame = frame.dropna(subset=["__date__"]).copy()
            # COMMENTO: Procediamo solo se esiste una porzione significativa di righe datate.
            if dated_frame.empty:
                continue

            # COMMENTO: Deriviamo l'anno per analisi cronologiche leggere su dataset grandi.
            dated_frame["__year__"] = dated_frame["__date__"].dt.year
            # COMMENTO: Sommiamo il valore per anno e milestone su tutte le righe del foglio.
            yearly = (
                dated_frame.groupby(["__year__", "__milestone__"])["__value__"]
                .sum()
                .reset_index()
                .sort_values(["__year__", "__value__"], ascending=[False, False])
            )
            # COMMENTO: Serializziamo gli ultimi anni disponibili per mantenere i chunk leggibili.
            for year in yearly["__year__"].dropna().astype(int).drop_duplicates().tolist()[:4]:
                # COMMENTO: Selezioniamo le milestone dell'anno corrente ordinate per valore.
                subset_year = yearly[yearly["__year__"] == year]
                # COMMENTO: Convertiamo la graduatoria annuale in una riga testuale compatta.
                year_summary = "; ".join(
                    f"{row['__milestone__']}: {row['__value__']:,.2f}"
                    for _, row in subset_year.head(12).iterrows()
                )
                # COMMENTO: Aggiungiamo la vista annuale, utile per domande con filtro implicito sul tempo.
                lines.append(
                    f"Anno {year}, distribuzione per {milestone_column} su {value_column}: {year_summary}."
                )

            # COMMENTO: Calcoliamo anche l'ultima data disponibile per ogni milestone per rispondere a richieste di stato alla data.
            latest_by_milestone = (
                dated_frame.sort_values("__date__")
                .groupby("__milestone__")
                .agg(
                    __last_date__=("__date__", "max"),
                    __total_value__=("__value__", "sum"),
                    __records__=("__value__", "count"),
                )
                .sort_values(["__last_date__", "__total_value__"], ascending=[False, False])
            )
            # COMMENTO: Limitiamo il dettaglio finale alle milestone piu recenti per contenere la dimensione dei chunk.
            latest_summary = "; ".join(
                f"{label}: totale {row['__total_value__']:,.2f}, ultima data {row['__last_date__'].date().isoformat()}, record {int(row['__records__'])}"
                for label, row in latest_by_milestone.head(12).iterrows()
            )
            # COMMENTO: Questa riga aiuta il modello a formulare sintesi cronologiche affidabili.
            if latest_summary:
                lines.append(
                    f"Stato alla data per {milestone_column} su {value_column}: {latest_summary}."
                )
        # COMMENTO: Restituiamo tutte le righe aggregate full-sheet generate.
        return lines

    def _build_sheet_generic_aggregate_lines(
        self,
        sheet_name: str,
        df: pd.DataFrame,
        date_columns: List[str],
        numeric_columns: List[str],
        categorical_candidates: List[str],
    ) -> List[str]:
        """Build generalized aggregate lines across all relevant category/value/date combinations."""
        # COMMENTO: Questa funzione generalizza le aggregazioni per non dipendere da colonne specifiche come milestone o tipologia.
        lines: List[str] = []
        # COMMENTO: Se manca una delle famiglie di colonne chiave non possiamo produrre aggregazioni robuste.
        if not date_columns or not numeric_columns or not categorical_candidates:
            return lines

        # COMMENTO: Scegliamo la colonna data principale da usare per lo stato cronologico.
        date_column = _pick_first(date_columns, ["data pagamento", "data", "periodo"], fallback_to_first=False)
        # COMMENTO: Senza una data primaria evitiamo viste temporali poco affidabili.
        if date_column is None:
            return lines

        # COMMENTO: Convertiamo la colonna data una sola volta per riutilizzarla su tutte le combinazioni.
        parsed_dates = self._parse_date_series(df[date_column])
        # COMMENTO: Limitiamo le metriche numeriche a quelle piu informative per non far esplodere il numero di chunk.
        preferred_metrics = self._pick_preferred_numeric_columns(numeric_columns, limit=4)
        # COMMENTO: Includiamo piu categorie preferite e poi completiamo con le altre inferite automaticamente.
        preferred_categories = self._pick_preferred_category_columns(categorical_candidates, limit=8)

        # COMMENTO: Produciamo aggregazioni complete per ogni coppia categoria/metrica.
        for category_column in preferred_categories:
            # COMMENTO: Puliamo i valori della categoria per evitare gruppi duplicati dovuti a formattazioni sporche.
            cleaned_categories = df[category_column].fillna("").astype(str).map(_clean_text)
            # COMMENTO: Se la categoria e vuota, la saltiamo.
            if not (cleaned_categories != "").any():
                continue
            # COMMENTO: Iteriamo sulle metriche numeriche prioritarie.
            for value_column in preferred_metrics:
                # COMMENTO: Convertiamo la metrica in valori numerici affidabili.
                metric_values = self._series_to_numeric(df[value_column])
                # COMMENTO: Costruiamo il frame comune per aggregazioni e stato cronologico.
                frame = pd.DataFrame(
                    {
                        "__category__": cleaned_categories,
                        "__date__": parsed_dates,
                        "__value__": metric_values,
                    }
                )
                # COMMENTO: Manteniamo solo righe con categoria valorizzata e valore numerico valido.
                frame = frame[(frame["__category__"] != "") & frame["__value__"].notna()].copy()
                # COMMENTO: Se non ci sono righe utili, saltiamo la combinazione corrente.
                if frame.empty:
                    continue

                # COMMENTO: Calcoliamo il totale aggregato su tutte le righe del foglio.
                totals_by_category = frame.groupby("__category__")["__value__"].sum().sort_values(ascending=False)
                # COMMENTO: Se i gruppi sono pochi li mostriamo tutti, altrimenti mostriamo i primi per rilevanza.
                category_limit = len(totals_by_category) if len(totals_by_category) <= 40 else 12
                # COMMENTO: Convertiamo l'aggregazione in testo leggibile dal retriever.
                totals_summary = "; ".join(
                    f"{label}: {value:,.2f}" for label, value in totals_by_category.head(category_limit).items()
                )
                # COMMENTO: Questa riga rende esplicito che l'aggregazione e stata calcolata su tutto il foglio.
                lines.append(
                    f"Foglio {sheet_name}, aggregazione completa su tutte le righe per {category_column} e {value_column}: "
                    f"{totals_summary}."
                )

                # COMMENTO: Per le richieste 'alla data' manteniamo solo le righe con data valida.
                dated_frame = frame.dropna(subset=["__date__"]).copy()
                # COMMENTO: Se non ci sono date valide evitiamo di emettere righe temporali inutili.
                if dated_frame.empty:
                    continue

                # COMMENTO: Deriviamo l'anno per produrre una distribuzione cronologica sintetica.
                dated_frame["__year__"] = dated_frame["__date__"].dt.year
                # COMMENTO: Sommiamo i valori per anno e categoria.
                yearly = (
                    dated_frame.groupby(["__year__", "__category__"])["__value__"]
                    .sum()
                    .reset_index()
                    .sort_values(["__year__", "__value__"], ascending=[False, False])
                )
                # COMMENTO: Serializziamo solo gli ultimi anni disponibili per contenere la dimensione del contesto.
                for year in yearly["__year__"].dropna().astype(int).drop_duplicates().tolist()[:4]:
                    # COMMENTO: Selezioniamo la distribuzione dell'anno corrente.
                    subset_year = yearly[yearly["__year__"] == year]
                    # COMMENTO: Convertiamo il risultato in una singola riga testuale.
                    year_limit = len(subset_year) if len(subset_year) <= 40 else 12
                    year_summary = "; ".join(
                        f"{row['__category__']}: {row['__value__']:,.2f}"
                        for _, row in subset_year.head(year_limit).iterrows()
                    )
                    # COMMENTO: Questa evidenza supporta domande con riferimento a periodo o andamento.
                    lines.append(
                        f"Anno {year}, distribuzione per {category_column} su {value_column}: {year_summary}."
                    )

                # COMMENTO: Calcoliamo lo stato cumulato all'ultima data disponibile per ogni gruppo.
                latest_by_category = (
                    dated_frame.sort_values("__date__")
                    .groupby("__category__")
                    .agg(
                        __last_date__=("__date__", "max"),
                        __total_value__=("__value__", "sum"),
                        __records__=("__value__", "count"),
                    )
                    .sort_values(["__last_date__", "__total_value__"], ascending=[False, False])
                )
                # COMMENTO: Limitiamo il dettaglio ai gruppi piu rilevanti per non gonfiare troppo i chunk.
                latest_limit = len(latest_by_category) if len(latest_by_category) <= 40 else 12
                latest_summary = "; ".join(
                    f"{label}: totale {row['__total_value__']:,.2f}, ultima data {row['__last_date__'].date().isoformat()}, record {int(row['__records__'])}"
                    for label, row in latest_by_category.head(latest_limit).iterrows()
                )
                # COMMENTO: Questa riga rende interrogabile lo stato alla data per qualunque categoria utile.
                if latest_summary:
                    lines.append(
                        f"Stato alla data per {category_column} su {value_column}: {latest_summary}."
                    )
        # COMMENTO: Restituiamo tutte le righe aggregate generalizzate.
        return lines

    def _build_numeric_report_lines(self, path: Path) -> List[str]:
        """Build the numeric report lines."""
        # COMMENTO: Costruisce numeric report lines.
        sheets = self._read_excel_book(path)
        if not sheets:
            return []
        lines = [f"Rapporto statistico per {path.name}"]
        for sheet_name, df in sheets.items():
            lines.extend(self._build_sheet_numeric_summary(sheet_name, df))
        return [line for line in lines if _clean_text(line)]

    def _build_sheet_aggregate_lines(self, sheet_name: str, df: pd.DataFrame) -> List[str]:
        """Build the sheet aggregate lines."""
        # COMMENTO: Costruisce sheet aggregate lines.
        lines: List[str] = []
        if df.empty:
            return lines

        date_columns = self._infer_date_columns(df)
        numeric_columns = self._infer_numeric_columns(df, excluded=set(date_columns))
        if not numeric_columns:
            return lines

        value_column = _pick_first(
            numeric_columns,
            ["importo richiesto", "importo totale del pagamento", "importo totale", "importo", "totale pagamento", "pagamento", "costo", "spesa"],
        )
        if value_column is None:
            return lines

        date_column = _pick_first(date_columns, ["data pagamento", "data", "periodo"])
        categorical_candidates = self._infer_category_columns(df, excluded=set(date_columns) | set(numeric_columns))
        preferred_categories = self._pick_preferred_category_columns(categorical_candidates, limit=5)

        frame = df.copy()
        frame["__value__"] = self._series_to_numeric(frame[value_column])
        if date_column:
            frame["__date__"] = self._parse_date_series(frame[date_column])
            frame["__year__"] = frame["__date__"].dt.year
        frame = frame.dropna(subset=["__value__"])
        if frame.empty:
            return lines

        total_value = float(frame["__value__"].sum())
        lines.append(f"Sheet {sheet_name}: metrica principale per aggregazioni = {value_column}; totale osservato {total_value:,.2f}.")

        if "__year__" in frame.columns:
            year_totals = frame.dropna(subset=["__year__"]).groupby("__year__")["__value__"].sum().sort_index()
            if not year_totals.empty:
                years_summary = "; ".join(f"{int(year)}: {value:,.2f}" for year, value in year_totals.tail(5).items())
                lines.append(f"Distribuzione annuale su {value_column}: {years_summary}.")

                for year in year_totals.index[-4:]:
                    subset_year = frame[frame["__year__"] == year]
                    for category in preferred_categories[:2]:
                        grouped = (
                            pd.DataFrame({
                                category: subset_year[category].fillna("").astype(str).map(_clean_text),
                                "__value__": subset_year["__value__"],
                            })
                            .query(f"`{category}` != ''")
                            .groupby(category)["__value__"]
                            .sum()
                            .sort_values(ascending=False)
                        )
                        if grouped.empty:
                            continue
                        leaders = "; ".join(f"{label}: {value:,.2f}" for label, value in grouped.head(5).items())
                        lines.append(
                            f"Anno {int(year)}, top {category} per {value_column}: {leaders}."
                        )

                    all_columns = list(df.columns)
                    subject_column = _pick_first(all_columns, ["soggetto"], fallback_to_first=False)
                    role_column = _pick_first(all_columns, ["ruolo"], fallback_to_first=False)
                    activity_column = _pick_first(all_columns, ["tipologia di attivita"], fallback_to_first=False)
                    line_column = _pick_first(all_columns, ["linea di attivita"], fallback_to_first=False)
                    if subject_column:
                        top_subjects = (
                            pd.DataFrame({
                                subject_column: subset_year[subject_column].fillna("").astype(str).map(_clean_text),
                                "__value__": subset_year["__value__"],
                            })
                            .query(f"`{subject_column}` != ''")
                            .groupby(subject_column)["__value__"]
                            .sum()
                            .sort_values(ascending=False)
                            .head(5)
                        )
                        for subject_label in top_subjects.index.tolist():
                            subject_rows = subset_year[
                                subset_year[subject_column].fillna("").astype(str).map(_clean_text) == subject_label
                            ].copy()
                            detail_parts: List[str] = []
                            if role_column:
                                top_roles = (
                                    pd.DataFrame({
                                        role_column: subject_rows[role_column].fillna("").astype(str).map(_clean_text),
                                        "__value__": subject_rows["__value__"],
                                    })
                                    .query(f"`{role_column}` != ''")
                                    .groupby(role_column)["__value__"]
                                    .sum()
                                    .sort_values(ascending=False)
                                    .head(3)
                                )
                                if not top_roles.empty:
                                    detail_parts.append(
                                        "ruoli prevalenti: " + "; ".join(
                                            f"{label}: {value:,.2f}" for label, value in top_roles.items()
                                        )
                                    )
                            if activity_column:
                                top_activities = (
                                    pd.DataFrame({
                                        activity_column: subject_rows[activity_column].fillna("").astype(str).map(_clean_text),
                                        "__value__": subject_rows["__value__"],
                                    })
                                    .query(f"`{activity_column}` != ''")
                                    .groupby(activity_column)["__value__"]
                                    .sum()
                                    .sort_values(ascending=False)
                                    .head(3)
                                )
                                if not top_activities.empty:
                                    detail_parts.append(
                                        "tipologie di attivita prevalenti: " + "; ".join(
                                            f"{label}: {value:,.2f}" for label, value in top_activities.items()
                                        )
                                    )
                            if line_column:
                                top_lines = (
                                    pd.DataFrame({
                                        line_column: subject_rows[line_column].fillna("").astype(str).map(_clean_text),
                                        "__value__": subject_rows["__value__"],
                                    })
                                    .query(f"`{line_column}` != ''")
                                    .groupby(line_column)["__value__"]
                                    .sum()
                                    .sort_values(ascending=False)
                                    .head(3)
                                )
                                if not top_lines.empty:
                                    detail_parts.append(
                                        "linee di attivita prevalenti: " + "; ".join(
                                            f"{label}: {value:,.2f}" for label, value in top_lines.items()
                                        )
                                    )
                            if detail_parts:
                                lines.append(
                                    f"Anno {int(year)}, dettaglio soggetto {subject_label}: " + " | ".join(detail_parts) + "."
                                )

        for category in preferred_categories[:5]:
            grouped = (
                pd.DataFrame({
                    category: frame[category].fillna("").astype(str).map(_clean_text),
                    "__value__": frame["__value__"],
                })
                .query(f"`{category}` != ''")
                .groupby(category)["__value__"]
                .sum()
                .sort_values(ascending=False)
            )
            if grouped.empty:
                continue
            # COMMENTO: Se la cardinalita e contenuta, esponiamo tutti i gruppi; altrimenti mostriamo i piu rilevanti.
            limit = len(grouped) if len(grouped) <= 40 else 12
            # COMMENTO: Serializziamo l'aggregazione in forma leggibile per il retriever e per il modello finale.
            leaders = "; ".join(f"{label}: {value:,.2f}" for label, value in grouped.head(limit).items())
            lines.append(f"Top {category} complessivi per {value_column}: {leaders}.")
        lines.extend(
            self._build_sheet_generic_aggregate_lines(
                sheet_name=sheet_name,
                df=df,
                date_columns=date_columns,
                numeric_columns=numeric_columns,
                categorical_candidates=categorical_candidates,
            )
        )
        return lines

    def _build_sheet_numeric_summary(self, sheet_name: str, df: pd.DataFrame) -> List[str]:
        """Build the sheet numeric summary."""
        # COMMENTO: Costruisce sheet numeric summary.
        lines = [f"Foglio {sheet_name}: {len(df)} righe, {len(df.columns)} colonne."]
        if df.empty:
            lines.append("Nessun dato utile nel foglio.")
            return lines

        date_columns = self._infer_date_columns(df)
        numeric_columns = self._infer_numeric_columns(df, excluded=set(date_columns))
        category_columns = self._infer_category_columns(df, excluded=set(date_columns) | set(numeric_columns))
        primary_value_column = _pick_first(
            numeric_columns,
            ["importo richiesto", "importo totale del pagamento", "importo totale", "importo", "totale pagamento", "pagamento", "costo", "spesa"],
        )

        if date_columns:
            parsed = self._parse_date_series(df[date_columns[0]])
            valid_dates = parsed.dropna()
            if not valid_dates.empty:
                lines.append(
                    "Periodo osservato: "
                    f"{valid_dates.min().date().isoformat()} -> {valid_dates.max().date().isoformat()}."
                )

        if numeric_columns:
            for column in numeric_columns[:4]:
                values = self._series_to_numeric(df[column]).dropna()
                if values.empty:
                    continue
                lines.append(
                    f"Colonna numerica {column}: totale {values.sum():,.2f}; media {values.mean():,.2f}; "
                    f"min {values.min():,.2f}; max {values.max():,.2f}."
                )

        trend_column = primary_value_column or (numeric_columns[0] if numeric_columns else None)
        if date_columns and trend_column:
            parsed = self._parse_date_series(df[date_columns[0]])
            trend_frame = pd.DataFrame(
                {
                    "__date__": parsed,
                    "__value__": self._series_to_numeric(df[trend_column]),
                }
            ).dropna()
            if not trend_frame.empty:
                aggregated = trend_frame.groupby(trend_frame["__date__"].dt.to_period("M"))["__value__"].sum()
                if len(aggregated) >= 2:
                    first_value = float(aggregated.iloc[0])
                    last_value = float(aggregated.iloc[-1])
                    delta = last_value - first_value
                    direction = "crescente" if delta > 0 else "decrescente" if delta < 0 else "stabile"
                    lines.append(
                        f"Tendenza mensile su {trend_column}: andamento {direction}, "
                        f"da {first_value:,.2f} a {last_value:,.2f}."
                    )
                    if len(aggregated) >= 3:
                        step = float(aggregated.diff().dropna().tail(3).mean())
                        forecast = max(0.0, last_value + step)
                        next_period = (aggregated.index[-1] + 1).strftime("%Y-%m")
                        lines.append(
                            f"Stima prudenziale per {next_period} su {trend_column}: {forecast:,.2f} "
                            "(estrapolazione lineare semplice)."
                        )

        preferred_numeric_columns = self._pick_preferred_numeric_columns(numeric_columns, limit=4)
        preferred_category_columns = self._pick_preferred_category_columns(category_columns, limit=5)

        if preferred_category_columns and preferred_numeric_columns:
            cat = preferred_category_columns[0]
            val = preferred_numeric_columns[0]
            ranked = (
                pd.DataFrame({cat: df[cat].fillna("").astype(str).map(_clean_text), val: self._series_to_numeric(df[val])})
                .dropna()
                .query(f"`{cat}` != ''")
                .groupby(cat)[val]
                .sum()
                .sort_values(ascending=False)
            )
            if not ranked.empty:
                top_items = [f"{idx}: {value:,.2f}" for idx, value in ranked.head(3).items()]
                lines.append(f"Top categorie per {val}: " + "; ".join(top_items) + ".")

        if not numeric_columns:
            lines.append("Nessuna colonna numerica affidabile rilevata automaticamente.")
        lines.extend(self._build_sheet_aggregate_lines(sheet_name, df))
        return lines

    def _build_xlsx_row_text(self, sheet_name: str, df: pd.DataFrame, row_idx: int) -> str:
        """Build the xlsx row text."""
        # COMMENTO: Costruisce xlsx row text.
        row = df.iloc[row_idx].fillna("")
        pairs = []
        for column, value in row.items():
            cleaned = _clean_text(value)
            if cleaned:
                pairs.append(f"{column}: {cleaned}")
        body = "; ".join(pairs[:18])
        return f"Foglio {sheet_name}, record {row_idx + 1}. {body}"

    def _build_xlsx_chunks(self, path: Path, doc_mode: str) -> List[UserChunk]:
        """Build the xlsx chunks."""
        # COMMENTO: Costruisce xlsx chunks.
        rel = path.relative_to(self.root_dir).as_posix()
        sheets = self._read_excel_book(path)
        chunks: List[UserChunk] = []

        if doc_mode in {"textual", "hybrid"}:
            preview_text = self._extract_xlsx_preview_text(path)
            for idx, chunk in enumerate(self._chunk_text(preview_text, chunk_size=1200, overlap=180), start=1):
                content = _clean_text(chunk)
                if not content:
                    continue
                chunks.append(
                    UserChunk(
                        content=content,
                        document_name=path.name,
                        source=str(path.resolve()),
                        relative_path=rel,
                        id=f"{path.stem}-xlsx-text-{idx}",
                        token_set=frozenset(_tokenize(f"{content} {path.name} {rel}")),
                        analysis_mode=doc_mode,
                        content_kind="text",
                    )
                )

            text_index = 0
            for sheet_name, df in sheets.items():
                for row_idx in range(min(len(df), 80)):
                    row_text = self._build_xlsx_row_text(sheet_name, df, row_idx)
                    content = _clean_text(row_text)
                    if not content:
                        continue
                    text_index += 1
                    chunks.append(
                        UserChunk(
                            content=content,
                            document_name=path.name,
                            source=str(path.resolve()),
                            relative_path=rel,
                            id=f"{path.stem}-xlsx-row-{text_index}",
                            token_set=frozenset(_tokenize(f"{content} {path.name} {sheet_name} {rel}")),
                            analysis_mode=doc_mode,
                            content_kind="text",
                        )
                    )

        if doc_mode in {"numeric", "hybrid"}:
            report_text = "\n".join(self._build_numeric_report_lines(path))
            for idx, chunk in enumerate(self._chunk_text(report_text, chunk_size=1200, overlap=160), start=1):
                content = _clean_text(chunk)
                if not content:
                    continue
                chunks.append(
                    UserChunk(
                        content=content,
                        document_name=path.name,
                        source=str(path.resolve()),
                        relative_path=rel,
                        id=f"{path.stem}-xlsx-num-{idx}",
                        token_set=frozenset(_tokenize(f"{content} {path.name} {rel}")),
                        analysis_mode=doc_mode,
                        content_kind="numeric",
                    )
                )
        return chunks

    def _build_signature(self, selected: List[Path]) -> str:
        """Build the signature."""
        # COMMENTO: Costruisce signature.
        parts = []
        for p in selected:
            st = p.stat()
            rel = p.relative_to(self.root_dir).as_posix()
            mode = self.get_doc_mode(rel)
            parts.append(f"{rel}:{mode}:{st.st_mtime_ns}:{st.st_size}")
        return "|".join(parts)

    def _get_selected_docs(self, analysis_mode: str = "hybrid", enabled_paths: Optional[Set[str]] = None) -> List[Path]:
        """Return the selected docs."""
        # COMMENTO: Restituisce selected docs.
        allowed_doc_modes = MODE_COMPATIBILITY.get(analysis_mode, MODE_COMPATIBILITY["hybrid"])
        all_docs = [
            p
            for p in sorted(self.root_dir.rglob("*"))
            if p.is_file() and p.suffix.lower() in {".pdf", ".txt", ".xlsx"}
        ]
        enabled = enabled_paths if enabled_paths is not None else self.get_enabled_docs()
        selected = []
        for p in all_docs:
            rel = p.relative_to(self.root_dir).as_posix()
            if enabled and rel not in enabled:
                continue
            if self.get_doc_mode(rel) not in allowed_doc_modes:
                continue
            selected.append(p)
        return selected

    def _get_doc_chunks(self, analysis_mode: str = "hybrid", enabled_paths: Optional[Set[str]] = None) -> List[UserChunk]:
        """Return the doc chunks."""
        # COMMENTO: Restituisce doc chunks.
        selected = self._get_selected_docs(analysis_mode=analysis_mode, enabled_paths=enabled_paths)
        enabled_signature = ",".join(sorted(enabled_paths or []))
        signature = self._build_signature(selected) + f"|mode:{analysis_mode}|enabled:{enabled_signature}"
        if self._doc_chunks is not None and signature == self._index_signature:
            return self._doc_chunks

        chunks: List[UserChunk] = []
        for p in selected:
            rel = p.relative_to(self.root_dir).as_posix()
            doc_mode = self.get_doc_mode(rel)
            if p.suffix.lower() == ".xlsx":
                chunks.extend(self._build_xlsx_chunks(p, doc_mode))
                continue
            text = self._extract_text(p)
            if not text:
                continue
            for idx, chunk in enumerate(self._chunk_text(text), start=1):
                content = _clean_text(chunk)
                if not content:
                    continue
                token_set = frozenset(_tokenize(f"{content} {p.name} {rel}"))
                chunks.append(
                    UserChunk(
                        content=content,
                        document_name=p.name,
                        source=str(p.resolve()),
                        relative_path=rel,
                        id=f"{p.stem}-{idx}",
                        token_set=token_set,
                        analysis_mode=doc_mode,
                        content_kind="text",
                    )
                )
        self._doc_chunks = chunks
        self._index_signature = signature
        self._persistent_index.ensure_index(
            index_name="user_library",
            signature=signature,
            chunks=[
                PersistedChunk(
                    chunk_id=item.id,
                    content=item.content,
                    document_name=item.document_name,
                    source=item.source,
                    metadata={
                        "relative_path": item.relative_path,
                        "analysis_mode": item.analysis_mode,
                        "content_kind": item.content_kind,
                    },
                )
                for item in chunks
            ],
        )
        return chunks

    def semantic_search(
        self,
        query_text: str,
        top_k: int = 8,
        analysis_mode: str = "hybrid",
        relative_path: Optional[str] = None,
        relative_paths: Optional[List[str]] = None,
        enabled_paths: Optional[Set[str]] = None,
    ) -> List[Dict[str, Any]]:
        """Run semantic retrieval and return normalized results."""
        # COMMENTO: Esegue una ricerca semantica su search.
        chunks = self._get_doc_chunks(analysis_mode=analysis_mode, enabled_paths=enabled_paths)
        allowed_kinds = KIND_COMPATIBILITY.get(analysis_mode, KIND_COMPATIBILITY["hybrid"])
        selected_rel = _safe_rel(relative_path or "")
        selected_rels = {_safe_rel(item) for item in (relative_paths or []) if _safe_rel(item)}
        chunk_index = {chunk.id: chunk for chunk in chunks}
        filtered_chunks = [
            chunk
            for chunk in chunks
            if (
                chunk.content_kind in allowed_kinds
                and (not selected_rel or chunk.relative_path == selected_rel)
                and (not selected_rels or chunk.relative_path in selected_rels)
            )
        ]
        terms = set(_tokenize(query_text))
        q = _clean_text(query_text).lower()

        persisted_hits = self._persistent_index.search(
            index_name="user_library",
            signature=self._index_signature,
            query_text=query_text,
            top_k=max(top_k * 3, 18),
            predicate=lambda item: (
                (not selected_rel or str(item.metadata.get("relative_path") or "") == selected_rel)
                and (not selected_rels or str(item.metadata.get("relative_path") or "") in selected_rels)
                and str(item.metadata.get("content_kind") or "text") in allowed_kinds
            ),
        )
        scored: List[tuple[float, UserChunk]] = []
        for vector_score, item in persisted_hits:
            chunk = chunk_index.get(str(item.chunk_id))
            if chunk is None:
                continue
            overlap = len(terms & chunk.token_set) if terms else 0
            phrase_bonus = 3 if q and q in chunk.content.lower() else 0
            title_bonus = sum(2 for t in terms if t in chunk.document_name.lower())
            kind_bonus = 1.25 if analysis_mode == chunk.content_kind else 0.0
            numeric_hint_bonus = 0.0
            if analysis_mode in {"numeric", "hybrid"} and any(term in q for term in ["totale", "media", "trend", "spesa", "forecast", "stima", "costo"]):
                numeric_hint_bonus = 1.0 if chunk.content_kind == "numeric" else 0.0
            score = float(vector_score * 4.0) + overlap + phrase_bonus + title_bonus + kind_bonus + numeric_hint_bonus
            if analysis_mode in {"numeric", "hybrid"} and any(
                term in q for term in ["milestone", "milestones", "linea", "tipologia", "attivita", "attività", "richiesto", "data"]
            ):
                if any(term in chunk.content.lower() for term in ["milestone", "linea di attivita", "linea di attività", "tipologia di attivita", "tipologia di attività", "importo richiesto", "stato alla data", "aggregazione completa"]):
                    score += 1.5
            if terms and score <= 0:
                continue
            scored.append((float(score), chunk))

        if not scored:
            scored = [(0.1, c) for c in filtered_chunks[: max(3, top_k)]]

        scored.sort(key=lambda item: item[0], reverse=True)
        out: List[Dict[str, Any]] = []
        for rank, (score, chunk) in enumerate(scored[: max(1, top_k)], start=1):
            out.append(
                {
                    "content": chunk.content,
                    "document_name": chunk.document_name,
                    "source": chunk.source,
                    "relative_path": chunk.relative_path,
                    "id": chunk.id,
                    "relevance_score": round(score + (1.0 / rank), 4),
                    "analysis_mode": chunk.analysis_mode,
                    "analysis_mode_label": self.get_analysis_label(chunk.analysis_mode),
                    "content_kind": chunk.content_kind,
                }
            )
        return out

    def warm_search_index(self, rag_profile: str = "library") -> None:
        # COMMENTO: Precarica search index.
        enabled_paths = self.get_competenze_enabled_docs() if str(rag_profile or "").strip().lower() == "competenze" else self.get_enabled_docs()
        for mode in ("textual", "numeric", "hybrid"):
            self._get_doc_chunks(analysis_mode=mode, enabled_paths=enabled_paths)
