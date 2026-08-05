"""FastAPI app: scheduler + Telegram webhook + approval handling.

Endpoints
  GET  /                    health + status
  GET  /status             recent events (audit trail)
  POST /telegram/webhook   Telegram callback_query handler (Approve/Skip)
  GET  /approve/{token}    secure approve-link fallback
  POST /run-once           trigger one check cycle now (manual/testing)
  POST /simulate           send a fake alert so you can test the flow
  POST /admin/set-webhook  register the Telegram webhook with this service
"""
from __future__ import annotations

import logging

import httpx
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse

from .config import get_settings
from .executor import Executor
from .hko import HKOClient
from .pipeline import run_check_cycle
from .polymarket import PolymarketClient
from .store import Store
from .telegram import TelegramClient

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
log = logging.getLogger("bot.main")

settings = get_settings()
store = Store()
app = FastAPI(title="HK Low-Temp Polymarket Bot", version="1.0.0")

_http: httpx.AsyncClient | None = None
_scheduler: AsyncIOScheduler | None = None


def _clients():
    hko = HKOClient(_http)
    poly = PolymarketClient(_http)
    telegram = TelegramClient(settings, _http)
    executor = Executor(settings, store)
    return hko, poly, telegram, executor


def _approve_link(token: str) -> str | None:
    if not settings.public_base_url:
        return None
    base = settings.public_base_url.rstrip("/")
    return f"{base}/approve/{token}?secret={settings.webhook_secret}"


async def _cycle() -> dict:
    hko, poly, telegram, _ = _clients()
    return await run_check_cycle(
        settings=settings,
        store=store,
        hko=hko,
        poly=poly,
        telegram=telegram,
        approve_link_builder=_approve_link,
    )


@app.on_event("startup")
async def _startup() -> None:
    global _http, _scheduler
    _http = httpx.AsyncClient()
    _scheduler = AsyncIOScheduler()
    _scheduler.add_job(
        _cycle,
        "interval",
        seconds=settings.check_interval_sec,
        id="check_cycle",
        max_instances=1,
        coalesce=True,
    )
    _scheduler.start()
    store.log("startup", {"trade_mode": settings.trade_mode})
    log.info(
        "Started. mode=%s interval=%ss telegram=%s",
        settings.trade_mode,
        settings.check_interval_sec,
        settings.telegram_enabled,
    )


@app.on_event("shutdown")
async def _shutdown() -> None:
    if _scheduler:
        _scheduler.shutdown(wait=False)
    if _http:
        await _http.aclose()


@app.get("/")
async def root() -> dict:
    return {
        "service": "hk-lowtemp-polymarket-bot",
        "trade_mode": settings.trade_mode,
        "telegram_enabled": settings.telegram_enabled,
        "check_interval_sec": settings.check_interval_sec,
        "public_base_url": settings.public_base_url or None,
    }


@app.get("/status")
async def status(limit: int = 50) -> dict:
    return {"events": store.recent_events(limit=limit)}


@app.post("/run-once")
async def run_once() -> dict:
    return await _cycle()


async def _finalize_approval(token: str, *, source: str) -> tuple[str, str]:
    """Shared Approve path for both webhook buttons and the approve link.

    Returns (status, human_message).
    """
    pa = store.get_approval(token)
    if pa is None:
        return "not_found", "This approval was not found."
    if pa.status != "pending":
        return pa.status, f"Already {pa.status}."
    if store.is_expired(pa):
        store.set_approval_status(token, "expired")
        store.log("approval", {"token": token, "result": "expired", "source": source})
        return "expired", "⏰ Too late — this approval expired."

    store.set_approval_status(token, "approved")
    store.log("approval", {"token": token, "result": "approved", "source": source})

    _, _, _, executor = _clients()
    result = await executor.execute(pa)
    if result.ok:
        store.set_approval_status(token, "executed")
        return "executed", f"✅ {result.detail}"
    return "failed", f"⚠️ Approved, but execution failed: {result.detail}"


@app.post("/telegram/webhook")
async def telegram_webhook(
    request: Request,
    x_telegram_bot_api_secret_token: str | None = Header(default=None),
) -> JSONResponse:
    if x_telegram_bot_api_secret_token != settings.webhook_secret:
        raise HTTPException(status_code=403, detail="bad secret token")

    update = await request.json()
    _, _, telegram, _ = _clients()

    callback = update.get("callback_query")
    if not callback:
        return JSONResponse({"ok": True})

    data = callback.get("data", "")
    cq_id = callback.get("id")
    message = callback.get("message", {})
    chat_id = message.get("chat", {}).get("id")
    message_id = message.get("message_id")

    action, _, token = data.partition(":")
    if action == "skip":
        pa = store.get_approval(token)
        if pa and pa.status == "pending":
            store.set_approval_status(token, "skipped")
            store.log("approval", {"token": token, "result": "skipped", "source": "button"})
        await telegram.answer_callback(cq_id, "Skipped.")
        if chat_id and message_id:
            await telegram.edit_message_text(chat_id, message_id, "⏭️ Skipped.")
        return JSONResponse({"ok": True})

    if action == "approve":
        _, human = await _finalize_approval(token, source="button")
        await telegram.answer_callback(cq_id, human[:200])
        if chat_id and message_id:
            await telegram.edit_message_text(chat_id, message_id, human)
        return JSONResponse({"ok": True})

    await telegram.answer_callback(cq_id, "Unknown action.")
    return JSONResponse({"ok": True})


@app.get("/approve/{token}", response_class=HTMLResponse)
async def approve_link(token: str, secret: str = "") -> HTMLResponse:
    if secret != settings.webhook_secret:
        raise HTTPException(status_code=403, detail="bad secret")
    _, human = await _finalize_approval(token, source="link")
    return HTMLResponse(
        f"<html><body style='font-family:sans-serif;padding:2rem'>"
        f"<h2>HK Low-Temp Bot</h2><p>{human}</p></body></html>"
    )


@app.post("/simulate")
async def simulate() -> dict:
    """Send a fake alert so you can test the full Approve→fill flow now,
    even when no real HK low-temp market exists on Polymarket."""
    _, _, telegram, _ = _clients()
    pa = store.create_approval(
        market_id="SIMULATED",
        question="[TEST] Lowest temp in Hong Kong today under 25°C?",
        side="YES",
        price=0.54,
        size_usd=settings.effective_size_usd,
        outcome_token_id=None,
        timeout_sec=settings.approval_timeout_sec,
    )
    from .telegram import format_alert

    text = format_alert(
        question="[TEST] Lowest temp in Hong Kong today under 25°C?",
        hq_temp_c=25.6,
        prob_yes=0.72,
        side="YES",
        price=0.54,
        edge_after_buffer=0.11,
        size_usd=settings.effective_size_usd,
        mode="LIVE" if settings.is_live else "paper",
    )
    store.log("alert", {"token": pa.token, "market_id": "SIMULATED", "simulated": True})
    resp = await telegram.send_approval(
        text=text, approve_token=pa.token, approve_link=_approve_link(pa.token)
    )
    return {"sent": resp.get("ok", False), "token": pa.token, "telegram": resp}


@app.post("/admin/set-webhook")
async def set_webhook(secret: str = "") -> dict:
    if secret != settings.webhook_secret:
        raise HTTPException(status_code=403, detail="bad secret")
    if not settings.public_base_url:
        raise HTTPException(status_code=400, detail="PUBLIC_BASE_URL not set")
    _, _, telegram, _ = _clients()
    url = f"{settings.public_base_url.rstrip('/')}/telegram/webhook"
    resp = await telegram.set_webhook(url, settings.webhook_secret)
    return {"webhook_url": url, "telegram": resp}
