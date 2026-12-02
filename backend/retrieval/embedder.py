from abc import ABC, abstractmethod
import threading
import numpy as np


class BaseEmbedder(ABC):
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

    def _get_model(self):
        with self._lock:
            if self.model_name not in self._models:
                from sentence_transformers import SentenceTransformer

                self._models[self.model_name] = SentenceTransformer(self.model_name)
            return self._models[self.model_name]

    def encode_documents(self, texts: list[str]) -> np.ndarray:
        if not texts:
            return np.zeros((0, 768), dtype=np.float32)
        model = self._get_model()
        vectors = model.encode(
            texts,
            normalize_embeddings=True,
            show_progress_bar=False,
        )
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
