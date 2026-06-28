import logging

from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.image import ImageGenerator
from app.ai.rewriter import PostRewriter, aspect_from_format
from app.ai.text import TextGenerator
from app.ai.vision import VisionAnalyzer
from app.autopilot.dedup_registry import register_content_dedup
from app.config import get_settings
from app.database.models import Channel, Draft, DraftStatus
from app.parser.channel_parser import ChannelParser
from app.parser.registry import filter_unprocessed, load_sources, mark_processed
from app.parser.scope import ParserScope

logger = logging.getLogger(__name__)


class ParserPipeline:
    def __init__(
        self,
        parser: ChannelParser,
        text_gen: TextGenerator,
        vision: VisionAnalyzer,
        image_gen: ImageGenerator,
    ):
        self.parser = parser
        self.text_gen = text_gen
        self.vision = vision
        self.image_gen = image_gen
        self.rewriter = PostRewriter(text_gen)

    def _scope(self, channel: Channel, sources: list[str]) -> ParserScope:
        return ParserScope.from_channel(channel, len(sources))

    async def _build_media(
        self,
        channel: Channel,
        post,
        rewrite,
    ) -> list[str]:
        if not post.media_paths or post.media_type not in {"photo", "album", "video"}:
            return list(post.media_paths or [])

        source_image = post.media_paths[0]
        if source_image.startswith("http"):
            if rewrite.image_prompt:
                try:
                    path = await self.image_gen.generate(
                        rewrite.image_prompt,
                        aspect=aspect_from_format(rewrite.image_format),
                    )
                    return [path]
                except Exception as exc:
                    logger.warning("Image generate from URL source failed: %s", exc)
            return []

        if rewrite.image_prompt:
            try:
                path = await self.image_gen.generate(
                    rewrite.image_prompt,
                    aspect=aspect_from_format(rewrite.image_format),
                )
                if channel.watermark_logo_path or channel.watermark_text:
                    from app.utils.watermark import apply_watermark

                    path = apply_watermark(
                        path,
                        logo_path=channel.watermark_logo_path,
                        text=channel.watermark_text,
                    )
                return [path]
            except Exception as exc:
                logger.warning("Image generate from prompt failed, uniqueify fallback: %s", exc)

        if post.media_type in {"photo", "album"}:
            edit_context = rewrite.image_prompt or await self.vision.describe_for_edit(source_image)
            unique_path = await self.image_gen.uniqueify_image(
                source_image,
                context=edit_context or "",
                watermark_logo=channel.watermark_logo_path,
                watermark_text=channel.watermark_text,
            )
            return [unique_path]

        return list(post.media_paths)

    async def run_for_channel(self, session: AsyncSession, channel_id: int, owner_id: int) -> Draft | None:
        if not self.parser.is_ready:
            logger.info("Parser skipped — TGDATA_API_KEY not set")
            return None

        channel = await session.get(Channel, channel_id)
        if not channel:
            return None

        sources = await load_sources(session, channel_id)
        if not sources:
            logger.info("No similar channels for channel %s", channel_id)
            return None

        scope = self._scope(channel, sources)
        batch = sources[: scope.channels_per_run]
        logger.info(
            "Parser scope: %s posts/day → %s channels × %s messages",
            scope.posts_per_day,
            scope.channels_per_run,
            scope.messages_per_channel,
        )

        for username in batch:
            try:
                scraped = await self.parser.scrape_channel(username, limit=scope.messages_per_channel)
            except Exception as exc:
                logger.warning("Skip source @%s: %s", username, exc)
                continue
            fresh = await filter_unprocessed(session, channel_id, scraped)
            if not fresh:
                continue

            post = fresh[0]
            image_path = None
            if post.media_paths and post.media_type in {"photo", "album"}:
                path = post.media_paths[0]
                if path.startswith("http"):
                    image_path = None
                else:
                    image_path = path

            rewrite = await self.rewriter.rewrite(
                post.text or "",
                channel,
                image_path=image_path,
                media_type=post.media_type,
            )

            if rewrite.skipped or not rewrite.rewritten_text:
                logger.info("Skip unsupported post from @%s", username)
                await mark_processed(session, channel_id, post)
                await session.flush()
                continue

            media_paths = await self._build_media(channel, post, rewrite)

            dedup_hash = None
            if post.text:
                dedup_hash = await register_content_dedup(
                    session,
                    channel_id,
                    post.text,
                    er_score=post.metrics.engagement_score if post.metrics else 0.0,
                    settings=get_settings(),
                )

            draft = Draft(
                channel_id=channel_id,
                owner_id=owner_id,
                status=DraftStatus.PENDING.value,
                source_type="trend",
                text=rewrite.rewritten_text,
                media_paths=media_paths,
                image_prompt=rewrite.image_prompt,
                trend_dedup_hash=dedup_hash,
            )
            session.add(draft)
            await mark_processed(session, channel_id, post)
            await session.flush()

            return draft

        return None

    async def sources_exhausted(self, session: AsyncSession, channel_id: int) -> bool:
        channel = await session.get(Channel, channel_id)
        if not channel:
            return True

        sources = await load_sources(session, channel_id)
        if not sources:
            return True
        if not self.parser.is_ready:
            return False

        scope = self._scope(channel, sources)
        for username in sources[: scope.channels_per_run]:
            try:
                scraped = await self.parser.scrape_channel(username, limit=scope.messages_per_channel)
            except Exception as exc:
                logger.warning("Skip source @%s: %s", username, exc)
                continue
            fresh = await filter_unprocessed(session, channel_id, scraped)
            if fresh:
                return False
        return True
