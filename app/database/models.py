from datetime import datetime
from enum import StrEnum

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

try:
    from pgvector.sqlalchemy import Vector
except ImportError:  # pragma: no cover
    Vector = None  # type: ignore[misc, assignment]


class Base(DeclarativeBase):
    pass


class DraftStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    SCHEDULED = "scheduled"
    PUBLISHED = "published"
    MISSED = "missed"
    DELETED = "deleted"


class ParsedPostStatus(StrEnum):
    NEW = "new"
    PROCESSED = "processed"
    REJECTED = "rejected"


class AutopilotQueueStatus(StrEnum):
    PENDING = "pending"
    GENERATING = "generating"
    READY = "ready"
    PUBLISHED = "published"
    FAILED = "failed"


class SubscriptionStatus(StrEnum):
    ACTIVE = "active"
    EXPIRED = "expired"
    CANCELLED = "cancelled"


class ChannelMemberRole(StrEnum):
    ADMIN = "admin"
    MANAGER = "manager"


class AutopilotTaskStatus(StrEnum):
    PENDING = "pending"
    SUBMITTED = "submitted"
    PROCESSING = "processing"
    COMPLETED = "completed"
    FAILED = "failed"


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    username: Mapped[str | None] = mapped_column(String(255))
    referral_code: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    referred_by_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))
    text_credits: Mapped[int] = mapped_column(Integer, default=5)
    image_credits: Mapped[int] = mapped_column(Integer, default=3)
    free_trial: Mapped[bool] = mapped_column(Boolean, default=False)
    active_channel_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("channels.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    channels: Mapped[list["Channel"]] = relationship(
        back_populates="owner",
        foreign_keys="Channel.owner_id",
    )
    active_channel: Mapped["Channel | None"] = relationship(
        foreign_keys=[active_channel_id],
    )
    referred_by: Mapped["User | None"] = relationship(remote_side=[id])
    subscription: Mapped["Subscription | None"] = relationship(back_populates="user", uselist=False)
    counters: Mapped["UserCounter | None"] = relationship(back_populates="user", uselist=False)


class Plan(Base):
    __tablename__ = "plans"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(128))
    posts_limit: Mapped[int] = mapped_column(Integer, default=90)
    images_limit: Mapped[int] = mapped_column(Integer, default=30)
    channels_limit: Mapped[int] = mapped_column(Integer, default=3)
    managers_limit: Mapped[int] = mapped_column(Integer, default=2)
    price_rub: Mapped[int] = mapped_column(Integer, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)

    subscriptions: Mapped[list["Subscription"]] = relationship(back_populates="plan")


class Subscription(Base):
    __tablename__ = "subscriptions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"), unique=True, index=True)
    plan_id: Mapped[int] = mapped_column(Integer, ForeignKey("plans.id"), index=True)
    status: Mapped[str] = mapped_column(String(32), default=SubscriptionStatus.ACTIVE.value, index=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)

    user: Mapped[User] = relationship(back_populates="subscription")
    plan: Mapped[Plan] = relationship(back_populates="subscriptions")


class UserCounter(Base):
    __tablename__ = "user_counters"

    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"), primary_key=True)
    posts_used: Mapped[int] = mapped_column(Integer, default=0)
    posts_limit: Mapped[int] = mapped_column(Integer, default=90)
    images_used: Mapped[int] = mapped_column(Integer, default=0)
    images_limit: Mapped[int] = mapped_column(Integer, default=30)
    channels_used: Mapped[int] = mapped_column(Integer, default=0)
    channels_limit: Mapped[int] = mapped_column(Integer, default=3)
    managers_used: Mapped[int] = mapped_column(Integer, default=0)
    managers_limit: Mapped[int] = mapped_column(Integer, default=2)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    user: Mapped[User] = relationship(back_populates="counters")


class ChannelMember(Base):
    __tablename__ = "channel_members"
    __table_args__ = (UniqueConstraint("channel_id", "user_id", name="uq_channel_member"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    channel_id: Mapped[int] = mapped_column(Integer, ForeignKey("channels.id"), index=True)
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"), index=True)
    role: Mapped[str] = mapped_column(String(32), default=ChannelMemberRole.MANAGER.value)
    invited_by_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    channel: Mapped["Channel"] = relationship(back_populates="members")


class ParsedCandidate(Base):
    """Сырые кандидаты после парсинга (до дедупа)."""

    __tablename__ = "parsed_candidates"
    __table_args__ = (
        UniqueConstraint("channel_id", "source_chat_id", "source_message_id", name="uq_parsed_candidate"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    channel_id: Mapped[int] = mapped_column(Integer, ForeignKey("channels.id"), index=True)
    source_username: Mapped[str | None] = mapped_column(String(255))
    source_chat_id: Mapped[int] = mapped_column(BigInteger, index=True)
    source_message_id: Mapped[int] = mapped_column(BigInteger, index=True)
    raw_text: Mapped[str | None] = mapped_column(Text)
    er_score: Mapped[float | None] = mapped_column()
    media_type: Mapped[str | None] = mapped_column(String(32))
    media_paths: Mapped[list | None] = mapped_column(JSONB, default=list)
    is_ad: Mapped[bool | None] = mapped_column(Boolean)
    parsed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AutopilotTask(Base):
    """Задачи Batch API для layer 1+."""

    __tablename__ = "autopilot_tasks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    queue_item_id: Mapped[int] = mapped_column(Integer, ForeignKey("autopilot_queue.id"), index=True)
    channel_id: Mapped[int] = mapped_column(Integer, ForeignKey("channels.id"), index=True)
    batch_id: Mapped[str | None] = mapped_column(String(128), index=True)
    custom_id: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    status: Mapped[str] = mapped_column(String(32), default=AutopilotTaskStatus.PENDING.value, index=True)
    error_message: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Channel(Base):
    __tablename__ = "channels"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    owner_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"), index=True)
    telegram_chat_id: Mapped[int] = mapped_column(BigInteger, unique=True, index=True)
    title: Mapped[str | None] = mapped_column(String(255))
    username: Mapped[str | None] = mapped_column(String(255))
    description: Mapped[str | None] = mapped_column(Text)
    writing_style: Mapped[str | None] = mapped_column(Text)
    smart_timing_slots: Mapped[list | None] = mapped_column(JSONB, default=list)
    watermark_logo_path: Mapped[str | None] = mapped_column(String(512))
    watermark_text: Mapped[str | None] = mapped_column(String(255))
    footer_text: Mapped[str | None] = mapped_column(Text)
    footer_entities: Mapped[list | None] = mapped_column(JSONB)
    text_credits_used: Mapped[int] = mapped_column(Integer, default=0)
    image_credits_used: Mapped[int] = mapped_column(Integer, default=0)
    magic_onboarding_done: Mapped[bool] = mapped_column(Boolean, default=False)
    schedule_jitter_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    is_bot_connected: Mapped[bool] = mapped_column(Boolean, default=False)
    onboarding_complete: Mapped[bool] = mapped_column(Boolean, default=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    owner: Mapped[User] = relationship(
        back_populates="channels",
        foreign_keys=[owner_id],
    )
    competitors: Mapped[list["CompetitorSource"]] = relationship(back_populates="channel")
    drafts: Mapped[list["Draft"]] = relationship(back_populates="channel")
    autopilot: Mapped["AutopilotConfig | None"] = relationship(back_populates="channel", uselist=False)
    members: Mapped[list["ChannelMember"]] = relationship(back_populates="channel")


class AutopilotConfig(Base):
    __tablename__ = "autopilot_configs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    channel_id: Mapped[int] = mapped_column(Integer, ForeignKey("channels.id"), unique=True, index=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    paused: Mapped[bool] = mapped_column(Boolean, default=False)
    posts_per_day: Mapped[int] = mapped_column(Integer, default=1)
    weekday_mask: Mapped[int] = mapped_column(Integer, default=127)
    publish_times: Mapped[list] = mapped_column(JSONB, default=list)
    generation_days: Mapped[int] = mapped_column(Integer, default=7)
    schedule_jitter_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    first_pipeline_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_pipeline_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    channel: Mapped[Channel] = relationship(back_populates="autopilot")


class AutopilotQueueItem(Base):
    __tablename__ = "autopilot_queue"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    channel_id: Mapped[int] = mapped_column(Integer, ForeignKey("channels.id"), index=True)
    owner_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"), index=True)
    draft_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("drafts.id"), index=True)
    scheduled_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    generation_layer: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(32), default=AutopilotQueueStatus.PENDING.value, index=True)
    er_score: Mapped[float | None] = mapped_column()
    content_hash: Mapped[str | None] = mapped_column(String(64), index=True)
    source_chat_id: Mapped[int | None] = mapped_column(BigInteger)
    source_message_id: Mapped[int | None] = mapped_column(BigInteger)
    source_text: Mapped[str | None] = mapped_column(Text)
    media_type: Mapped[str | None] = mapped_column(String(32))
    media_paths: Mapped[list | None] = mapped_column(JSONB, default=list)
    is_manual: Mapped[bool] = mapped_column(Boolean, default=False)
    fail_count: Mapped[int] = mapped_column(Integer, default=0)
    anthropic_batch_id: Mapped[str | None] = mapped_column(String(128), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    draft: Mapped["Draft | None"] = relationship(foreign_keys=[draft_id])


class AutopilotDedupEntry(Base):
    __tablename__ = "autopilot_dedup"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    channel_id: Mapped[int] = mapped_column(Integer, ForeignKey("channels.id"), index=True)
    content_hash: Mapped[str] = mapped_column(String(64), index=True)
    entities: Mapped[list | None] = mapped_column(JSONB)
    er_score: Mapped[float | None] = mapped_column()
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


if Vector is not None:
    AutopilotDedupEntry.embedding = mapped_column(Vector(384), nullable=True)  # type: ignore[attr-defined]
else:
    AutopilotDedupEntry.embedding = mapped_column(JSONB, nullable=True)  # type: ignore[attr-defined]


class PendingChannelLink(Base):
    """Каналы, куда бота добавили админом — ждут привязки к пользователю."""

    __tablename__ = "pending_channel_links"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    telegram_chat_id: Mapped[int] = mapped_column(BigInteger, unique=True, index=True)
    title: Mapped[str | None] = mapped_column(String(255))
    username: Mapped[str | None] = mapped_column(String(255))
    detected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class CompetitorSource(Base):
    __tablename__ = "competitor_sources"
    __table_args__ = (UniqueConstraint("channel_id", "source_username", name="uq_channel_source"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    channel_id: Mapped[int] = mapped_column(Integer, ForeignKey("channels.id"), index=True)
    source_username: Mapped[str] = mapped_column(String(255))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    channel: Mapped[Channel] = relationship(back_populates="competitors")


class ParsedPost(Base):
    __tablename__ = "parsed_posts"
    __table_args__ = (UniqueConstraint("source_chat_id", "source_message_id", name="uq_parsed_post"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source_chat_id: Mapped[int] = mapped_column(BigInteger, index=True)
    source_message_id: Mapped[int] = mapped_column(BigInteger, index=True)
    channel_id: Mapped[int] = mapped_column(Integer, ForeignKey("channels.id"), index=True)
    status: Mapped[str] = mapped_column(String(32), default=ParsedPostStatus.NEW.value, index=True)
    virality_score: Mapped[float | None] = mapped_column()
    raw_text: Mapped[str | None] = mapped_column(Text)
    media_type: Mapped[str | None] = mapped_column(String(32))
    media_paths: Mapped[list | None] = mapped_column(JSONB, default=list)
    parsed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Draft(Base):
    __tablename__ = "drafts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    channel_id: Mapped[int] = mapped_column(Integer, ForeignKey("channels.id"), index=True)
    owner_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"), index=True)
    status: Mapped[str] = mapped_column(String(32), default=DraftStatus.PENDING.value, index=True)
    source_type: Mapped[str] = mapped_column(String(32), default="manual")
    trend_dedup_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    autopilot_queue_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("autopilot_queue.id"), index=True)
    text: Mapped[str | None] = mapped_column(Text)
    media_paths: Mapped[list | None] = mapped_column(JSONB, default=list)
    inline_button_text: Mapped[str | None] = mapped_column(String(128))
    inline_button_url: Mapped[str | None] = mapped_column(String(512))
    image_prompt: Mapped[str | None] = mapped_column(Text)
    pin_after_publish: Mapped[bool] = mapped_column(Boolean, default=False)
    disable_notification: Mapped[bool] = mapped_column(Boolean, default=False)
    autodelete_hours: Mapped[int | None] = mapped_column(Integer)
    scheduled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    published_message_id: Mapped[int | None] = mapped_column(BigInteger)
    autopilot_notified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    publish_attempts: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    channel: Mapped[Channel] = relationship(back_populates="drafts")


class PromoCode(Base):
    __tablename__ = "promo_codes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    text_bonus: Mapped[int] = mapped_column(Integer, default=0)
    image_bonus: Mapped[int] = mapped_column(Integer, default=0)
    discount_percent: Mapped[int] = mapped_column(Integer, default=0)
    max_uses: Mapped[int | None] = mapped_column(Integer)
    used_count: Mapped[int] = mapped_column(Integer, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class PromoRedemption(Base):
    __tablename__ = "promo_redemptions"
    __table_args__ = (UniqueConstraint("user_id", "promo_code_id", name="uq_user_promo"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"), index=True)
    promo_code_id: Mapped[int] = mapped_column(Integer, ForeignKey("promo_codes.id"), index=True)
    redeemed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
