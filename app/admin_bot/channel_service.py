"""Проверка и привязка Telegram-каналов к пользователю."""

from __future__ import annotations

import logging
from dataclasses import dataclass

from aiogram import Bot
from aiogram.types import Chat, ChatMemberAdministrator, ChatMemberOwner, Message
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models import (
    AutopilotConfig,
    AutopilotQueueItem,
    AutopilotQueueStatus,
    Channel,
    ChannelMember,
    ChannelMemberRole,
    CompetitorSource,
    Draft,
    DraftStatus,
    User,
)
from app.parser.discovery import normalize_channel_username

logger = logging.getLogger(__name__)

CHANNEL_ALREADY_REGISTERED = (
    "Этот канал уже зарегистрирован в системе под другим аккаунтом. "
    "Передача прав или повторное использование для обнуления бесплатных лимитов невозможны."
)


@dataclass
class AccessCheck:
    ok: bool
    error: str | None = None


def extract_forward_channel(message: Message) -> Chat | None:
    """Достаёт канал из пересланного поста (старый и новый формат Telegram)."""
    if message.forward_from_chat and message.forward_from_chat.type == "channel":
        return message.forward_from_chat

    origin = message.forward_origin
    if origin is None:
        return None

    chat = getattr(origin, "chat", None)
    if chat is not None and chat.type == "channel":
        return chat

    sender_chat = getattr(origin, "sender_chat", None)
    if sender_chat is not None and sender_chat.type == "channel":
        return sender_chat

    return None


async def check_bot_access(bot: Bot, chat_id: int) -> AccessCheck:
    try:
        member = await bot.get_chat_member(chat_id, bot.id)
    except Exception as exc:
        logger.warning("get_chat_member bot failed %s: %s", chat_id, exc)
        return AccessCheck(False, "Не удалось получить доступ к каналу. Перешлите пост из канала.")

    if not isinstance(member, ChatMemberAdministrator):
        return AccessCheck(
            False,
            "Бот не является администратором.\n\n"
            "Добавьте бота в канал как админа с правами:\n"
            "• публикация сообщений\n"
            "• удаление сообщений",
        )

    missing: list[str] = []
    if not member.can_post_messages:
        missing.append("публикация")
    if not member.can_delete_messages:
        missing.append("удаление")

    if missing:
        return AccessCheck(False, f"Боту не хватает прав: {', '.join(missing)}")

    return AccessCheck(True)


async def check_user_is_admin(bot: Bot, chat_id: int, user_id: int) -> bool:
    try:
        member = await bot.get_chat_member(chat_id, user_id)
    except Exception:
        return False
    return isinstance(member, (ChatMemberAdministrator, ChatMemberOwner))


async def resolve_channel_chat_id(bot: Bot, text: str) -> int | None:
    username = normalize_channel_username(text.strip())
    if not username:
        return None
    try:
        chat = await bot.get_chat(f"@{username}")
    except Exception:
        return None
    if chat.type != "channel":
        return None
    return chat.id


async def link_channel(
    session: AsyncSession,
    bot: Bot,
    *,
    user_id: int,
    chat_id: int,
    set_active: bool = True,
) -> tuple[Channel | None, str | None]:
    bot_access = await check_bot_access(bot, chat_id)
    if not bot_access.ok:
        return None, bot_access.error

    if not await check_user_is_admin(bot, chat_id, user_id):
        return None, "Вы не администратор этого канала. Подключать может только админ."

    try:
        chat = await bot.get_chat(chat_id)
    except Exception:
        return None, "Канал не найден."

    existing = await session.scalar(select(Channel).where(Channel.telegram_chat_id == chat_id))
    if existing and existing.owner_id != user_id:
        return None, CHANNEL_ALREADY_REGISTERED

    if existing:
        channel = existing
    else:
        channel = Channel(owner_id=user_id, telegram_chat_id=chat_id)
        session.add(channel)
        await session.flush()

    channel.title = chat.title
    channel.username = chat.username
    channel.is_bot_connected = True
    channel.is_active = True

    user = await session.get(User, user_id)
    if user and set_active:
        user.active_channel_id = channel.id

    await session.flush()
    return channel, None


async def refresh_channel_access(session: AsyncSession, bot: Bot, channel: Channel) -> AccessCheck:
    check = await check_bot_access(bot, channel.telegram_chat_id)
    channel.is_bot_connected = check.ok
    channel.is_active = check.ok
    await session.flush()
    return check


async def get_user_channels(session: AsyncSession, user_id: int) -> list[Channel]:
    owned = await session.execute(
        select(Channel)
        .where(Channel.owner_id == user_id, Channel.is_active.is_(True))
        .order_by(Channel.id.desc())
    )
    owned_list = list(owned.scalars().all())
    manager_ids = await _manager_channel_ids(session, user_id)
    if not manager_ids:
        return owned_list
    managed = await session.scalars(
        select(Channel).where(Channel.id.in_(manager_ids), Channel.is_active.is_(True))
    )
    seen = {c.id for c in owned_list}
    for ch in managed.all():
        if ch.id not in seen:
            owned_list.append(ch)
    return owned_list


async def get_connected_channels(session: AsyncSession, user_id: int) -> list[Channel]:
    channels = await get_user_channels(session, user_id)
    return [c for c in channels if c.is_bot_connected]


async def get_active_channel(
    session: AsyncSession,
    user_id: int,
    bot: Bot | None = None,
) -> Channel | None:
    user = await session.get(User, user_id)
    if not user:
        return None

    if user.active_channel_id:
        ch = await session.get(Channel, user.active_channel_id)
        if ch and ch.is_active and await user_can_access_channel(session, user_id, ch.id):
            if bot and not ch.is_bot_connected:
                await refresh_channel_access(session, bot, ch)
            if ch.is_bot_connected:
                return ch

    connected = await get_connected_channels(session, user_id)
    if not connected and bot:
        for ch in await get_user_channels(session, user_id):
            await refresh_channel_access(session, bot, ch)
        connected = await get_connected_channels(session, user_id)

    if not connected:
        return None

    user.active_channel_id = connected[0].id
    await session.flush()
    return connected[0]


def is_channel_operational(channel: Channel | None) -> bool:
    """Канал подключён и доступен для любого функционала бота."""
    return bool(channel and channel.is_active and channel.is_bot_connected)


async def stop_channel_operations(session: AsyncSession, channel: Channel) -> None:
    """Останавливает autopilot, очередь, источники и запланированные посты."""
    cfg = await session.scalar(
        select(AutopilotConfig).where(AutopilotConfig.channel_id == channel.id)
    )
    if cfg:
        cfg.enabled = False
        cfg.paused = True

    for source in (
        await session.scalars(
            select(CompetitorSource).where(CompetitorSource.channel_id == channel.id)
        )
    ).all():
        source.is_active = False

    active_queue_statuses = (
        AutopilotQueueStatus.PENDING.value,
        AutopilotQueueStatus.GENERATING.value,
        AutopilotQueueStatus.READY.value,
    )
    for item in (
        await session.scalars(
            select(AutopilotQueueItem).where(
                AutopilotQueueItem.channel_id == channel.id,
                AutopilotQueueItem.status.in_(active_queue_statuses),
            )
        )
    ).all():
        item.status = AutopilotQueueStatus.FAILED.value

    for draft in (
        await session.scalars(
            select(Draft).where(
                Draft.channel_id == channel.id,
                Draft.status == DraftStatus.SCHEDULED.value,
            )
        )
    ).all():
        draft.status = DraftStatus.MISSED.value

    for user in (
        await session.scalars(select(User).where(User.active_channel_id == channel.id))
    ).all():
        user.active_channel_id = None


async def deactivate_channel(session: AsyncSession, channel: Channel) -> None:
    """Полное отключение канала: весь функционал бота для него выключается."""
    await stop_channel_operations(session, channel)
    channel.is_active = False
    channel.is_bot_connected = False
    await session.flush()


async def get_usable_channel(
    session: AsyncSession,
    channel_id: int,
    user_id: int,
) -> Channel | None:
    """Канал доступен пользователю и не отключён."""
    channel = await session.get(Channel, channel_id)
    if not channel or not is_channel_operational(channel):
        return None
    if not await user_can_access_channel(session, user_id, channel_id):
        return None
    return channel


async def set_active_channel(session: AsyncSession, user_id: int, channel_id: int) -> Channel | None:
    channel = await session.get(Channel, channel_id)
    if not channel or not is_channel_operational(channel):
        return None
    if not await user_can_access_channel(session, user_id, channel_id):
        return None
    user = await session.get(User, user_id)
    if user:
        user.active_channel_id = channel_id
        await session.flush()
    return channel


def channel_role_label(channel: Channel, user_id: int, *, member_role: str | None = None) -> str:
    if channel.owner_id == user_id:
        return "владелец"
    if member_role == ChannelMemberRole.ADMIN.value:
        return "админ"
    return "менеджер"


async def get_channel_member(
    session: AsyncSession, channel_id: int, user_id: int
) -> ChannelMember | None:
    return await session.scalar(
        select(ChannelMember).where(
            ChannelMember.channel_id == channel_id,
            ChannelMember.user_id == user_id,
        )
    )


def is_channel_owner(channel: Channel, user_id: int) -> bool:
    return channel.owner_id == user_id


def can_disconnect_channel(channel: Channel, user_id: int) -> bool:
    return is_channel_owner(channel, user_id)


def can_invite_admin(channel: Channel, user_id: int) -> bool:
    return is_channel_owner(channel, user_id)


async def can_invite_manager(session: AsyncSession, channel: Channel, user_id: int) -> bool:
    if is_channel_owner(channel, user_id):
        return True
    member = await get_channel_member(session, channel.id, user_id)
    return member is not None and member.role == ChannelMemberRole.ADMIN.value


def can_kick_member(
    channel: Channel,
    actor_id: int,
    *,
    actor_role: str | None,
    target_role: str,
) -> bool:
    if is_channel_owner(channel, actor_id):
        return target_role in (ChannelMemberRole.ADMIN.value, ChannelMemberRole.MANAGER.value)
    if actor_role == ChannelMemberRole.ADMIN.value:
        return target_role == ChannelMemberRole.MANAGER.value
    return False


async def leave_channel_membership(
    session: AsyncSession,
    user_id: int,
    channel_id: int,
    *,
    settings,
) -> bool:
    """Участник команды (админ/менеджер) выходит из канала — не отключая канал."""
    channel = await session.get(Channel, channel_id)
    if not channel or is_channel_owner(channel, user_id):
        return False
    member = await get_channel_member(session, channel_id, user_id)
    if not member:
        return False

    from app.billing.subscriptions import ensure_user_billing

    owner = await session.get(User, channel.owner_id)
    if owner:
        counters = await ensure_user_billing(session, owner, settings)
        if counters.managers_used > 0:
            counters.managers_used -= 1

    await session.delete(member)
    user = await session.get(User, user_id)
    if user and user.active_channel_id == channel_id:
        user.active_channel_id = None
    await session.flush()
    return True


async def remove_channel_member(
    session: AsyncSession,
    channel: Channel,
    target_user_id: int,
    *,
    settings,
) -> ChannelMember | None:
    member = await get_channel_member(session, channel.id, target_user_id)
    if not member:
        return None

    from app.billing.subscriptions import ensure_user_billing

    owner = await session.get(User, channel.owner_id)
    if owner:
        counters = await ensure_user_billing(session, owner, settings)
        if counters.managers_used > 0:
            counters.managers_used -= 1

    target_user = await session.get(User, target_user_id)
    if target_user and target_user.active_channel_id == channel.id:
        target_user.active_channel_id = None

    await session.delete(member)
    await session.flush()
    return member


async def unlink_channel(session: AsyncSession, user_id: int, channel_id: int) -> bool:
    """Отвязка канала владельцем (запись и usage остаются для анти-фрода)."""
    channel = await session.get(Channel, channel_id)
    if not channel or channel.owner_id != user_id:
        return False
    await deactivate_channel(session, channel)
    return True


def channel_label(channel: Channel) -> str:
    if channel.username:
        return f"@{channel.username}"
    return channel.title or f"Канал #{channel.id}"


def resolve_manager_username(text: str) -> str | None:
    raw = text.strip().lstrip("@")
    return raw if raw else None


async def _manager_channel_ids(session: AsyncSession, user_id: int) -> list[int]:
    rows = await session.scalars(
        select(ChannelMember.channel_id).where(ChannelMember.user_id == user_id)
    )
    return list(rows.all())


async def user_can_access_channel(session: AsyncSession, user_id: int, channel_id: int) -> bool:
    channel = await session.get(Channel, channel_id)
    if not channel or not is_channel_operational(channel):
        return False
    if channel.owner_id == user_id:
        return True
    member = await session.scalar(
        select(ChannelMember).where(
            ChannelMember.channel_id == channel_id,
            ChannelMember.user_id == user_id,
        )
    )
    return member is not None


async def get_owner_id_for_channel(session: AsyncSession, channel_id: int) -> int | None:
    channel = await session.get(Channel, channel_id)
    return channel.owner_id if channel else None
