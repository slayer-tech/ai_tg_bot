import logging
from collections.abc import AsyncGenerator

from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine

from app.config import Settings

logger = logging.getLogger(__name__)

_engine: AsyncEngine | None = None
_session_factory: async_sessionmaker[AsyncSession] | None = None


def create_engine(settings: Settings) -> AsyncEngine:
    """Create async PostgreSQL engine with pool settings safe for concurrent workers."""
    return create_async_engine(
        settings.database_url,
        echo=False,
        pool_pre_ping=True,
        pool_size=10,
        max_overflow=20,
        pool_recycle=1800,
        connect_args={
            "server_settings": {
                "application_name": "ai_tg_bot",
                "lock_timeout": "5000",
                "statement_timeout": "30000",
            }
        },
    )


def init_db(settings: Settings) -> None:
    global _engine, _session_factory
    _engine = create_engine(settings)
    _session_factory = async_sessionmaker(_engine, expire_on_commit=False, autoflush=False)


def get_engine() -> AsyncEngine:
    if _engine is None:
        raise RuntimeError("Database not initialized. Call init_db() first.")
    return _engine


def get_session_factory() -> async_sessionmaker[AsyncSession]:
    if _session_factory is None:
        raise RuntimeError("Database not initialized. Call init_db() first.")
    return _session_factory


async def get_session() -> AsyncGenerator[AsyncSession, None]:
    factory = get_session_factory()
    async with factory() as session:
        yield session


async def create_tables() -> None:
    from sqlalchemy import text

    from app.database.models import Base

    engine = get_engine()
    async with engine.begin() as conn:
        # pgvector нужен до create_all — в autopilot_dedup есть колонка VECTOR(384)
        await conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        await conn.run_sync(Base.metadata.create_all)
        # Мягкая миграция для существующих БД
        await conn.execute(
            text("ALTER TABLE users ADD COLUMN IF NOT EXISTS active_channel_id INTEGER REFERENCES channels(id)")
        )
        await conn.execute(
            text("ALTER TABLE channels ADD COLUMN IF NOT EXISTS is_bot_connected BOOLEAN DEFAULT FALSE")
        )
        await conn.execute(
            text("ALTER TABLE channels ADD COLUMN IF NOT EXISTS onboarding_complete BOOLEAN DEFAULT FALSE")
        )
        await conn.execute(text("ALTER TABLE channels ADD COLUMN IF NOT EXISTS footer_text TEXT"))
        await conn.execute(text("ALTER TABLE channels ADD COLUMN IF NOT EXISTS footer_entities JSONB"))
        await conn.execute(
            text("ALTER TABLE channels ADD COLUMN IF NOT EXISTS text_credits_used INTEGER DEFAULT 0")
        )
        await conn.execute(
            text("ALTER TABLE channels ADD COLUMN IF NOT EXISTS image_credits_used INTEGER DEFAULT 0")
        )
        await conn.execute(
            text("ALTER TABLE channels ADD COLUMN IF NOT EXISTS magic_onboarding_done BOOLEAN DEFAULT FALSE")
        )
        await conn.execute(
            text(
                "ALTER TABLE channels ADD COLUMN IF NOT EXISTS schedule_jitter_enabled BOOLEAN DEFAULT TRUE"
            )
        )
        await conn.execute(
            text("ALTER TABLE drafts ADD COLUMN IF NOT EXISTS publish_attempts INTEGER DEFAULT 0")
        )
        await conn.execute(text("ALTER TABLE channels ADD COLUMN IF NOT EXISTS writing_style TEXT"))
        await conn.execute(
            text(
                """
                DO $$
                BEGIN
                    IF EXISTS (
                        SELECT 1 FROM information_schema.columns
                        WHERE table_schema = 'public'
                          AND table_name = 'channels'
                          AND column_name = 'tone_of_voice'
                    ) THEN
                        UPDATE channels SET writing_style = tone_of_voice
                        WHERE writing_style IS NULL AND tone_of_voice IS NOT NULL;
                        ALTER TABLE channels DROP COLUMN tone_of_voice;
                    END IF;
                END $$;
                """
            )
        )
        await conn.execute(
            text("ALTER TABLE drafts ADD COLUMN IF NOT EXISTS autopilot_queue_id INTEGER REFERENCES autopilot_queue(id)")
        )
        await conn.execute(text("ALTER TABLE autopilot_queue ADD COLUMN IF NOT EXISTS source_chat_id BIGINT"))
        await conn.execute(text("ALTER TABLE autopilot_queue ADD COLUMN IF NOT EXISTS source_message_id BIGINT"))
        await conn.execute(text("ALTER TABLE autopilot_queue ADD COLUMN IF NOT EXISTS source_text TEXT"))
        await conn.execute(text("ALTER TABLE autopilot_queue ADD COLUMN IF NOT EXISTS media_type VARCHAR(32)"))
        await conn.execute(text("ALTER TABLE autopilot_queue ADD COLUMN IF NOT EXISTS media_paths JSONB DEFAULT '[]'::jsonb"))
        await conn.execute(text("ALTER TABLE autopilot_queue ADD COLUMN IF NOT EXISTS anthropic_batch_id VARCHAR(128)"))
        await conn.execute(
            text("ALTER TABLE drafts ADD COLUMN IF NOT EXISTS trend_dedup_hash VARCHAR(64)")
        )
        await conn.execute(text("ALTER TABLE channels DROP COLUMN IF EXISTS autopost_mode"))
        await conn.execute(text("DROP TABLE IF EXISTS welcome_bots"))
        await conn.execute(text("ALTER TABLE autopilot_dedup ADD COLUMN IF NOT EXISTS embedding vector(384)"))
        await conn.execute(
            text(
                """
                DO $$
                BEGIN
                    CREATE INDEX IF NOT EXISTS ix_autopilot_dedup_embedding
                    ON autopilot_dedup USING hnsw (embedding vector_cosine_ops);
                EXCEPTION WHEN OTHERS THEN
                    NULL;
                END $$;
                """
            )
        )

        from sqlalchemy.ext.asyncio import AsyncSession

        from app.billing.subscriptions import ensure_default_plans
        from app.config import get_settings

        async with AsyncSession(conn, expire_on_commit=False) as session:
            await ensure_default_plans(session, get_settings())
    logger.info("PostgreSQL tables ensured")
