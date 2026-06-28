import logging
import uuid
from pathlib import Path

from PIL import Image, ImageEnhance

from app.config import Settings
from app.utils.watermark import apply_watermark

logger = logging.getLogger(__name__)


class ImageGenerator:
    def __init__(self, settings: Settings, uploads_dir: Path):
        self.settings = settings
        self.uploads_dir = uploads_dir
        self.uploads_dir.mkdir(parents=True, exist_ok=True)
        self._openai = None

    def _get_openai(self):
        if self._openai is None and self.settings.openai_api_key:
            from openai import AsyncOpenAI

            self._openai = AsyncOpenAI(api_key=self.settings.openai_api_key)
        return self._openai

    async def uniqueify_image(
        self,
        source_path: str,
        *,
        context: str = "",
        watermark_logo: str | None = None,
        watermark_text: str | None = None,
    ) -> str:
        """
        Берёт исходную картинку, слегка дорабатывает через GPT Image (убирает чужие WM, улучшает),
        затем накладывает вотермарку пользователя.
        """
        prepared = self._prepare_for_edit(source_path)

        if self.settings.openai_api_key:
            try:
                edited = await self._edit_openai(prepared, context)
            except Exception as exc:
                logger.warning("OpenAI image edit failed, fallback to pillow: %s", exc)
                edited = self._subtle_pillow_uniqueify(prepared)
        else:
            edited = self._subtle_pillow_uniqueify(prepared)

        if watermark_logo or watermark_text:
            edited = apply_watermark(
                edited,
                logo_path=watermark_logo,
                text=watermark_text,
                output_path=str(self.uploads_dir / f"wm_{uuid.uuid4().hex[:8]}.png"),
            )

        return edited

    async def generate(self, prompt: str, *, aspect: str = "square", quality: str = "medium") -> str:
        """Генерация с нуля — только для режима «по идее», не для парсинга."""
        if self.settings.openai_api_key:
            return await self._generate_openai(prompt, aspect, quality)
        return await self._generate_placeholder(prompt, aspect)

    def _prepare_for_edit(self, source_path: str) -> str:
        src = Path(source_path)
        out = self.uploads_dir / f"prep_{uuid.uuid4().hex[:8]}.png"
        img = Image.open(src).convert("RGBA")
        # OpenAI edit: разумный размер, сохраняем пропорции
        max_side = 1536
        w, h = img.size
        scale = min(1.0, max_side / max(w, h))
        if scale < 1.0:
            img = img.resize((int(w * scale), int(h * scale)), Image.Resampling.LANCZOS)
        img.save(out, format="PNG")
        return str(out)

    async def _edit_openai(self, prepared_path: str, context: str) -> str:
        from app.ai.prompts import IMAGE_UNIQUEIFY_PROMPT

        client = self._get_openai()
        if client is None:
            raise RuntimeError("OpenAI API key not configured")

        prompt = IMAGE_UNIQUEIFY_PROMPT.format(context=context or "без дополнительного контекста")
        edit_size = self._pick_edit_size(prepared_path)
        with open(prepared_path, "rb") as image_file:
            response = await client.images.edit(
                model=self.settings.image_model,
                image=image_file,
                prompt=prompt,
                size=edit_size,
            )

        import base64

        image_b64 = response.data[0].b64_json
        out = self.uploads_dir / f"uniq_{uuid.uuid4().hex[:8]}.png"
        out.write_bytes(base64.b64decode(image_b64))
        return str(out)

    def _pick_edit_size(self, prepared_path: str) -> str:
        img = Image.open(prepared_path)
        w, h = img.size
        ratio = w / h
        if ratio > 1.2:
            return "1536x1024"
        if ratio < 0.8:
            return "1024x1536"
        return "1024x1024"

    def _subtle_pillow_uniqueify(self, prepared_path: str) -> str:
        """Локальный fallback без API: лёгкая уникализация."""
        img = Image.open(prepared_path).convert("RGB")
        img = ImageEnhance.Color(img).enhance(1.06)
        img = ImageEnhance.Contrast(img).enhance(1.04)
        img = ImageEnhance.Sharpness(img).enhance(1.08)
        # лёгкий кроп 2% с каждой стороны
        w, h = img.size
        crop = int(min(w, h) * 0.02)
        img = img.crop((crop, crop, w - crop, h - crop)).resize((w, h), Image.Resampling.LANCZOS)
        out = self.uploads_dir / f"uniq_local_{uuid.uuid4().hex[:8]}.png"
        img.save(out, format="PNG")
        return str(out)

    async def _generate_openai(self, prompt: str, aspect: str, quality: str) -> str:
        client = self._get_openai()
        if client is None:
            raise RuntimeError("OpenAI API key not configured")

        size_map = {"vertical": "1024x1536", "square": "1024x1024", "horizontal": "1536x1024"}
        response = await client.images.generate(
            model=self.settings.image_model,
            prompt=prompt,
            size=size_map.get(aspect, "1024x1024"),
            quality=quality,
        )
        import base64

        image_b64 = response.data[0].b64_json
        out = self.uploads_dir / f"gen_{uuid.uuid4().hex[:8]}.png"
        out.write_bytes(base64.b64decode(image_b64))
        return str(out)

    async def _generate_placeholder(self, prompt: str, aspect: str) -> str:
        from PIL import ImageDraw

        sizes = {"vertical": (768, 1024), "square": (1024, 1024), "horizontal": (1024, 576)}
        w, h = sizes.get(aspect, (1024, 1024))
        img = Image.new("RGB", (w, h), color=(30, 30, 40))
        draw = ImageDraw.Draw(img)
        text = (prompt[:120] + "…") if len(prompt) > 120 else prompt
        draw.multiline_text((40, 40), f"[Placeholder]\n{text}", fill=(220, 220, 220))
        out = self.uploads_dir / f"placeholder_{uuid.uuid4().hex[:8]}.png"
        img.save(out)
        return str(out)
