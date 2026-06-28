"""sentence-transformers: эмбеддинги для дедупликации уровня 3."""

from __future__ import annotations

import logging
import threading
from functools import lru_cache

import numpy as np

from app.config import Settings

logger = logging.getLogger(__name__)

_model = None
_model_lock = threading.Lock()


def _load_model(model_name: str):
    global _model
    with _model_lock:
        if _model is None:
            from sentence_transformers import SentenceTransformer

            logger.info("Loading embedding model %s …", model_name)
            _model = SentenceTransformer(model_name)
            logger.info("Embedding model loaded")
        return _model


def embed_texts(texts: list[str], *, settings: Settings) -> list[list[float]]:
    if not texts:
        return []
    model = _load_model(settings.embedding_model)
    vectors = model.encode(texts, normalize_embeddings=True, show_progress_bar=False)
    return [v.tolist() for v in vectors]


def embed_text(text: str, *, settings: Settings) -> list[float]:
    return embed_texts([text], settings=settings)[0]


def cosine_similarity(a: list[float], b: list[float]) -> float:
    va = np.asarray(a, dtype=np.float32)
    vb = np.asarray(b, dtype=np.float32)
    if va.size == 0 or vb.size == 0:
        return 0.0
    return float(np.dot(va, vb) / (np.linalg.norm(va) * np.linalg.norm(vb) + 1e-9))


def max_similarity(vec: list[float], known: list[list[float]]) -> float:
    if not known:
        return 0.0
    return max(cosine_similarity(vec, k) for k in known)
