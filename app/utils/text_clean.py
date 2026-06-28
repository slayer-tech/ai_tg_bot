import re

URL_RE = re.compile(r"https?://\S+|t\.me/\S+|tg://\S+", re.IGNORECASE)
USERNAME_RE = re.compile(r"@\w{3,}")


def clean_text_for_rewrite(text: str) -> str:
    text = URL_RE.sub("", text)
    text = USERNAME_RE.sub("", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()
