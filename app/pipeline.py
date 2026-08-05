"""One end-to-end check cycle, wiring every component together.

Called on a schedule by main.py:

  1. Find active HK lowest-temperature markets.
  2. Pull fresh HKO current + forecast data.
  3. For each priceable market: estimate P(Yes), read the real order book,
     compute edge, apply safety gates.
  4. If a market clears every gate (and has no approval already pending),
     create a pending approval and fire a Telegram alert.
"""
from __future__ import annotations

import datetime as dt
import logging

from .config import Settings
from .edge import evaluate
from .hko import HKOClient
from .model import estimate_prob_yes
from .polymarket import Market, PolymarketClient
from .store import Store
from .telegram import TelegramClient, format_alert

log = logging.getLogger("bot.pipeline")


def _observed_min_today(current_stations: dict[str, float], target: dt.date) -> float | None:
    """Best proxy for today's observed minimum: coldest station right now.

    A single snapshot can't know the true daily min; we use the coldest
    current station as a lower-ish anchor. Only meaningful for today.
    """
    if not current_stations:
        return None
    return min(current_stations.values())


async def run_check_cycle(
    *,
    settings: Settings,
    store: Store,
    hko: HKOClient,
    poly: PolymarketClient,
    telegram: TelegramClient,
    approve_link_builder=None,
) -> dict:
    summary = {"markets_seen": 0, "priceable": 0, "alerts": 0, "details": []}

    try:
        markets = await poly.find_hk_lowtemp_markets()
    except Exception as e:  # noqa: BLE001 — external API, keep the loop alive
        log.exception("market discovery failed")
        store.log("error", {"stage": "market_discovery", "error": str(e)})
        return summary

    summary["markets_seen"] = len(markets)
    if not markets:
        log.info("No active HK low-temp markets found this cycle.")
        return summary

    try:
        current = await hko.current_weather()
    except Exception as e:  # noqa: BLE001
        log.exception("HKO current fetch failed")
        store.log("error", {"stage": "hko_current", "error": str(e)})
        return summary

    hko_fresh = current.is_fresh(settings.max_hko_staleness_sec)

    for m in markets:
        if m.threshold_c is None or m.target_date is None:
            summary["details"].append(
                {"market": m.question, "skip": "could not parse threshold/date"}
            )
            continue
        summary["priceable"] += 1

        # Forecast min for the target date.
        try:
            fc = await hko.forecast_for(m.target_date)
        except Exception as e:  # noqa: BLE001
            log.exception("HKO forecast fetch failed")
            store.log("error", {"stage": "hko_forecast", "error": str(e)})
            continue
        if fc is None:
            summary["details"].append(
                {"market": m.question, "skip": "no HKO forecast for target date"}
            )
            continue

        model = estimate_prob_yes(
            threshold_c=m.threshold_c,
            target_date=m.target_date,
            forecast_min_c=fc.min_temp_c,
            observed_min_today_c=_observed_min_today(current.stations, m.target_date),
            base_sigma_c=settings.model_sigma_c,
        )

        book_yes = book_no = None
        try:
            if m.yes_token_id:
                book_yes = await poly.order_book(m.yes_token_id)
            if m.no_token_id:
                book_no = await poly.order_book(m.no_token_id)
        except Exception as e:  # noqa: BLE001
            log.exception("order book fetch failed")
            store.log("error", {"stage": "order_book", "error": str(e)})
            continue

        decision = evaluate(
            market=m,
            model=model,
            book_yes=book_yes,
            book_no=book_no,
            settings=settings,
            hko_fresh=hko_fresh,
        )

        store.log(
            "evaluation",
            {
                "market_id": m.id,
                "question": m.question,
                "prob_yes": round(model.prob_yes, 4),
                "mu": model.mu,
                "sigma": round(model.sigma, 3),
                "model_notes": model.notes,
                "hko_fresh": hko_fresh,
                "decision": decision.side,
                "should_alert": decision.should_alert,
                "reasons": decision.reasons,
            },
        )
        summary["details"].append(
            {
                "market": m.question,
                "prob_yes": round(model.prob_yes, 3),
                "should_alert": decision.should_alert,
                "reasons": decision.reasons,
            }
        )

        if not decision.should_alert:
            continue
        if store.has_open_approval_for_market(m.id):
            log.info("Approval already pending for %s; skipping duplicate.", m.id)
            continue

        await _fire_alert(
            settings=settings,
            store=store,
            telegram=telegram,
            market=m,
            decision=decision,
            model_prob=model.prob_yes,
            hq_temp=current.hq_temp_c,
            approve_link_builder=approve_link_builder,
        )
        summary["alerts"] += 1

    return summary


async def _fire_alert(
    *,
    settings: Settings,
    store: Store,
    telegram: TelegramClient,
    market: Market,
    decision,
    model_prob: float,
    hq_temp: float | None,
    approve_link_builder,
) -> None:
    pa = store.create_approval(
        market_id=market.id,
        question=market.question,
        side=decision.side,
        price=decision.price,
        size_usd=decision.size_usd,
        outcome_token_id=decision.token_id,
        timeout_sec=settings.approval_timeout_sec,
    )
    approve_link = approve_link_builder(pa.token) if approve_link_builder else None
    text = format_alert(
        question=market.question,
        hq_temp_c=hq_temp,
        prob_yes=model_prob,
        side=decision.side,
        price=decision.price,
        edge_after_buffer=decision.edge_after_buffer,
        size_usd=decision.size_usd,
        mode="LIVE" if settings.is_live else "paper",
    )
    store.log(
        "alert",
        {
            "token": pa.token,
            "market_id": market.id,
            "question": market.question,
            "side": decision.side,
            "price": decision.price,
            "size_usd": decision.size_usd,
        },
    )
    await telegram.send_approval(
        text=text, approve_token=pa.token, approve_link=approve_link
    )
    log.info("Alert sent for %s (%s @ %.2f)", market.question, decision.side, decision.price)
