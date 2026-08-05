"""Small command-line helpers.

Usage:
    python -m app.tools get_chat_id     # find your Telegram chat id
    python -m app.tools check           # run one check cycle and print result
    python -m app.tools send_test       # send a simulated alert to Telegram
"""
from __future__ import annotations

import asyncio
import json
import sys

import httpx

from .config import get_settings


async def get_chat_id() -> None:
    s = get_settings()
    if not s.telegram_bot_token:
        print("Set TELEGRAM_BOT_TOKEN in .env first.")
        return
    url = f"https://api.telegram.org/bot{s.telegram_bot_token}/getUpdates"
    async with httpx.AsyncClient(timeout=15) as c:
        r = await c.get(url)
    data = r.json()
    print("Send your bot a message first, then run this.\n")
    seen = set()
    for upd in data.get("result", []):
        msg = upd.get("message") or upd.get("edited_message") or {}
        chat = msg.get("chat", {})
        if chat.get("id") and chat["id"] not in seen:
            seen.add(chat["id"])
            who = chat.get("username") or chat.get("first_name") or "?"
            print(f"chat_id = {chat['id']}   ({who})")
    if not seen:
        print("No messages found. Message your bot, then re-run.")
        print(json.dumps(data, indent=2))


async def check() -> None:
    from .hko import HKOClient
    from .pipeline import run_check_cycle
    from .polymarket import PolymarketClient
    from .store import Store
    from .telegram import TelegramClient

    s = get_settings()
    store = Store()
    async with httpx.AsyncClient() as http:
        summary = await run_check_cycle(
            settings=s,
            store=store,
            hko=HKOClient(http),
            poly=PolymarketClient(http),
            telegram=TelegramClient(s, http),
            approve_link_builder=None,
        )
    print(json.dumps(summary, indent=2, default=str))


async def send_test() -> None:
    from .store import Store
    from .telegram import TelegramClient, format_alert

    s = get_settings()
    store = Store()
    pa = store.create_approval(
        market_id="SIMULATED",
        question="[TEST] Lowest temp in Hong Kong today under 25C?",
        side="YES",
        price=0.54,
        size_usd=s.effective_size_usd,
        outcome_token_id=None,
        timeout_sec=s.approval_timeout_sec,
    )
    text = format_alert(
        question="[TEST] Lowest temp in Hong Kong today under 25C?",
        hq_temp_c=25.6,
        prob_yes=0.72,
        side="YES",
        price=0.54,
        edge_after_buffer=0.11,
        size_usd=s.effective_size_usd,
        mode="paper",
    )
    async with httpx.AsyncClient() as http:
        tg = TelegramClient(s, http)
        resp = await tg.send_approval(text=text, approve_token=pa.token, approve_link=None)
    print(json.dumps(resp, indent=2))


COMMANDS = {"get_chat_id": get_chat_id, "check": check, "send_test": send_test}


def main() -> None:
    if len(sys.argv) < 2 or sys.argv[1] not in COMMANDS:
        print(__doc__)
        return
    asyncio.run(COMMANDS[sys.argv[1]]())


if __name__ == "__main__":
    main()
