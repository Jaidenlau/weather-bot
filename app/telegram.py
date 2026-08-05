"""Telegram notifier + approval buttons.

We talk to the Telegram Bot HTTP API directly (no heavy SDK) so this
composes cleanly with our FastAPI webhook. Two ways to approve:

  * Inline Approve/Skip buttons (callback_query → /telegram/webhook).
  * A secure approve link (signed token → /approve/{token}) as a fallback
    if buttons are ever awkward, exactly as the build doc suggests.
"""
from __future__ import annotations

import logging

import httpx

from .config import Settings

log = logging.getLogger("bot.telegram")

API = "https://api.telegram.org"


class TelegramClient:
    def __init__(self, settings: Settings, client: httpx.AsyncClient | None = None):
        self.settings = settings
        self._client = client

    @property
    def enabled(self) -> bool:
        return self.settings.telegram_enabled

    def _url(self, method: str) -> str:
        return f"{API}/bot{self.settings.telegram_bot_token}/{method}"

    async def _post(self, method: str, payload: dict) -> dict:
        if not self.settings.telegram_bot_token:
            log.warning("Telegram token missing; would have sent: %s", payload)
            return {"ok": False, "reason": "no token"}
        if self._client is not None:
            r = await self._client.post(self._url(method), json=payload, timeout=15)
        else:
            async with httpx.AsyncClient(timeout=15) as c:
                r = await c.post(self._url(method), json=payload)
        data = r.json()
        if not data.get("ok"):
            log.error("Telegram %s failed: %s", method, data)
        return data

    async def send_approval(
        self,
        *,
        text: str,
        approve_token: str,
        approve_link: str | None,
    ) -> dict:
        keyboard = [
            [
                {"text": "✅ Approve", "callback_data": f"approve:{approve_token}"},
                {"text": "⏭️ Skip", "callback_data": f"skip:{approve_token}"},
            ]
        ]
        if approve_link:
            keyboard.append([{"text": "🔗 Approve link", "url": approve_link}])
        return await self._post(
            "sendMessage",
            {
                "chat_id": self.settings.telegram_chat_id,
                "text": text,
                "parse_mode": "HTML",
                "reply_markup": {"inline_keyboard": keyboard},
            },
        )

    async def send_message(self, text: str) -> dict:
        return await self._post(
            "sendMessage",
            {
                "chat_id": self.settings.telegram_chat_id,
                "text": text,
                "parse_mode": "HTML",
            },
        )

    async def answer_callback(self, callback_query_id: str, text: str) -> dict:
        return await self._post(
            "answerCallbackQuery",
            {"callback_query_id": callback_query_id, "text": text},
        )

    async def edit_message_text(
        self, chat_id: int | str, message_id: int, text: str
    ) -> dict:
        return await self._post(
            "editMessageText",
            {
                "chat_id": chat_id,
                "message_id": message_id,
                "text": text,
                "parse_mode": "HTML",
            },
        )

    async def set_webhook(self, url: str, secret_token: str) -> dict:
        return await self._post(
            "setWebhook",
            {
                "url": url,
                "secret_token": secret_token,
                "allowed_updates": ["callback_query", "message"],
            },
        )

    async def delete_webhook(self) -> dict:
        return await self._post("deleteWebhook", {})


def format_alert(
    *,
    question: str,
    hq_temp_c: float | None,
    prob_yes: float,
    side: str,
    price: float,
    edge_after_buffer: float,
    size_usd: float,
    mode: str,
) -> str:
    temp_line = (
        f"HKO current temp: <b>{hq_temp_c:.1f}°C</b>\n"
        if hq_temp_c is not None
        else "HKO current temp: n/a\n"
    )
    return (
        f"<b>🌡️ HK low-temp edge</b>\n\n"
        f"<b>Market:</b> {question}\n"
        f"{temp_line}"
        f"<b>Model P(Yes):</b> {prob_yes:.0%}\n"
        f"<b>Trade:</b> buy <b>{side}</b> @ {price:.0%}\n"
        f"<b>Edge after buffer:</b> {edge_after_buffer:+.0%}\n"
        f"<b>Suggested size:</b> ${size_usd:.0f}  ({mode} mode)\n\n"
        f"Approve to place, Skip to ignore. Expires soon."
    )
