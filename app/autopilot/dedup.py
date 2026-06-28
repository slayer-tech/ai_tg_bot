"""Дедупликация кандидатов autopilot (3 уровня, по каналу, до рерайта)."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from datetime import datetime

from app.autopilot.embeddings import embed_text, max_similarity
from app.config import Settings
from app.utils.text_clean import URL_RE, USERNAME_RE

_PUNCT_RE = re.compile(r"[^\w\s]+", re.UNICODE)
_SPACE_RE = re.compile(r"\s+")
_NUM_RE = re.compile(r"\d+[\d.,%]*")
_CAP_WORD_RE = re.compile(r"\b[А-ЯA-Z][а-яa-z]{2,}\b")
_YEAR_RE = re.compile(r"\b(19\d{2}|20\d{2})\b")


@dataclass
class CandidatePost:
    source_chat_id: int
    source_message_id: int
    text: str
    er_score: float
    media_type: str | None
    media_paths: list[str]
    source_username: str = ""
    embedding: list[float] | None = None
    published_at: datetime | None = None


def normalize_for_hash(text: str) -> str:
    t = (text or "").lower()
    t = URL_RE.sub("", t)
    t = USERNAME_RE.sub("", t)
    t = _PUNCT_RE.sub("", t)
    t = re.sub(r"[\U0001F300-\U0001FAFF]", "", t)
    return _SPACE_RE.sub(" ", t).strip()


def content_hash(text: str) -> str:
    return hashlib.sha256(normalize_for_hash(text).encode()).hexdigest()


def extract_entities(text: str) -> set[str]:
    entities: set[str] = set()
    for m in _NUM_RE.findall(text or ""):
        entities.add(m.replace(",", "."))
    for m in _YEAR_RE.findall(text or ""):
        entities.add(m)
    for m in _CAP_WORD_RE.findall(text or ""):
        entities.add(m.lower())
    return entities


def entity_overlap(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    inter = len(a & b)
    return inter / min(len(a), len(b))


def _lexical_similarity(a: str, b: str) -> float:
    """Фолбэк, если эмбеддинги недоступны: пересечение слов."""
    words_a = set(normalize_for_hash(a).split())
    words_b = set(normalize_for_hash(b).split())
    if not words_a or not words_b:
        return 0.0
    return len(words_a & words_b) / min(len(words_a), len(words_b))


def _is_lexically_similar(text: str, known_texts: list[str], threshold: float = 0.55) -> bool:
    for prev in known_texts:
        if _lexical_similarity(text, prev) >= threshold:
            return True
    return False


def deduplicate_candidates(
    posts: list[CandidatePost],
    *,
    known_hashes: set[str],
    known_entities: list[set[str]],
    known_embeddings: list[list[float]],
    settings: Settings,
    entity_threshold: float = 0.6,
) -> list[CandidatePost]:
    """Уровни 1–3: SHA256, сущности 60%, cosine embeddings 0.82."""
    selected: list[CandidatePost] = []
    selected_entities: list[set[str]] = list(known_entities)
    selected_embeddings: list[list[float]] = list(known_embeddings)
    selected_texts: list[str] = []
    threshold = settings.embedding_similarity_threshold

    ranked = sorted(posts, key=lambda p: p.er_score, reverse=True)
    for post in ranked:
        h = content_hash(post.text or "")
        if h in known_hashes:
            continue

        ents = extract_entities(post.text or "")
        duplicate = False
        for prev_ents in selected_entities:
            if entity_overlap(ents, prev_ents) >= entity_threshold:
                duplicate = True
                break
        if duplicate:
            continue

        vec = None
        try:
            vec = post.embedding or embed_text(post.text or "", settings=settings)
            post.embedding = vec
        except Exception:
            if _is_lexically_similar(post.text or "", selected_texts):
                continue

        if vec and max_similarity(vec, selected_embeddings) >= threshold:
            continue
        if vec and max_similarity(vec, known_embeddings) >= threshold:
            continue
        if not vec and _is_lexically_similar(post.text or "", selected_texts):
            continue

        selected.append(post)
        selected_entities.append(ents)
        selected_texts.append(post.text or "")
        if vec:
            selected_embeddings.append(vec)
        known_hashes.add(h)

    return selected
