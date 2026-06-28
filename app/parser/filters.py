import re

AD_KEYWORDS = (
    "реклама",
    "промокод",
    "скидка",
    "партнёр",
    "партнер",
    "заказать",
    "купить",
    "подписывайся",
    "подпишись",
    "erid",
    "инн",
    "рекламодатель",
)


def is_ad_post(text: str | None) -> bool:
    """Грубый pre-filter: только явные рекламные маркеры. Ссылки/@ — не признак рекламы."""
    if not text:
        return False
    lower = text.lower()
    return any(kw in lower for kw in AD_KEYWORDS)


def is_supported_media(media_type: str | None) -> bool:
    if not media_type:
        return False
    return media_type in {"photo", "video", "album", "text"}
