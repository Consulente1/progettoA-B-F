from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable

import numpy as np
import xxhash


def _clean_text(value: Any) -> str:
    text = "" if value is None else str(value)
    text = text.replace("_x000D_", "\n").replace("\xa0", " ")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _tokenize(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]{2,}", _clean_text(text).lower())


@dataclass
class PersistedChunk:
    chunk_id: str
    content: str
    document_name: str
    source: str
    metadata: dict[str, Any]


class PersistentRagIndex:
    """Disk-backed hashed vector index for local RAG corpora."""

    def __init__(self, cache_dir: str = ".cache", dimensions: int = 768) -> None:
        self.root_dir = Path(cache_dir) / "rag_indexes"
        self.root_dir.mkdir(parents=True, exist_ok=True)
        self.dimensions = max(128, int(dimensions))
        self._memory_cache: dict[str, dict[str, Any]] = {}

    def _paths(self, index_name: str) -> dict[str, Path]:
        safe_name = re.sub(r"[^a-z0-9_.-]+", "_", str(index_name or "").strip().lower()) or "default"
        base = self.root_dir / safe_name
        base.mkdir(parents=True, exist_ok=True)
        return {
            "base": base,
            "manifest": base / "manifest.json",
            "matrix": base / "matrix.npy",
            "records": base / "records.json",
            "vocab": base / "vocab.json",
        }

    def _chunk_cache_dir(self, cache_name: str) -> Path:
        safe_name = re.sub(r"[^a-z0-9_.-]+", "_", str(cache_name or "").strip().lower()) or "default"
        target = self.root_dir / f"{safe_name}_chunks"
        target.mkdir(parents=True, exist_ok=True)
        return target

    def has_signature(self, index_name: str, signature: str) -> bool:
        paths = self._paths(index_name)
        manifest_path = paths["manifest"]
        if not manifest_path.exists():
            return False
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except Exception:
            return False
        return str(manifest.get("signature") or "") == str(signature or "")

    def load_chunk_cache(self, cache_name: str, cache_key: str) -> list[PersistedChunk] | None:
        safe_key = re.sub(r"[^a-z0-9_.-]+", "_", str(cache_key or "").strip().lower()) or "entry"
        target = self._chunk_cache_dir(cache_name) / f"{safe_key}.json"
        if not target.exists():
            return None
        try:
            payload = json.loads(target.read_text(encoding="utf-8"))
        except Exception:
            return None
        return [
            PersistedChunk(
                chunk_id=str(item.get("chunk_id") or ""),
                content=str(item.get("content") or ""),
                document_name=str(item.get("document_name") or ""),
                source=str(item.get("source") or ""),
                metadata=dict(item.get("metadata") or {}),
            )
            for item in payload
        ]

    def save_chunk_cache(self, cache_name: str, cache_key: str, chunks: Iterable[PersistedChunk]) -> None:
        safe_key = re.sub(r"[^a-z0-9_.-]+", "_", str(cache_key or "").strip().lower()) or "entry"
        target = self._chunk_cache_dir(cache_name) / f"{safe_key}.json"
        target.write_text(
            json.dumps(
                [
                    {
                        "chunk_id": item.chunk_id,
                        "content": item.content,
                        "document_name": item.document_name,
                        "source": item.source,
                        "metadata": item.metadata,
                    }
                    for item in chunks
                ],
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

    def _hash_bucket(self, token: str) -> tuple[int, float]:
        digest = xxhash.xxh64(token).intdigest()
        bucket = int(digest % self.dimensions)
        sign = 1.0 if ((digest >> 8) & 1) == 0 else -1.0
        return bucket, sign

    def _build_matrix(self, chunks: list[PersistedChunk]) -> tuple[np.ndarray, dict[str, float]]:
        if not chunks:
            return np.zeros((0, self.dimensions), dtype=np.float32), {}

        doc_freq: dict[str, int] = {}
        tokenized_chunks: list[list[str]] = []
        for chunk in chunks:
            tokens = _tokenize(chunk.content)
            tokenized_chunks.append(tokens)
            for token in set(tokens):
                doc_freq[token] = doc_freq.get(token, 0) + 1

        total_docs = len(chunks)
        idf = {
            token: math.log((1.0 + total_docs) / (1.0 + count)) + 1.0
            for token, count in doc_freq.items()
        }

        matrix = np.zeros((len(chunks), self.dimensions), dtype=np.float32)
        for row_idx, tokens in enumerate(tokenized_chunks):
            if not tokens:
                continue
            term_freq: dict[str, int] = {}
            for token in tokens:
                term_freq[token] = term_freq.get(token, 0) + 1
            for token, count in term_freq.items():
                bucket, sign = self._hash_bucket(token)
                matrix[row_idx, bucket] += float(count) * float(idf.get(token, 1.0)) * sign
            norm = float(np.linalg.norm(matrix[row_idx]))
            if norm > 0:
                matrix[row_idx] /= norm

        return matrix, idf

    def _vectorize_query(self, query_text: str, idf: dict[str, float]) -> np.ndarray:
        vector = np.zeros((self.dimensions,), dtype=np.float32)
        tokens = _tokenize(query_text)
        if not tokens:
            return vector
        term_freq: dict[str, int] = {}
        for token in tokens:
            term_freq[token] = term_freq.get(token, 0) + 1
        for token, count in term_freq.items():
            bucket, sign = self._hash_bucket(token)
            vector[bucket] += float(count) * float(idf.get(token, 1.0)) * sign
        norm = float(np.linalg.norm(vector))
        if norm > 0:
            vector /= norm
        return vector

    def ensure_index(self, index_name: str, signature: str, chunks: Iterable[PersistedChunk]) -> None:
        records = list(chunks)
        paths = self._paths(index_name)
        manifest_path = paths["manifest"]
        cached_manifest: dict[str, Any] = {}
        if manifest_path.exists():
            try:
                cached_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            except Exception:
                cached_manifest = {}

        if cached_manifest.get("signature") == signature:
            cache_entry = self._memory_cache.get(index_name)
            if cache_entry and cache_entry.get("signature") == signature:
                return
            self._memory_cache[index_name] = self._load_index(index_name)
            return

        matrix, idf = self._build_matrix(records)
        np.save(paths["matrix"], matrix, allow_pickle=False)
        paths["records"].write_text(
            json.dumps(
                [
                    {
                        "chunk_id": item.chunk_id,
                        "content": item.content,
                        "document_name": item.document_name,
                        "source": item.source,
                        "metadata": item.metadata,
                    }
                    for item in records
                ],
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        paths["vocab"].write_text(json.dumps(idf, ensure_ascii=False), encoding="utf-8")
        manifest_path.write_text(
            json.dumps(
                {
                    "signature": signature,
                    "dimensions": self.dimensions,
                    "chunk_count": len(records),
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        self._memory_cache[index_name] = {
            "signature": signature,
            "matrix": matrix,
            "records": records,
            "idf": idf,
        }

    def _load_index(self, index_name: str) -> dict[str, Any]:
        paths = self._paths(index_name)
        manifest = json.loads(paths["manifest"].read_text(encoding="utf-8"))
        raw_records = json.loads(paths["records"].read_text(encoding="utf-8"))
        idf = json.loads(paths["vocab"].read_text(encoding="utf-8"))
        records = [
            PersistedChunk(
                chunk_id=str(item.get("chunk_id") or ""),
                content=str(item.get("content") or ""),
                document_name=str(item.get("document_name") or ""),
                source=str(item.get("source") or ""),
                metadata=dict(item.get("metadata") or {}),
            )
            for item in raw_records
        ]
        return {
            "signature": str(manifest.get("signature") or ""),
            "matrix": np.load(paths["matrix"], allow_pickle=False),
            "records": records,
            "idf": {str(key): float(value) for key, value in idf.items()},
        }

    def search(
        self,
        index_name: str,
        signature: str,
        query_text: str,
        top_k: int = 8,
        predicate: Callable[[PersistedChunk], bool] | None = None,
    ) -> list[tuple[float, PersistedChunk]]:
        cache_entry = self._memory_cache.get(index_name)
        if cache_entry is None or cache_entry.get("signature") != signature:
            cache_entry = self._load_index(index_name)
            self._memory_cache[index_name] = cache_entry

        matrix = cache_entry["matrix"]
        records: list[PersistedChunk] = cache_entry["records"]
        if len(records) == 0 or matrix.shape[0] == 0:
            return []

        query_vector = self._vectorize_query(query_text, cache_entry["idf"])
        if float(np.linalg.norm(query_vector)) <= 0:
            return []

        scores = matrix @ query_vector
        ranked_indices = np.argsort(scores)[::-1]
        results: list[tuple[float, PersistedChunk]] = []
        for idx in ranked_indices.tolist():
            score = float(scores[idx])
            if score <= 0:
                continue
            chunk = records[idx]
            if predicate is not None and not predicate(chunk):
                continue
            results.append((score, chunk))
            if len(results) >= max(1, int(top_k)):
                break
        return results

    def drop_memory_cache(self, index_name: str | None = None) -> None:
        if index_name is None:
            self._memory_cache.clear()
            return
        self._memory_cache.pop(index_name, None)
