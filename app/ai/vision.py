import base64
import logging
from pathlib import Path

from app.ai.prompts import IMAGE_UNIQUEIFY_PROMPT, VISION_ANALYZE_FOR_EDIT_PROMPT
from app.ai.text import TextGenerator
from app.config import Settings
from app.utils.telegram_html import prepare_telegram_html

logger = logging.getLogger(__name__)


class VisionAnalyzer:
    def __init__(self, settings: Settings):
        self.settings = settings
        self._openai = None

    def _get_openai(self):
        if self._openai is None and self.settings.openai_api_key:
            from openai import AsyncOpenAI

            self._openai = AsyncOpenAI(api_key=self.settings.openai_api_key)
        return self._openai

    async def describe_for_edit(self, image_path: str) -> str:
        """Краткий контекст для промпта редактирования (включая заметки о чужих WM)."""
        client = self._get_openai()
        if client is None:
            return f"Изображение {Path(image_path).name}"

        data = Path(image_path).read_bytes()
        b64 = base64.b64encode(data).decode()
        ext = Path(image_path).suffix.lower().lstrip(".") or "jpeg"
        mime = "jpeg" if ext in {"jpg", "jpeg"} else ext

        response = await client.chat.completions.create(
            model=self.settings.text_model_openai,
            messages=[
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": VISION_ANALYZE_FOR_EDIT_PROMPT},
                        {"type": "image_url", "image_url": {"url": f"data:image/{mime};base64,{b64}"}},
                    ],
                }
            ],
            max_tokens=256,
        )
        return response.choices[0].message.content.strip()

    async def rewrite_from_reference(
        self,
        reference_text: str,
        writing_style: str,
        *,
        text_gen: TextGenerator,
    ) -> str:
        from app.ai.prompts import REWRITE_FROM_REFERENCE_PROMPT, TELEGRAM_HTML_RULES

        prompt = REWRITE_FROM_REFERENCE_PROMPT.format(
            writing_style=writing_style or "нейтральный",
            telegram_html_rules=TELEGRAM_HTML_RULES,
        )
        raw = await text_gen.generate(f"{prompt}\n\nРеференс:\n{reference_text}")
        return prepare_telegram_html(raw)
