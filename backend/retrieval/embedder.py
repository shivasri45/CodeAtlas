from abc import ABC, abstractmethod
from collections import deque
import threading
import time
import httpx
import numpy as np
from backend.core.config import Settings

QWEN_CODE_EMBEDDING = "Qwen/Qwen3-Embedding-0.6B"
VOYAGE_CODE_EMBEDDING = "voyage-code-4"


class EmbeddingUnavailableError(RuntimeError):
    pass


class BaseEmbedder(ABC):
    @property
    def cache_identity(self) -> str:
        return f"{type(self).__module__}.{type(self).__qualname__}"

    @abstractmethod
    def encode_documents(self, texts: list[str]) -> np.ndarray:
        raise NotImplementedError

    def encode_queries(self, texts: list[str]) -> np.ndarray:
        return self.encode_documents(texts)


class SentenceTransformerEmbedder(BaseEmbedder):
    _models: dict[str, object] = {}
    _lock = threading.Lock()

    def __init__(self, model_name: str = "BAAI/bge-base-en-v1.5") -> None:
        self.model_name = model_name

    @property
    def cache_identity(self) -> str:
        identity = f"{super().cache_identity}:{self.model_name}"
        if self.model_name == QWEN_CODE_EMBEDDING:
            return identity + ":max-length-512:source-code-query"
        return identity

    def _get_model(self):
        with self._lock:
            if self.model_name not in self._models:
                from sentence_transformers import SentenceTransformer

                options = {"model_kwargs": {"torch_dtype": "auto"}} if self.model_name == QWEN_CODE_EMBEDDING else {}
                try:
                    model = SentenceTransformer(self.model_name, local_files_only=True, **options)
                except OSError:
                    model = SentenceTransformer(self.model_name, **options)
                if self.model_name == QWEN_CODE_EMBEDDING:
                    # Bound indexing memory for long classes on CPU-only workstations.
                    model.max_seq_length = 512
                self._models[self.model_name] = model
            return self._models[self.model_name]

    def encode_documents(self, texts: list[str]) -> np.ndarray:
        if not texts:
            return np.zeros((0, 1024 if self.model_name == QWEN_CODE_EMBEDDING else 768), dtype=np.float32)
        try:
            model = self._get_model()
            vectors = model.encode(
                texts,
                normalize_embeddings=True,
                show_progress_bar=False,
                batch_size=4 if self.model_name == QWEN_CODE_EMBEDDING else 32,
            )
        except Exception as exc:
            raise EmbeddingUnavailableError("The configured embedding model is unavailable") from exc
        return np.asarray(vectors, dtype=np.float32)

    def encode_queries(self, texts: list[str]) -> np.ndarray:
        if not texts:
            return self.encode_documents([])
        if "bge-" in self.model_name.lower():
            prefixed = [
                f"Represent this sentence for searching relevant passages: {t}"
                for t in texts
            ]
        elif self.model_name == QWEN_CODE_EMBEDDING:
            prefixed = [
                f"Instruct: Retrieve source code that answers the user's question.\nQuery: {t}"
                for t in texts
            ]
        else:
            prefixed = texts
        return self.encode_documents(prefixed)


class VoyageCodeEmbedder(BaseEmbedder):
    _quota_lock = threading.Lock()
    _recent_requests: deque[tuple[float, int]] = deque()

    def __init__(self, api_key: str | None, limited_quota: bool = False) -> None:
        self.api_key = (api_key or "").strip()
        self.limited_quota = limited_quota

    @property
    def cache_identity(self) -> str:
        quota = ":limited-quota" if self.limited_quota else ""
        return f"{super().cache_identity}:{VOYAGE_CODE_EMBEDDING}:1024:24000-bytes{quota}"

    def encode_documents(self, texts: list[str]) -> np.ndarray:
        return self._encode(texts, "document")

    def encode_queries(self, texts: list[str]) -> np.ndarray:
        return self._encode(texts, "query")

    def _batches(self, texts: list[str]):
        from backend.retrieval.context_builder import _context_encoding

        encoding = _context_encoding() if self.limited_quota else None
        batch = []
        size = 0
        tokens = 0
        for text in texts:
            encoded = text.encode()[:24000]
            text = encoded.decode(errors="ignore")
            cost = 0
            if self.limited_quota:
                if encoding:
                    ids = encoding.encode(text, disallowed_special=())
                    if len(ids) > 7984:
                        text = encoding.decode(ids[:7984]).removesuffix("\ufffd")
                    estimate = min(len(ids), 7984)
                else:
                    estimate = (len(encoded) + 1) // 2
                    if estimate > 7984:
                        text = encoded[:15968].decode(errors="ignore")
                        estimate = 7984
                cost = estimate + 16
            if batch and (len(batch) == 64 or size + len(encoded) > 96000 or tokens + cost > 8000):
                yield batch, tokens
                batch = []
                size = 0
                tokens = 0
            batch.append(text)
            size += len(encoded)
            tokens += cost
        if batch:
            yield batch, tokens

    def _wait_for_quota(self, tokens: int) -> None:
        while True:
            with self._quota_lock:
                now = time.monotonic()
                while self._recent_requests and now - self._recent_requests[0][0] >= 62:
                    self._recent_requests.popleft()
                used = sum(count for _, count in self._recent_requests)
                if len(self._recent_requests) < 3 and (not self._recent_requests or used + tokens <= 8000):
                    self._recent_requests.append((now, tokens))
                    return
                delay = 62 - (now - self._recent_requests[0][0])
            time.sleep(delay)

    def _encode(self, texts: list[str], input_type: str) -> np.ndarray:
        if not texts:
            return np.zeros((0, 1024), dtype=np.float32)
        if not self.api_key:
            raise EmbeddingUnavailableError("Set VOYAGE_API_KEY to use voyage-code-4")
        batches = []
        try:
            with httpx.Client(timeout=30, headers={"Authorization": f"Bearer {self.api_key}"}) as client:
                for batch, tokens in self._batches(texts):
                    payload = {
                        "input": batch, "model": VOYAGE_CODE_EMBEDDING, "input_type": input_type,
                        "output_dimension": 1024,
                    }
                    for attempt in range(2 if self.limited_quota else 1):
                        if self.limited_quota:
                            self._wait_for_quota(tokens)
                        response = client.post("https://api.voyageai.com/v1/embeddings", json=payload)
                        if response.status_code != 429 or attempt == 1 or not self.limited_quota:
                            break
                        time.sleep(62)
                    response.raise_for_status()
                    entries = sorted(response.json()["data"], key=lambda entry: entry["index"])
                    vectors = np.asarray([entry["embedding"] for entry in entries], dtype=np.float32)
                    if ([entry["index"] for entry in entries] != list(range(len(batch)))
                            or vectors.shape != (len(batch), 1024) or not np.isfinite(vectors).all()):
                        raise ValueError("Invalid Voyage embedding batch")
                    batches.append(vectors)
        except httpx.HTTPStatusError as exc:
            raise EmbeddingUnavailableError(f"Voyage embedding request failed (HTTP {exc.response.status_code})") from None
        except (httpx.RequestError, KeyError, TypeError, ValueError):
            raise EmbeddingUnavailableError("Voyage embedding request failed or returned invalid vectors") from None
        return np.concatenate(batches)


def create_embedder(settings: Settings, model: str | None = None) -> BaseEmbedder:
    selected = model or settings.embedding_model
    if selected == VOYAGE_CODE_EMBEDDING:
        return VoyageCodeEmbedder(settings.voyage_api_key, settings.voyage_limited_quota)
    return SentenceTransformerEmbedder(selected)
