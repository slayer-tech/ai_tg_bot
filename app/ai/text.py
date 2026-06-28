import json
import logging
import re
from pathlib import Path

from app.ai.prompts import HUMANIZER_SYSTEM_PROMPT, TELEGRAM_HTML_RULES
from app.config import Settings

logger = logging.getLogger(__name__)


class TextGenerator:
    def __init__(self, settings: Settings):
        self.settings = settings
        self._anthropic = None
        self._openai = None

    def _get_anthropic(self):
        if self._anthropic is None and self.settings.anthropic_api_key:
            import anthropic

            self._anthropic = anthropic.AsyncAnthropic(api_key=self.settings.anthropic_api_key)
        return self._anthropic

    def _get_openai(self):
        if self._openai is None and self.settings.openai_api_key:
            from openai import AsyncOpenAI

            self._openai = AsyncOpenAI(api_key=self.settings.openai_api_key)
        return self._openai

    async def generate(self, user_prompt: str, *, system: str | None = None) -> str:
        system_prompt = system or f"{HUMANIZER_SYSTEM_PROMPT}\n\n{TELEGRAM_HTML_RULES}"
        provider = self.settings.text_provider.lower()

        if provider == "anthropic":
            try:
                return await self._generate_anthropic(user_prompt, system_prompt)
            except Exception as exc:
                logger.warning("Anthropic failed, fallback to OpenAI: %s", exc)

        if self.settings.openai_api_key:
            return await self._generate_openai(user_prompt, system_prompt)

        return self._fallback(user_prompt)

    async def generate_json(self, user_prompt: str, *, system: str | None = None) -> object:
        raw = await self.generate(
            user_prompt + "\n\nВерни только валидный JSON без markdown-обёртки.",
            system=system,
        )
        return self._parse_json(raw)

    async def generate_json_multimodal(
        self,
        user_prompt: str,
        *,
        system: str,
        image_path: str | None = None,
    ) -> object:
        raw = await self.generate_multimodal(
            user_prompt + "\n\nВерни только валидный JSON без markdown-обёртки.",
            system=system,
            image_path=image_path,
        )
        return self._parse_json(raw)

    async def generate_multimodal(
        self,
        user_prompt: str,
        *,
        system: str,
        image_path: str | None = None,
    ) -> str:
        if image_path and self.settings.anthropic_api_key:
            try:
                return await self._generate_anthropic_multimodal(user_prompt, system, image_path)
            except Exception as exc:
                logger.warning("Anthropic multimodal failed: %s", exc)

        if image_path and self.settings.openai_api_key:
            return await self._generate_openai_multimodal(user_prompt, system, image_path)

        return await self.generate(user_prompt, system=system)

    @staticmethod
    def _parse_json(raw: str) -> object:
        cleaned = raw.strip()
        if cleaned.startswith("```"):
            cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
            cleaned = re.sub(r"\s*```$", "", cleaned)
        try:
            return json.loads(cleaned)
        except json.JSONDecodeError as exc:
            logger.warning("JSON parse failed: %s | raw=%s", exc, raw[:500])
            raise

    async def _generate_anthropic_multimodal(
        self, user_prompt: str, system_prompt: str, image_path: str
    ) -> str:
        import base64

        client = self._get_anthropic()
        if client is None:
            raise RuntimeError("Anthropic API key not configured")

        data = Path(image_path).read_bytes()
        ext = Path(image_path).suffix.lower().lstrip(".") or "jpeg"
        media_type = "image/jpeg" if ext in {"jpg", "jpeg"} else f"image/{ext}"

        content: list[dict] = [
            {
                "type": "image",
                "source": {
                    "type": "base64",
                    "media_type": media_type,
                    "data": base64.b64encode(data).decode(),
                },
            },
            {"type": "text", "text": user_prompt},
        ]

        response = await client.messages.create(
            model=self.settings.text_model_anthropic,
            max_tokens=2048,
            system=system_prompt,
            messages=[{"role": "user", "content": content}],
        )
        return response.content[0].text.strip()

    async def _generate_openai_multimodal(
        self, user_prompt: str, system_prompt: str, image_path: str
    ) -> str:
        import base64

        client = self._get_openai()
        if client is None:
            raise RuntimeError("OpenAI API key not configured")

        data = Path(image_path).read_bytes()
        ext = Path(image_path).suffix.lower().lstrip(".") or "jpeg"
        mime = "jpeg" if ext in {"jpg", "jpeg"} else ext

        response = await client.chat.completions.create(
            model=self.settings.text_model_openai,
            messages=[
                {"role": "system", "content": system_prompt},
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": user_prompt},
                        {
                            "type": "image_url",
                            "image_url": {
                                "url": f"data:image/{mime};base64,{base64.b64encode(data).decode()}"
                            },
                        },
                    ],
                },
            ],
            max_tokens=2048,
        )
        return response.choices[0].message.content.strip()

    async def _generate_anthropic(self, user_prompt: str, system_prompt: str) -> str:
        client = self._get_anthropic()
        if client is None:
            raise RuntimeError("Anthropic API key not configured")

        response = await client.messages.create(
            model=self.settings.text_model_anthropic,
            max_tokens=2048,
            system=system_prompt,
            messages=[{"role": "user", "content": user_prompt}],
        )
        return response.content[0].text.strip()

    async def _generate_openai(self, user_prompt: str, system_prompt: str) -> str:
        client = self._get_openai()
        if client is None:
            raise RuntimeError("OpenAI API key not configured")

        response = await client.chat.completions.create(
            model=self.settings.text_model_openai,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            max_tokens=2048,
        )
        return response.choices[0].message.content.strip()

    @staticmethod
    def _fallback(user_prompt: str) -> str:
        return (
            "<b>Черновик (без API-ключа)</b>\n\n"
            f"{user_prompt[:3000]}\n\n"
            "<i>Добавьте OPENAI_API_KEY или ANTHROPIC_API_KEY для полноценной генерации.</i>"
        )
