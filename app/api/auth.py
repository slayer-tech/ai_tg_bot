"""Validate Telegram WebApp initData (HMAC-SHA256)."""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from urllib.parse import parse_qsl, unquote


class InitDataError(Exception):
    pass


def validate_init_data(init_data: str, bot_token: str, *, max_age_sec: int = 86400) -> dict:
    if not init_data or not bot_token:
        raise InitDataError("Missing init data or bot token")

    parsed = dict(parse_qsl(init_data, keep_blank_values=True))
    received_hash = parsed.pop("hash", None)
    if not received_hash:
        raise InitDataError("Missing hash")

    data_check_string = "\n".join(f"{k}={v}" for k, v in sorted(parsed.items()))
    secret_key = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
    calculated = hmac.new(secret_key, data_check_string.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(calculated, received_hash):
        raise InitDataError("Invalid hash")

    auth_date = int(parsed.get("auth_date", "0"))
    if auth_date and time.time() - auth_date > max_age_sec:
        raise InitDataError("Init data expired")

    user_raw = parsed.get("user")
    if not user_raw:
        raise InitDataError("Missing user")
    user = json.loads(unquote(user_raw) if user_raw.startswith("%") else user_raw)
    if "id" not in user:
        raise InitDataError("Invalid user payload")
    return user
