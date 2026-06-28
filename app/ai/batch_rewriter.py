"""Anthropic Message Batches API для layer 1+ autopilot."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass

from app.ai.master_rewriter_prompt import build_master_rewriter_system
from app.ai.rewriter import _build_user_prompt, _parse_rewrite_payload, format_persona_profile
from app.config import Settings
from app.database.models import AutopilotTaskStatus, Channel
from app.utils.text_clean import clean_text_for_rewrite

logger = logging.getLogger(__name__)


@dataclass
class BatchRewriteResult:
    custom_id: str
    ok: bool
    rewritten_text: str | None = None
    image_prompt: str | None = None
    image_format: str | None = None
    category: str | None = None
    error: str | None = None


class AnthropicBatchRewriter:
    def __init__(self, settings: Settings):
        self.settings = settings
        self._client = None

    def _get_client(self):
        if self._client is None and self.settings.anthropic_api_key:
            import anthropic

            self._client = anthropic.AsyncAnthropic(api_key=self.settings.anthropic_api_key)
        return self._client

    def build_request(self, *, custom_id: str, channel: Channel, original_text: str, media_type: str | None) -> dict:
        cleaned = clean_text_for_rewrite(original_text or "")
        system = build_master_rewriter_system(persona_profile=format_persona_profile(channel))
        user_prompt = _build_user_prompt(original_text=cleaned, media_type=media_type, has_image=False)
        user_prompt += "\n\nВерни только валидный JSON без markdown-обёртки."
        return {
            "custom_id": custom_id,
            "params": {
                "model": self.settings.text_model_anthropic,
                "max_tokens": 2048,
                "system": system,
                "messages": [{"role": "user", "content": user_prompt}],
            },
        }

    async def submit_batch(self, requests: list[dict]) -> str | None:
        client = self._get_client()
        if client is None or not requests:
            return None
        batch = await client.messages.batches.create(requests=requests)
        return batch.id

    async def poll_batch(self, batch_id: str) -> tuple[str, list[BatchRewriteResult]]:
        client = self._get_client()
        if client is None:
            return "failed", []

        batch = await client.messages.batches.retrieve(batch_id)
        status = batch.processing_status
        if status != "ended":
            return status, []

        results: list[BatchRewriteResult] = []
        async for entry in client.messages.batches.results(batch_id):
            custom_id = entry.custom_id
            if entry.result.type == "succeeded":
                text = entry.result.message.content[0].text
                try:
                    raw = json.loads(text.strip().removeprefix("```json").removesuffix("```").strip())
                    parsed = _parse_rewrite_payload(raw if isinstance(raw, dict) else {})
                    results.append(
                        BatchRewriteResult(
                            custom_id=custom_id,
                            ok=True,
                            rewritten_text=parsed.rewritten_text,
                            image_prompt=parsed.image_prompt,
                            image_format=parsed.image_format,
                            category=None,
                        )
                    )
                except Exception as exc:
                    results.append(BatchRewriteResult(custom_id=custom_id, ok=False, error=str(exc)))
            else:
                err = getattr(entry.result, "error", None)
                results.append(
                    BatchRewriteResult(custom_id=custom_id, ok=False, error=str(err) if err else "batch error")
                )
        return status, results


def task_status_from_batch(batch_status: str) -> str:
    mapping = {
        "in_progress": AutopilotTaskStatus.PROCESSING.value,
        "canceling": AutopilotTaskStatus.PROCESSING.value,
        "ended": AutopilotTaskStatus.COMPLETED.value,
        "failed": AutopilotTaskStatus.FAILED.value,
    }
    return mapping.get(batch_status, AutopilotTaskStatus.SUBMITTED.value)
