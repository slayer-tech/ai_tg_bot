import logging

from aiogram import F, Router
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from app.admin_bot.menu import build_main_keyboard, build_main_text
from app.admin_bot.states import OnboardingStates
from app.admin_bot.ui import reply_callback, reply_message
from app.billing.credits import ReferralService
from app.config import get_settings
from app.database import get_session_factory

logger = logging.getLogger(__name__)
router = Router(name="start")
referrals = ReferralService()
settings = get_settings()


@router.message(CommandStart())
async def cmd_start(message: Message, state: FSMContext) -> None:
    factory = get_session_factory()
    async with factory() as session:
        user = await referrals.ensure_user(session, message.from_user.id, message.from_user.username)
        args = (message.text or "").split(maxsplit=1)
        if len(args) > 1 and args[1].startswith("ref_"):
            await referrals.apply_referral(session, user, args[1][4:])
        kb, active = await build_main_keyboard(session, message.bot, user.id)
        text = await build_main_text(session, message.bot, user, settings, use_welcome=True)
        await session.commit()

    if active is None:
        await state.set_state(OnboardingStates.waiting_channel_forward)
    await reply_message(message, state, text, reply_markup=kb)


@router.message(Command("menu"))
async def cmd_menu(message: Message, state: FSMContext) -> None:
    factory = get_session_factory()
    async with factory() as session:
        user = await referrals.ensure_user(session, message.from_user.id)
        kb, _ = await build_main_keyboard(session, message.bot, user.id)
        text = await build_main_text(session, message.bot, user, settings)
        await session.commit()
    await reply_message(message, state, text, reply_markup=kb)


@router.callback_query(F.data == "menu:show")
async def on_menu_callback(callback: CallbackQuery, state: FSMContext) -> None:
    factory = get_session_factory()
    async with factory() as session:
        user = await referrals.ensure_user(session, callback.from_user.id)
        kb, _ = await build_main_keyboard(session, callback.bot, user.id)
        text = await build_main_text(session, callback.bot, user, settings)
        await session.commit()
    await reply_callback(callback, state, text, reply_markup=kb)
    await callback.answer()


@router.message(Command("help"))
async def cmd_help(message: Message, state: FSMContext) -> None:
    hint = "Откройте приложение через кнопку в меню — там весь функционал."
    if settings.mini_app_url:
        hint += f"\n\nMini App: {settings.mini_app_url}"
    factory = get_session_factory()
    async with factory() as session:
        kb, _ = await build_main_keyboard(session, message.bot, message.from_user.id)
        await session.commit()
    await reply_message(message, state, hint, reply_markup=kb)
