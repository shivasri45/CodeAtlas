from abc import ABC, abstractmethod
import threading
import numpy as np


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
        return f"{super().cache_identity}:{self.model_name}"

    def _get_model(self):
        with self._lock:
            if self.model_name not in self._models:
                from sentence_transformers import SentenceTransformer

                self._models[self.model_name] = SentenceTransformer(self.model_name)
            return self._models[self.model_name]

    def encode_documents(self, texts: list[str]) -> np.ndarray:
        if not texts:
            return np.zeros((0, 768), dtype=np.float32)
        try:
            model = self._get_model()
            vectors = model.encode(
                texts,
                normalize_embeddings=True,
                show_progress_bar=False,
            )
        except Exception as exc:
            raise EmbeddingUnavailableError("The configured embedding model is unavailable") from exc
        return np.asarray(vectors, dtype=np.float32)

    def encode_queries(self, texts: list[str]) -> np.ndarray:
        if not texts:
            return np.zeros((0, 768), dtype=np.float32)
        if "bge-" in self.model_name.lower():
            prefixed = [
                f"Represent this sentence for searching relevant passages: {t}"
                for t in texts
            ]
        else:
            prefixed = texts
        return self.encode_documents(prefixed)
