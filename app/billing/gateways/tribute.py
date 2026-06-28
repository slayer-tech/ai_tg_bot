"""Payment gateway stubs — disabled in MVP."""

import logging

logger = logging.getLogger(__name__)


class TributeGateway:
    ENABLED = False

    def __init__(self, api_key: str | None):
        self.api_key = api_key

    async def create_payment(self, user_id: int, amount: float, description: str) -> dict:
        if not self.ENABLED:
            raise RuntimeError("Tribute payments are disabled in MVP")
        # Future: POST to Tribute API
        return {"payment_url": "https://tribute.example/pay"}


class CryptoBotGateway:
    ENABLED = False

    def __init__(self, api_token: str | None):
        self.api_token = api_token

    async def create_invoice(self, user_id: int, amount: float, asset: str = "USDT") -> dict:
        if not self.ENABLED:
            raise RuntimeError("CryptoBot payments are disabled in MVP")
        return {"invoice_url": "https://pay.crypt.bot/example"}
