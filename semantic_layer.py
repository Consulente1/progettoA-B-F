from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def _clean_text(value: Any) -> str:
    text = "" if value is None else str(value)
    return " ".join(text.replace("\r", " ").replace("\n", " ").split()).strip()


def _normalize_source_key(value: Any) -> str:
    return str(value or "").strip().replace("\\", "/")


def _normalize_string_list(values: Any) -> list[str]:
    if not isinstance(values, list):
        return []
    cleaned: list[str] = []
    for item in values:
        value = _clean_text(item)
        if value and value not in cleaned:
            cleaned.append(value)
    return cleaned


class SemanticLayerStore:
    def __init__(self, cache_dir: str = ".cache") -> None:
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.registry_path = self.cache_dir / "semantic_layer_registry.json"

    def _default_payload(self) -> dict[str, Any]:
        return {"document_configs": {}, "groups": {}}

    def _read(self) -> dict[str, Any]:
        if not self.registry_path.exists():
            return self._default_payload()
        try:
            payload = json.loads(self.registry_path.read_text(encoding="utf-8"))
            if not isinstance(payload, dict):
                return self._default_payload()
            payload.setdefault("document_configs", {})
            payload.setdefault("groups", {})
            if not isinstance(payload["document_configs"], dict):
                payload["document_configs"] = {}
            if not isinstance(payload["groups"], dict):
                payload["groups"] = {}
            return payload
        except Exception:
            return self._default_payload()

    def _write(self, payload: dict[str, Any]) -> None:
        self.registry_path.write_text(json.dumps(payload, ensure_ascii=True, indent=2), encoding="utf-8")

    def _extract_profile_config(self, raw_config: dict[str, Any], profile: str) -> dict[str, Any] | None:
        if not isinstance(raw_config, dict):
            return None
        profiles = raw_config.get("profiles")
        if isinstance(profiles, dict):
            selected = profiles.get(profile)
            if isinstance(selected, dict):
                return selected
            return None
        # Backward compatibility: legacy flat configs are treated as competenze configs.
        if profile == "competenze":
            return raw_config
        return None

    def list_document_configs(self, profile: str = "competenze") -> dict[str, dict[str, Any]]:
        payload = self._read()
        out: dict[str, dict[str, Any]] = {}
        for raw_key, raw_config in payload.get("document_configs", {}).items():
            key = _normalize_source_key(raw_key)
            selected = self._extract_profile_config(raw_config, profile)
            if not key or not isinstance(selected, dict):
                continue
            out[key] = self.normalize_config(selected, source_key=key, profile=profile)
        return out

    def get_document_config(self, source_key: str, profile: str = "competenze") -> dict[str, Any] | None:
        key = _normalize_source_key(source_key)
        if not key:
            return None
        return self.list_document_configs(profile=profile).get(key)

    def save_document_config(self, source_key: str, config: dict[str, Any], profile: str = "competenze") -> dict[str, Any]:
        key = _normalize_source_key(source_key)
        if not key:
            raise ValueError("Source key non valido.")
        payload = self._read()
        payload.setdefault("document_configs", {})
        current = payload["document_configs"].get(key)
        profiles = {}
        if isinstance(current, dict) and isinstance(current.get("profiles"), dict):
            profiles = dict(current.get("profiles") or {})
        elif isinstance(current, dict):
            profiles["competenze"] = self.normalize_config(current, source_key=key, profile="competenze")
        profiles[profile] = self.normalize_config(config, source_key=key, profile=profile)
        payload["document_configs"][key] = {"profiles": profiles}
        self._write(payload)
        return dict(profiles[profile])

    def normalize_config(self, config: dict[str, Any] | None, source_key: str = "", profile: str = "competenze") -> dict[str, Any]:
        raw = config or {}
        return {
            "source_key": _normalize_source_key(source_key or raw.get("source_key")),
            "profile": _clean_text(raw.get("profile")) or profile,
            "source_kind": _clean_text(raw.get("source_kind")) or "document",
            "primary_topic": _clean_text(raw.get("primary_topic") or raw.get("primary_cluster")),
            "secondary_topics": _normalize_string_list(raw.get("secondary_topics") or raw.get("secondary_clusters")),
            "selected_sheet": _clean_text(raw.get("selected_sheet")),
            "grouping_column": _clean_text(raw.get("grouping_column") or raw.get("cluster_column")),
            "item_column": _clean_text(raw.get("item_column") or raw.get("technology_column")),
            "entity_column": _clean_text(raw.get("entity_column")),
            "detail_column": _clean_text(raw.get("detail_column") or raw.get("text_column")),
            "notes": _clean_text(raw.get("notes")),
            "configured": bool(_clean_text(raw.get("primary_topic") or raw.get("primary_cluster")) or _clean_text(raw.get("selected_sheet")) or _clean_text(raw.get("grouping_column") or raw.get("cluster_column"))),
        }
