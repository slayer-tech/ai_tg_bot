from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from app.database.models import Channel


def magic_report_kb(channel_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="✏️ Изменить подпись", callback_data=f"magic:footer:{channel_id}"),
                InlineKeyboardButton(text="🕒 Изменить тайминги", callback_data=f"magic:slots:{channel_id}"),
            ],
            [InlineKeyboardButton(text="🔍 Похожие каналы", callback_data=f"magic:competitors:{channel_id}")],
            [InlineKeyboardButton(text="« Назад", callback_data="menu:show")],
        ]
    )


def help_hub_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="🚀 С чего начать", callback_data="help:start")],
            [InlineKeyboardButton(text="✍️ Создание постов", callback_data="help:content")],
            [InlineKeyboardButton(text="📝 Черновик и публикация", callback_data="help:draft")],
            [InlineKeyboardButton(text="📋 Форматы ввода", callback_data="help:formats")],
            [InlineKeyboardButton(text="⚙️ Настройки и команды", callback_data="help:advanced")],
            [InlineKeyboardButton(text="« Главное меню", callback_data="menu:show")],
        ]
    )


def help_section_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="« К справке", callback_data="help:show")],
            [InlineKeyboardButton(text="« Главное меню", callback_data="menu:show")],
        ]
    )


def connect_only_kb() -> InlineKeyboardMarkup:
    """Экран до подключения канала — без дублирующей кнопки «Подключить»."""
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="📖 Помощь", callback_data="help:show")],
        ]
    )


def onboarding_jitter_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="✅ Да, сдвигать ±7–23 мин",
                    callback_data="setup:jitter:1",
                )
            ],
            [
                InlineKeyboardButton(
                    text="❌ Нет, ровно в указанное время",
                    callback_data="setup:jitter:0",
                )
            ],
        ]
    )


def onboarding_competitors_kb(usernames: list[str], channel_id: int) -> InlineKeyboardMarkup:
    return competitors_kb(usernames, channel_id, back="onboarding")


def connect_flow_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="« Назад", callback_data="channel:back")],
        ]
    )


def main_menu_kb(
    active: Channel | None = None,
    channels: list[Channel] | None = None,
) -> InlineKeyboardMarkup:
    _ = channels
    rows: list[list[InlineKeyboardButton]] = []

    if active:
        label = active.title or active.username or f"Канал #{active.id}"
        if len(label) > 28:
            label = label[:25] + "…"
        rows.append([InlineKeyboardButton(text=f"📢 {label}", callback_data="channel:list")])

    rows.extend(
        [
            [InlineKeyboardButton(text="📝 Планировщик", callback_data="menu:planner")],
            [InlineKeyboardButton(text="🚀 Autopilot", callback_data="menu:autopilot")],
            [InlineKeyboardButton(text="👋 Welcome-бот", callback_data="menu:welcome")],
            [InlineKeyboardButton(text="➕ Добавить канал", callback_data="channel:connect")],
            [InlineKeyboardButton(text="📖 Помощь", callback_data="help:show")],
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def planner_section_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="🤖 Из трендов", callback_data="content:trend")],
            [InlineKeyboardButton(text="💡 По идее", callback_data="content:idea")],
            [InlineKeyboardButton(text="✍️ Ручной пост", callback_data="content:manual")],
            [InlineKeyboardButton(text="📅 Календарь", callback_data="calendar:week")],
            [InlineKeyboardButton(text="⚙️ Настройки", callback_data="settings:menu")],
            [InlineKeyboardButton(text="« Главное меню", callback_data="menu:show")],
        ]
    )


def autopilot_section_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="⚙️ Управление", callback_data="autopilot:menu")],
            [InlineKeyboardButton(text="✨ Похожие каналы", callback_data="autopilot:competitors")],
            [InlineKeyboardButton(text="📋 Очередь", callback_data="autopilot:queue")],
            [InlineKeyboardButton(text="📊 Статистика", callback_data="autopilot:stats")],
            [InlineKeyboardButton(text="« Главное меню", callback_data="menu:show")],
        ]
    )


def welcome_section_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="➕ Подключить бота", callback_data="welcome:setup")],
            [InlineKeyboardButton(text="« Главное меню", callback_data="menu:show")],
        ]
    )


def channel_list_kb(channels: list[Channel], active_id: int | None, user_id: int) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    for ch in channels:
        mark = "✓ " if ch.id == active_id else ""
        name = ch.title or (f"@{ch.username}" if ch.username else f"#{ch.id}")
        if len(name) > 22:
            name = name[:19] + "…"
        status = "" if ch.is_bot_connected else " ⚠️"
        role = "" if ch.owner_id == user_id else " 👤"
        rows.append(
            [
                InlineKeyboardButton(
                    text=f"{mark}{name}{role}{status}",
                    callback_data=f"channel:switch:{ch.id}",
                )
            ]
        )
    active = next((c for c in channels if c.id == active_id), None)
    if active:
        if active.owner_id == user_id:
            rows.append(
                [InlineKeyboardButton(text="🗑 Отключить канал", callback_data=f"channel:delete:{active.id}")]
            )
        else:
            rows.append(
                [InlineKeyboardButton(text="🚪 Выйти из канала", callback_data=f"channel:leave:{active.id}")]
            )
    rows.append([InlineKeyboardButton(text="➕ Подключить ещё", callback_data="channel:connect")])
    rows.append([InlineKeyboardButton(text="« Назад", callback_data="menu:show")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def autodelete_label(hours: int | None) -> str:
    if hours is None:
        return "⏱ Автоудаление: выкл"
    if hours == 1:
        return "⏱ Автоудаление: 1 ч"
    return f"⏱ Автоудаление: {hours} ч"


def autodelete_kb(draft_id: int, current: int | None) -> InlineKeyboardMarkup:
    def mark(h: int | None) -> str:
        return " ✓" if current == h else ""

    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=f"Выкл{mark(None)}", callback_data=f"draft:{draft_id}:ad_none")],
            [
                InlineKeyboardButton(text=f"1 ч{mark(1)}", callback_data=f"draft:{draft_id}:ad_1"),
                InlineKeyboardButton(text=f"24 ч{mark(24)}", callback_data=f"draft:{draft_id}:ad_24"),
                InlineKeyboardButton(text=f"48 ч{mark(48)}", callback_data=f"draft:{draft_id}:ad_48"),
            ],
            [InlineKeyboardButton(text="« Назад", callback_data=f"draft:{draft_id}:back")],
        ]
    )


def draft_cancel_kb(draft_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="« Отмена", callback_data=f"draft:{draft_id}:back")],
        ]
    )


def draft_published_kb(
    draft_id: int,
    *,
    autodelete_hours: int | None,
    calendar_day: str | None = None,
) -> InlineKeyboardMarkup:
    """Клавиатура для уже опубликованного поста."""
    rows: list[list[InlineKeyboardButton]] = [
        [
            InlineKeyboardButton(
                text=autodelete_label(autodelete_hours),
                callback_data=f"draft:{draft_id}:autodelete",
            )
        ],
        [InlineKeyboardButton(text="🗑 Удалить", callback_data=f"draft:{draft_id}:delete")],
    ]
    if calendar_day:
        rows.append([InlineKeyboardButton(text="« К дню", callback_data=f"calendar:d:{calendar_day}")])
    else:
        rows.append([InlineKeyboardButton(text="« Назад", callback_data="menu:show")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def draft_kb(draft_id: int, autodelete_hours: int | None = None) -> InlineKeyboardMarkup:
    _ = autodelete_hours
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="✏️ Редактировать", callback_data=f"draft:{draft_id}:menu_edit"),
                InlineKeyboardButton(text="🤖 ИИ", callback_data=f"draft:{draft_id}:menu_ai"),
            ],
            [InlineKeyboardButton(text="🚀 Опубликовать", callback_data=f"draft:{draft_id}:menu_publish")],
            [
                InlineKeyboardButton(text="⚙️ Ещё", callback_data=f"draft:{draft_id}:menu_more"),
                InlineKeyboardButton(text="🗑 Удалить", callback_data=f"draft:{draft_id}:delete"),
            ],
        ]
    )


def draft_edit_menu_kb(draft_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="📝 Текст", callback_data=f"draft:{draft_id}:edit_text")],
            [InlineKeyboardButton(text="🖼 Картинка", callback_data=f"draft:{draft_id}:edit_image")],
            [InlineKeyboardButton(text="🔗 Кнопка под постом", callback_data=f"draft:{draft_id}:edit_button")],
            [InlineKeyboardButton(text="« Назад", callback_data=f"draft:{draft_id}:back")],
        ]
    )


def draft_ai_menu_kb(draft_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="📝 Правка текста", callback_data=f"draft:{draft_id}:ai_text")],
            [InlineKeyboardButton(text="🎨 Картинка", callback_data=f"draft:{draft_id}:ai_image")],
            [InlineKeyboardButton(text="« Назад", callback_data=f"draft:{draft_id}:back")],
        ]
    )


def draft_publish_menu_kb(draft_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="🚀 Сейчас", callback_data=f"draft:{draft_id}:publish")],
            [InlineKeyboardButton(text="🕒 В расписание", callback_data=f"draft:{draft_id}:schedule")],
            [InlineKeyboardButton(text="« Назад", callback_data=f"draft:{draft_id}:back")],
        ]
    )


def draft_more_menu_kb(draft_id: int, autodelete_hours: int | None) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=autodelete_label(autodelete_hours),
                    callback_data=f"draft:{draft_id}:autodelete",
                )
            ],
            [InlineKeyboardButton(text="« Назад", callback_data=f"draft:{draft_id}:back")],
        ]
    )


def ai_text_submenu_kb(draft_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="Короче", callback_data=f"draft:{draft_id}:ai_short")],
            [InlineKeyboardButton(text="Добавить юмор", callback_data=f"draft:{draft_id}:ai_humor")],
            [InlineKeyboardButton(text="« Назад", callback_data=f"draft:{draft_id}:back")],
        ]
    )


def aspect_kb(draft_id: int | None = None) -> InlineKeyboardMarkup:
    rows = [
        [
            InlineKeyboardButton(text="Вертикальный 3:4", callback_data="aspect:vertical"),
            InlineKeyboardButton(text="Квадрат 1:1", callback_data="aspect:square"),
            InlineKeyboardButton(text="Горизонтальный 16:9", callback_data="aspect:horizontal"),
        ],
    ]
    if draft_id is not None:
        rows.append([InlineKeyboardButton(text="« Назад", callback_data=f"draft:{draft_id}:back")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def idea_mode_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="Просто промпт", callback_data="idea:prompt")],
            [InlineKeyboardButton(text="Пример поста", callback_data="idea:reference")],
        ]
    )


def competitors_kb(usernames: list[str], channel_id: int, *, back: str = "comp") -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton(text=f"❌ @{u}", callback_data=f"comp:del:{channel_id}:{u}")]
        for u in usernames
    ]
    rows.append([InlineKeyboardButton(text="🔎 Найти похожие", callback_data=f"sources:discover:{channel_id}")])
    rows.append([InlineKeyboardButton(text="➕ Добавить канал", callback_data=f"comp:add:{channel_id}")])
    rows.append([InlineKeyboardButton(text="✅ Сохранить", callback_data=f"comp:save:{channel_id}")])
    if back == "settings":
        rows.append([InlineKeyboardButton(text="« Назад", callback_data="settings:menu")])
    elif back == "autopilot":
        rows.append([InlineKeyboardButton(text="« Назад", callback_data="menu:autopilot")])
    elif back == "magic":
        rows.append([InlineKeyboardButton(text="« Назад", callback_data=f"comp:back:{channel_id}")])
    elif back != "onboarding":
        rows.append([InlineKeyboardButton(text="« Назад", callback_data=f"comp:back:{channel_id}")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def exhausted_sources_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="💡 Дать идею", callback_data="content:idea")],
            [InlineKeyboardButton(text="✨ Похожие каналы", callback_data="settings:competitors")],
        ]
    )


def autopilot_posts_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="1", callback_data="autopilot:ppd:1"),
                InlineKeyboardButton(text="2", callback_data="autopilot:ppd:2"),
                InlineKeyboardButton(text="3", callback_data="autopilot:ppd:3"),
            ],
            [
                InlineKeyboardButton(text="4", callback_data="autopilot:ppd:4"),
                InlineKeyboardButton(text="5", callback_data="autopilot:ppd:5"),
            ],
            [InlineKeyboardButton(text="« Отмена", callback_data="menu:autopilot")],
        ]
    )


def autopilot_weekdays_kb(mask: int) -> InlineKeyboardMarkup:
    from app.autopilot.weekdays import WEEKDAY_BITS, WEEKDAY_LABELS

    row: list[InlineKeyboardButton] = []
    rows: list[list[InlineKeyboardButton]] = []
    for i, (label, bit) in enumerate(zip(WEEKDAY_LABELS, WEEKDAY_BITS, strict=True)):
        mark = "✅" if mask & bit else "⬜"
        row.append(InlineKeyboardButton(text=f"{mark}{label}", callback_data=f"autopilot:wd:{i}"))
        if len(row) == 4:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows.append([InlineKeyboardButton(text="Далее →", callback_data="autopilot:wd:done")])
    rows.append([InlineKeyboardButton(text="« Отмена", callback_data="menu:autopilot")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def autopilot_manage_kb(enabled: bool, paused: bool) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = [
        [InlineKeyboardButton(text="✏️ Изменить", callback_data="autopilot:setup")],
    ]
    if enabled and not paused:
        rows.append([InlineKeyboardButton(text="⏸ Пауза", callback_data="autopilot:pause")])
    elif paused or not enabled:
        rows.append([InlineKeyboardButton(text="▶️ Возобновить", callback_data="autopilot:resume")])
    rows.append([InlineKeyboardButton(text="📋 Очередь", callback_data="autopilot:queue")])
    rows.append([InlineKeyboardButton(text="📊 Статистика", callback_data="autopilot:stats")])
    rows.append([InlineKeyboardButton(text="🛑 Отключить", callback_data="autopilot:disable")])
    rows.append([InlineKeyboardButton(text="« Меню", callback_data="menu:autopilot")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def autopilot_style_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="✅ Оставить", callback_data="autopilot:style:keep"),
                InlineKeyboardButton(text="✏️ Изменить", callback_data="autopilot:style:change"),
            ],
            [InlineKeyboardButton(text="« Отмена", callback_data="menu:autopilot")],
        ]
    )


def autopilot_queue_item_kb(item_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="🚀 Выложить сейчас", callback_data=f"autopilot:publish:{item_id}")],
            [InlineKeyboardButton(text="📅 Перенести", callback_data=f"autopilot:reschedule:{item_id}")],
            [InlineKeyboardButton(text="🗑 Удалить", callback_data=f"autopilot:del:{item_id}")],
        ]
    )


def autopilot_queue_kb(items: list, channel_id: int) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    for item in items[:12]:
        from app.scheduler.timing import format_time_msk

        label = format_time_msk(item.scheduled_at)
        status = {"ready": "✅", "generating": "⏳", "pending": "⏳", "failed": "❌"}.get(
            item.status, "·"
        )
        rows.append(
            [
                InlineKeyboardButton(
                    text=f"{status} {label}",
                    callback_data=f"autopilot:item:{item.id}",
                )
            ]
        )
    rows.append([InlineKeyboardButton(text="🚀 /next", callback_data="autopilot:next")])
    rows.append([InlineKeyboardButton(text="« Назад", callback_data="autopilot:menu")])
    return InlineKeyboardMarkup(inline_keyboard=rows)
