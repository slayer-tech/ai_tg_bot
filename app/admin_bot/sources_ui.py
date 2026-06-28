"""Тексты экрана похожих каналов."""

SOURCES_HINT = """✨ <b>Похожие каналы</b>

Каналы в вашей нише — оттуда «Из трендов» берёт идеи для постов.

<b>Как пользоваться:</b>
• ❌ — убрать канал из списка
• ➕ — добавить @username вручную
• 🔎 — подобрать похожие автоматически
• ✅ — сохранить

Лимит: <b>10</b> каналов."""

SOURCES_HINT_EMPTY = """✨ <b>Похожие каналы</b>

Список пока пуст.

Нажмите 🔎 чтобы подобрать автоматически
или ➕ добавьте каналы вручную (до 10)."""

SOURCES_HINT_UPDATED = "✨ <b>Похожие каналы</b> (обновлено)"

SOURCES_DISCOVER_EMPTY = (
    "🔎 <b>Автоподбор</b>\n\n"
    "Не нашёл подходящих каналов.\n"
    "Добавьте вручную через ➕ — укажите @username или ссылку t.me/…"
)

SOURCES_DISCOVERING = "⏳ Ищу похожие каналы в вашей нише…"


def competitors_back_mode(source: str | None) -> str:
    if source == "settings":
        return "settings"
    if source == "autopilot":
        return "autopilot"
    if source == "magic":
        return "magic"
    if source == "onboarding":
        return "onboarding"
    return "comp"
