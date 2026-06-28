"""DeepSeek API: реклама + категории (deepseek-v4-flash)."""

from __future__ import annotations

import json
import logging

import aiohttp

from app.ai.prompts import AD_DETECTION_SYSTEM_PROMPT, CATEGORY_CLASSIFICATION_SYSTEM_PROMPT
from app.config import Settings

logger = logging.getLogger(__name__)

DEEPSEEK_URL = "https://api.deepseek.com/chat/completions"

VALID_CATEGORIES = frozenset(
    {"news", "opinion", "meme", "educational", "story", "entertainment", "promo", "viral"}
)


class DeepSeekClient:
    def __init__(self, settings: Settings):
        self.settings = settings

    @property
    def enabled(self) -> bool:
        return bool(self.settings.deepseek_api_key)

    async def _chat_json(self, system: str, user_content: str) -> object | None:
        if not self.enabled:
            return None
        payload = {
            "model": self.settings.deepseek_model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user_content},
            ],
            "temperature": 0,
            "response_format": {"type": "json_object"},
        }
        headers = {
            "Authorization": f"Bearer {self.settings.deepseek_api_key}",
            "Content-Type": "application/json",
        }
        try:
            async with aiohttp.ClientSession() as session:
                async with session.post(DEEPSEEK_URL, json=payload, headers=headers, timeout=60) as resp:
                    data = await resp.json()
            content = data["choices"][0]["message"]["content"]
            return json.loads(content)
        except Exception as exc:
            logger.warning("DeepSeek request failed: %s", exc)
            return None

    async def classify_ads(self, posts: list[dict]) -> list[dict]:
        if not posts:
            return []
        if not self.enabled:
            return [{"id": p["id"], "is_ad": False, "confidence": 0.0} for p in posts]

        user = (
            json.dumps(posts, ensure_ascii=False)
            + '\n\nВерни JSON: {"posts":[{"id":0,"is_ad":true/false,"confidence":0.0}, ...]}'
        )
        parsed = await self._chat_json(AD_DETECTION_SYSTEM_PROMPT, user)
        if isinstance(parsed, dict) and "posts" in parsed:
            return parsed["posts"]
        if isinstance(parsed, list):
            return parsed
        return []

    async def classify_category(self, text: str) -> str | None:
        if not (text or "").strip():
            return None
        parsed = await self._chat_json(
            CATEGORY_CLASSIFICATION_SYSTEM_PROMPT,
            json.dumps({"text": (text or "")[:4000]}, ensure_ascii=False),
        )
        if not isinstance(parsed, dict):
            return None
        cat = parsed.get("category")
        if cat in (None, "null", ""):
            return None
        cat = str(cat).lower().strip()
        return cat if cat in VALID_CATEGORIES else None

    async def classify_categories_batch(self, posts: list[dict]) -> dict[int, str | None]:
        if not posts:
            return {}
        if not self.enabled:
            return {int(p["id"]): None for p in posts}

        user = (
            json.dumps(posts, ensure_ascii=False)
            + '\n\nВерни JSON: {"items":[{"id":0,"category":"news"|...|null}, ...]}'
        )
        parsed = await self._chat_json(CATEGORY_CLASSIFICATION_SYSTEM_PROMPT, user)
        result: dict[int, str | None] = {}
        items = parsed.get("items", []) if isinstance(parsed, dict) else parsed if isinstance(parsed, list) else []
        for item in items:
            if not isinstance(item, dict):
                continue
            idx = int(item.get("id", -1))
            cat = item.get("category")
            if cat in (None, "null", ""):
                result[idx] = None
            else:
                c = str(cat).lower().strip()
                result[idx] = c if c in VALID_CATEGORIES else None
        return result
