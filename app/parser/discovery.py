import logging
import re

from aiogram import Bot
from aiogram.enums import ChatType

from app.ai.prompts import SIMILAR_CHANNELS_PROMPT
from app.ai.text import TextGenerator

logger = logging.getLogger(__name__)

_USERNAME_RE = re.compile(r"^[a-z][a-z0-9_]{4,31}$")

# Зарезервированные / служебные / типичный мусор от ИИ и fallback
_BLOCKED_USERNAMES = frozenset(
    {
        "username",
        "telegram",
        "channel",
        "channels",
        "admin",
        "bot",
        "support",
        "test",
        "example",
        "yourchannel",
        "your_channel",
        "mychannel",
        "tme",
        "joinchat",
        "addstickers",
        "share",
        "openai",
        "anthropic",
        "openai_api_key",
        "anthropic_api_key",
        "api_key",
        "botfather",
        "durov",
    }
)

_FALLBACK_MARKERS = (
    "без API-ключа",
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
    "Добавьте OPENAI",
    "Черновик (без API",
)


def normalize_channel_username(value: str) -> str | None:
    value = value.strip()
    if value.startswith("https://t.me/"):
        value = value.rsplit("/", 1)[-1]
    value = value.lstrip("@").split("?")[0].split("/")[0]
    if _USERNAME_RE.fullmatch(value.lower()):
        return value.lower()
    return None


def is_plausible_channel_username(username: str) -> bool:
    u = username.lower()
    if u in _BLOCKED_USERNAMES:
        return False
    if "_api" in u or u.endswith("_key") or u.endswith("_token") or u.endswith("_secret"):
        return False
    if u.startswith("api_") or u.startswith("env_") or u.startswith("test_"):
        return False
    if "key" in u and ("openai" in u or "anthropic" in u or "api" in u):
        return False
    return True


def _is_ai_fallback_response(raw: str) -> bool:
    return any(marker in raw for marker in _FALLBACK_MARKERS)


def _parse_usernames_from_ai(raw: str) -> list[str]:
    if _is_ai_fallback_response(raw):
        logger.warning("Channel discovery skipped: AI fallback response detected")
        return []

    candidates: list[str] = []
    for line in raw.splitlines():
        line = line.strip().lstrip("@").strip("•-*0123456789.) ")
        if not line or line.startswith("#"):
            continue
        token = line.split()[0].rstrip(".,;:")
        username = normalize_channel_username(token)
        if username and is_plausible_channel_username(username):
            candidates.append(username)

    seen: set[str] = set()
    result: list[str] = []
    for u in candidates:
        if u not in seen:
            seen.add(u)
            result.append(u)
    return result


async def validate_channel_username(bot: Bot, username: str) -> bool:
    if not is_plausible_channel_username(username):
        return False
    try:
        chat = await bot.get_chat(f"@{username}")
    except Exception:
        return False
    return chat.type == ChatType.CHANNEL


async def discover_similar_channels(
    description: str,
    text_gen: TextGenerator,
    *,
    bot: Bot | None = None,
    limit: int = 5,
) -> list[str]:
    """Подбор похожих каналов через ИИ + проверка, что это реальный публичный канал."""
    if not description.strip():
        return []

    prompt = SIMILAR_CHANNELS_PROMPT.format(description=description)
    raw = await text_gen.generate(
        prompt,
        system=(
            "Ты эксперт по Telegram. Верни только username реальных русскоязычных каналов "
            "в той же нише — по одному на строку, без @ и без пояснений. "
            "Не выдумывай. Не пиши placeholder вроде username или example."
        ),
    )
    candidates = _parse_usernames_from_ai(raw)[: limit * 3]

    if not bot:
        return candidates[:limit]

    verified: list[str] = []
    for username in candidates:
        if await validate_channel_username(bot, username):
            verified.append(username)
        else:
            logger.info("Skipped invalid similar channel candidate: @%s", username)
        if len(verified) >= limit:
            break

    logger.info("Verified %s similar channels for description", len(verified))
    return verified


# Обратная совместимость
discover_competitors = discover_similar_channels
