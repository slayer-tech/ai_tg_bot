"""Команда канала: владелец, админы и менеджеры."""

from __future__ import annotations

import logging

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from sqlalchemy import select

from app.admin_bot.channel_service import (
    can_invite_admin,
    can_invite_manager,
    can_kick_member,
    channel_label,
    get_active_channel,
    get_channel_member,
    is_channel_owner,
    leave_channel_membership,
    remove_channel_member,
    resolve_manager_username,
)
from app.admin_bot.ui import reply_callback, reply_message
from app.billing.credits import ReferralService
from app.billing.subscriptions import ensure_user_billing
from app.config import get_settings
from app.database import get_session_factory
from app.database.models import ChannelMember, ChannelMemberRole, User

logger = logging.getLogger(__name__)
router = Router(name="managers")
settings = get_settings()
referrals = ReferralService(settings)

_ROLE_LABEL = {
    ChannelMemberRole.ADMIN.value: "🛡 админ",
    ChannelMemberRole.MANAGER.value: "👤 менеджер",
}


async def _active_team_context(session, user_id: int, bot):
    channel = await get_active_channel(session, user_id, bot)
    if not channel:
        return None
    if is_channel_owner(channel, user_id):
        return channel, None
    member = await get_channel_member(session, channel.id, user_id)
    if not member:
        return None
    return channel, member


async def _member_name(session, user_id: int) -> str:
    user = await session.get(User, user_id)
    if user and user.username:
        return f"@{user.username}"
    return str(user_id)


async def _build_team_message(session, channel, actor_id: int, actor_member) -> tuple[str, InlineKeyboardMarkup | None]:
    members = (
        await session.scalars(select(ChannelMember).where(ChannelMember.channel_id == channel.id))
    ).all()
    owner = await session.get(User, channel.owner_id)
    owner_name = f"@{owner.username}" if owner and owner.username else str(channel.owner_id)

    actor_role = actor_member.role if actor_member else None
    is_owner = is_channel_owner(channel, actor_id)

    lines = [f"👥 <b>Команда канала</b> — {channel_label(channel)}\n", f"👑 <b>Владелец:</b> {owner_name}\n"]

    if is_owner:
        counters = await ensure_user_billing(session, owner, settings)
        lines.append(f"Лимит участников: <b>{counters.managers_used}</b> / <b>{counters.managers_limit}</b>\n")

    if members:
        lines.append("<b>Участники:</b>")
        for member in members:
            name = await _member_name(session, member.user_id)
            lines.append(f"• {_ROLE_LABEL.get(member.role, member.role)} {name}")
    else:
        lines.append("<i>Кроме владельца участников пока нет.</i>")

    if is_owner:
        lines.append("\nМенеджер: <code>/invite @username</code>")
        lines.append("Админ: <code>/invite_admin @username</code>")
    elif actor_role == ChannelMemberRole.ADMIN.value:
        lines.append("\nМенеджер: <code>/invite @username</code>")
    else:
        lines.append("\nВыйти из команды: <code>/leave</code>")

    kick_rows: list[list[InlineKeyboardButton]] = []
    for member in members:
        if can_kick_member(
            channel,
            actor_id,
            actor_role=actor_role,
            target_role=member.role,
        ):
            name = await _member_name(session, member.user_id)
            kick_rows.append(
                [
                    InlineKeyboardButton(
                        text=f"❌ Убрать {name}",
                        callback_data=f"mgr:kick:{member.user_id}",
                    )
                ]
            )

    kb = InlineKeyboardMarkup(inline_keyboard=kick_rows) if kick_rows else None
    return "\n".join(lines), kb


@router.message(Command("managers"))
async def cmd_managers(message: Message, state: FSMContext) -> None:
    factory = get_session_factory()
    async with factory() as session:
        ctx = await _active_team_context(session, message.from_user.id, message.bot)
        if not ctx:
            await reply_message(message, state, "Сначала подключите канал или выберите активный.")
            return
        channel, actor_member = ctx
        text, kb = await _build_team_message(session, channel, message.from_user.id, actor_member)
        await session.commit()
    await reply_message(message, state, text, reply_markup=kb)


@router.callback_query(F.data == "mgr:list")
async def on_managers_list(callback: CallbackQuery, state: FSMContext) -> None:
    factory = get_session_factory()
    async with factory() as session:
        ctx = await _active_team_context(session, callback.from_user.id, callback.bot)
        if not ctx:
            await callback.answer("Нет активного канала", show_alert=True)
            return
        channel, actor_member = ctx
        text, kb = await _build_team_message(session, channel, callback.from_user.id, actor_member)
        await session.commit()
    await reply_callback(callback, state, text, reply_markup=kb)
    await callback.answer()


async def _invite_member(
    message: Message,
    state: FSMContext,
    *,
    role: ChannelMemberRole,
) -> None:
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) < 2:
        cmd = "/invite_admin" if role == ChannelMemberRole.ADMIN else "/invite"
        await reply_message(message, state, f"Формат: <code>{cmd} @username</code>")
        return

    username = resolve_manager_username(parts[1])
    if not username:
        await reply_message(message, state, "Укажите @username.")
        return

    factory = get_session_factory()
    async with factory() as session:
        actor = await referrals.ensure_user(session, message.from_user.id, message.from_user.username)
        channel = await get_active_channel(session, message.from_user.id, message.bot)
        if not channel:
            await reply_message(message, state, "Сначала выберите активный канал.")
            return

        if role == ChannelMemberRole.ADMIN:
            if not can_invite_admin(channel, actor.id):
                await reply_message(message, state, "Только владелец может назначать админов.")
                return
        elif not await can_invite_manager(session, channel, actor.id):
            await reply_message(message, state, "Нет прав приглашать менеджеров.")
            return

        owner = await session.get(User, channel.owner_id)
        counters = await ensure_user_billing(session, owner, settings)
        if counters.managers_used >= counters.managers_limit:
            await reply_message(message, state, "❌ Достигнут лимит участников по тарифу владельца.")
            return

        invitee = await session.scalar(select(User).where(User.username == username))
        if not invitee:
            await reply_message(
                message,
                state,
                f"Пользователь @{username} ещё не запускал бота. Пусть нажмёт /start.",
            )
            return
        if invitee.id == channel.owner_id:
            await reply_message(message, state, "Владелец уже управляет каналом.")
            return

        existing = await session.scalar(
            select(ChannelMember).where(
                ChannelMember.channel_id == channel.id,
                ChannelMember.user_id == invitee.id,
            )
        )
        if existing:
            await reply_message(message, state, "Этот пользователь уже в команде канала.")
            return

        session.add(
            ChannelMember(
                channel_id=channel.id,
                user_id=invitee.id,
                role=role.value,
                invited_by_id=actor.id,
            )
        )
        counters.managers_used += 1
        await session.commit()

    label = "админ" if role == ChannelMemberRole.ADMIN else "менеджер"
    await reply_message(message, state, f"✅ @{username} добавлен как {label} канала.")


@router.message(Command("invite"))
async def cmd_invite(message: Message, state: FSMContext) -> None:
    await _invite_member(message, state, role=ChannelMemberRole.MANAGER)


@router.message(Command("invite_admin"))
async def cmd_invite_admin(message: Message, state: FSMContext) -> None:
    await _invite_member(message, state, role=ChannelMemberRole.ADMIN)


@router.message(Command("leave"))
async def cmd_leave(message: Message, state: FSMContext) -> None:
    factory = get_session_factory()
    async with factory() as session:
        channel = await get_active_channel(session, message.from_user.id, message.bot)
        if not channel:
            await reply_message(message, state, "Нет активного канала.")
            return
        if is_channel_owner(channel, message.from_user.id):
            await reply_message(
                message,
                state,
                "Владелец не может «выйти» — только отключить канал в списке каналов.",
            )
            return
        ok = await leave_channel_membership(
            session, message.from_user.id, channel.id, settings=settings
        )
        await session.commit()

    if not ok:
        await reply_message(message, state, "Вы не состоите в команде этого канала.")
        return
    await reply_message(message, state, f"✅ Вы вышли из команды канала {channel_label(channel)}.")


@router.message(Command("kick"))
async def cmd_kick(message: Message, state: FSMContext) -> None:
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) < 2:
        await reply_message(message, state, "Формат: <code>/kick @username</code>")
        return

    username = resolve_manager_username(parts[1])
    if not username:
        await reply_message(message, state, "Укажите @username.")
        return

    factory = get_session_factory()
    async with factory() as session:
        ctx = await _active_team_context(session, message.from_user.id, message.bot)
        if not ctx:
            await reply_message(message, state, "Нет активного канала.")
            return
        channel, actor_member = ctx
        actor_role = actor_member.role if actor_member else None

        target = await session.scalar(select(User).where(User.username == username))
        if not target:
            await reply_message(message, state, f"Пользователь @{username} не найден.")
            return

        member = await get_channel_member(session, channel.id, target.id)
        if not member:
            await reply_message(message, state, "Этот пользователь не в команде канала.")
            return

        if not can_kick_member(
            channel,
            message.from_user.id,
            actor_role=actor_role,
            target_role=member.role,
        ):
            await reply_message(message, state, "Нет прав убрать этого участника.")
            return

        await remove_channel_member(session, channel, target.id, settings=settings)
        await session.commit()

    await reply_message(message, state, f"✅ @{username} убран из команды канала.")


@router.callback_query(F.data.startswith("mgr:kick:"))
async def on_kick_member(callback: CallbackQuery, state: FSMContext) -> None:
    target_user_id = int(callback.data.split(":")[-1])
    factory = get_session_factory()
    async with factory() as session:
        ctx = await _active_team_context(session, callback.from_user.id, callback.bot)
        if not ctx:
            await callback.answer("Нет активного канала", show_alert=True)
            return
        channel, actor_member = ctx
        actor_role = actor_member.role if actor_member else None

        member = await get_channel_member(session, channel.id, target_user_id)
        if not member:
            await callback.answer("Участник не найден", show_alert=True)
            return

        if not can_kick_member(
            channel,
            callback.from_user.id,
            actor_role=actor_role,
            target_role=member.role,
        ):
            await callback.answer("Нет прав", show_alert=True)
            return

        name = await _member_name(session, target_user_id)
        await remove_channel_member(session, channel, target_user_id, settings=settings)
        text, kb = await _build_team_message(session, channel, callback.from_user.id, actor_member)
        await session.commit()

    await reply_callback(callback, state, f"✅ {name} убран из команды.\n\n{text}", reply_markup=kb)
    await callback.answer()
