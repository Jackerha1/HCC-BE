"""Calls to the workspace's embedding and rerank models through the plugin daemon, and the
embedding cache (table `embeddings`, one vector per model, provider and text hash)."""

import hashlib
import pickle
from dataclasses import dataclass

import numpy as np

from apps.datasets.models import Embedding
from apps.models import providers as P
from apps.models import runtime
from apps.plugins import daemon
from core.errors import ApiError


class ModelUnavailable(ApiError):
    def __init__(self, message: str):
        super().__init__(400, "invalid_param", message)


def text_hash(text: str) -> str:
    """Hash of a chunk as Dify writes it (index_node_hash, doc_hash, embedding cache key)."""
    return hashlib.sha256(f"{text}None".encode()).hexdigest()


@dataclass
class ModelRef:
    tenant_id: str
    provider: str
    model: str
    model_type: str

    def _entry(self):
        entry = P.find(self.tenant_id, self.provider or "")
        if entry is None:
            raise ModelUnavailable(f"Provider {self.provider} does not exist.")
        credentials = runtime.credentials_for(self.tenant_id, entry, self.model, self.model_type)
        if credentials is None:
            raise ModelUnavailable(f"Model {self.model} credentials is not initialized.")
        return entry, credentials

    def max_chunks(self) -> int:
        """Texts per embedding call: the model schema's max_chunks (32 for the parity provider), 1 when
        the schema has none. Dify 1.20.0 sends at most that many (flow j); one call with a whole document
        can bring the plugin down ("plugin instance stopped", flow b)."""
        entry, credentials = self._entry()
        schema = runtime.model_schema(self.tenant_id, entry, self.model, self.model_type, credentials) or {}
        try:
            return max(1, int((schema.get("model_properties") or {}).get("max_chunks") or 1))
        except (TypeError, ValueError):
            return 1

    def _invoke(self, path: str, data: dict):
        from apps.plugins.inner import plugin_user

        entry, credentials = self._entry()
        payload = {
            "user_id": plugin_user(self.tenant_id, None),
            "data": {"provider": entry.short, "model_type": self.model_type, "model": self.model, "credentials": credentials, **data},
        }
        chunks = list(
            daemon.stream(
                self.tenant_id,
                f"dispatch/{path}",
                payload,
                plugin_id=entry.plugin_id,
                plugin_unique_identifier=entry.plugin_unique_identifier,
            )
        )
        return chunks[-1] if chunks else {}


def _normalized(vector) -> list[float]:
    array = np.asarray(vector, dtype=float)
    norm = np.linalg.norm(array)
    return (array / norm).tolist() if norm else array.tolist()


class _ListUnpickler(pickle.Unpickler):
    def find_class(self, module, name):  # only lists of floats are ever stored
        raise pickle.UnpicklingError(f"refused {module}.{name}")


def _load(blob: bytes) -> list[float]:
    import io

    return _ListUnpickler(io.BytesIO(bytes(blob))).load()


def embed_documents(ref: ModelRef, texts: list[str]) -> list[list[float]]:
    """Vectors of chunk texts, from the cache when present; new vectors are cached."""
    hashes = [text_hash(t) for t in texts]
    cached = {
        row.hash: _load(bytes(row.embedding))
        for row in Embedding.objects.filter(model_name=ref.model, provider_name=ref.provider, hash__in=set(hashes))
    }
    missing = [i for i, h in enumerate(hashes) if h not in cached]
    size = ref.max_chunks() if missing else 1
    for start in range(0, len(missing), size):
        batch = missing[start : start + size]
        result = ref._invoke("text_embedding/invoke", {"texts": [texts[i] for i in batch], "input_type": "document"})
        vectors = result.get("embeddings") or []
        if len(vectors) != len(batch):
            raise ModelUnavailable("embedding model returned a wrong number of vectors")
        for index, vector in zip(batch, vectors, strict=True):
            vector = _normalized(vector)
            if hashes[index] not in cached:
                Embedding.objects.get_or_create(
                    model_name=ref.model,
                    provider_name=ref.provider,
                    hash=hashes[index],
                    defaults={"embedding": pickle.dumps(vector, protocol=pickle.HIGHEST_PROTOCOL)},
                )
            cached[hashes[index]] = vector
    return [cached[h] for h in hashes]


def embed_query(ref: ModelRef, text: str) -> list[float]:
    result = ref._invoke("text_embedding/invoke", {"texts": [text], "input_type": "query"})
    vectors = result.get("embeddings") or []
    if not vectors:
        raise ModelUnavailable("embedding model returned no vector")
    return _normalized(vectors[0])


def rerank(ref: ModelRef, query: str, docs: list[str], score_threshold: float | None, top_n: int | None) -> list[dict]:
    """[{"index", "score", "text"}] best first."""
    result = ref._invoke("rerank/invoke", {"query": query, "docs": docs, "score_threshold": float(score_threshold or 0.0), "top_n": top_n})
    return result.get("docs") or []
