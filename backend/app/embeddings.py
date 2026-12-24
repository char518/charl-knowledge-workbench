import logging
import threading
import time

import httpx

from . import config
from .text import embed_hash

logger = logging.getLogger(__name__)


class EmbeddingProvider:
    def __init__(self):
        self._lock = threading.Lock()
        self._provider = None
        self._dim = None
        self._model = None
        self.degraded = False
        self.last_error = ""

    def reload(self):
        with self._lock:
            self._provider = None
            self._dim = None
            self._model = None
            self.degraded = False
            self.last_error = ""

    def _resolve(self):
        if self._provider:
            return
        mode = config.EMBEDDING_PROVIDER
        use_openai = mode == "openai" or (mode == "auto" and bool(config.EMBEDDING_API_KEY))
        if mode == "hash" or not use_openai:
            self._provider = "hash"
            self._dim = config.HASH_EMBED_DIM
            self._model = f"hash-{config.HASH_EMBED_DIM}"
            return
        self._provider = "openai"
        self._dim = None
        self._model = config.EMBEDDING_MODEL

    @property
    def provider(self) -> str:
        self._resolve()
        return self._provider

    @property
    def model(self) -> str:
        self._resolve()
        return self._model

    @property
    def dim(self) -> int:
        self._resolve()
        if self._dim is None:
            self.embed("dimension probe")
        return int(self._dim or config.HASH_EMBED_DIM)

    def known_dim(self):
        """Return the dimension without triggering a remote probe."""
        self._resolve()
        if self._dim is not None:
            return int(self._dim)
        if self._provider == "hash":
            return config.HASH_EMBED_DIM
        return None

    def signature(self) -> str:
        return f"{self.provider}:{self.model}:{self.dim}"

    def _post_embeddings(self, texts: list[str]) -> list[list[float]]:
        url = f"{config.EMBEDDING_BASE_URL}/embeddings"
        headers = {"Content-Type": "application/json"}
        if config.EMBEDDING_API_KEY:
            headers["Authorization"] = f"Bearer {config.EMBEDDING_API_KEY}"
        payload = {"model": config.EMBEDDING_MODEL, "input": texts}
        with httpx.Client(timeout=config.EMBEDDING_TIMEOUT) as client:
            resp = client.post(url, headers=headers, json=payload)
            resp.raise_for_status()
            data = resp.json()
        items = sorted(data.get("data", []), key=lambda x: x.get("index", 0))
        vectors = [list(map(float, it["embedding"])) for it in items]
        if not vectors:
            raise RuntimeError("embedding API returned no vectors")
        self._dim = len(vectors[0])
        return vectors

    def _openai_embed(self, texts: list[str]) -> list[list[float]]:
        batch_size = max(1, config.EMBEDDING_BATCH_SIZE)
        all_vectors = []
        for i in range(0, len(texts), batch_size):
            batch = texts[i:i + batch_size]
            last_exc = None
            for attempt in range(max(1, config.EMBEDDING_MAX_RETRIES)):
                try:
                    all_vectors.extend(self._post_embeddings(batch))
                    last_exc = None
                    break
                except Exception as exc:
                    last_exc = exc
                    if attempt + 1 >= max(1, config.EMBEDDING_MAX_RETRIES):
                        break
                    wait = min(8, 2 ** attempt)
                    logger.warning("embedding batch failed (attempt %s/%s): %s; retry in %ss",
                                   attempt + 1, config.EMBEDDING_MAX_RETRIES, exc, wait)
                    time.sleep(wait)
            if last_exc is not None:
                self.degraded = True
                self.last_error = str(last_exc)
                raise last_exc
        self.degraded = False
        return all_vectors

    def embed(self, text: str) -> list[float]:
        return self.embed_batch([text])[0]

    def embed_batch(self, texts: list[str]) -> list[list[float]]:
        self._resolve()
        if not texts:
            return []
        if self._provider == "hash":
            return [embed_hash(t, self._dim) for t in texts]
        with self._lock:
            try:
                return self._openai_embed(list(texts))
            except Exception:
                self.degraded = True
                raise


_provider = EmbeddingProvider()


def get_embedding_provider() -> EmbeddingProvider:
    return _provider
