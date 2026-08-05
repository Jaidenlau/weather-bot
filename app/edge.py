"""Edge calculation and the go/no-go decision.

Given a model probability and the real order book, decide whether there's
a tradeable edge on either side (buy YES or buy NO) and whether all safety
gates pass. Start conservative: missing trades is better than bad ones.
"""
from __future__ import annotations

from dataclasses import dataclass

from .config import Settings
from .model import ModelResult
from .polymarket import Market, OrderBook


@dataclass
class Decision:
    should_alert: bool
    side: str | None            # "YES" | "NO" | None
    token_id: str | None
    price: float | None         # best ask we'd pay (probability 0-1)
    raw_edge: float | None      # model_prob - price
    edge_after_buffer: float | None
    size_usd: float
    reasons: list[str]          # human-readable gate results (why / why not)


def _liquidity_usd(price: float, size_shares: float) -> float:
    # On Polymarket, 1 YES share pays $1 if it resolves true, so notional
    # cost to take `size_shares` at `price` is price * size.
    return price * size_shares


def evaluate(
    *,
    market: Market,
    model: ModelResult,
    book_yes: OrderBook | None,
    book_no: OrderBook | None,
    settings: Settings,
    hko_fresh: bool,
) -> Decision:
    reasons: list[str] = []

    # ── Hard gate: data freshness ────────────────────────────
    if not hko_fresh:
        reasons.append("HKO data stale → skip")
        return Decision(False, None, None, None, None, None, 0.0, reasons)

    # ── Consider both sides, pick the best positive edge ─────
    candidates = []
    for side, prob, book, token_id in (
        ("YES", model.prob_yes, book_yes, market.yes_token_id),
        ("NO", 1.0 - model.prob_yes, book_no, market.no_token_id),
    ):
        if book is None or book.best_ask is None:
            reasons.append(f"{side}: no ask in book")
            continue
        price = book.best_ask.price
        raw_edge = prob - price
        edge_after = raw_edge - settings.safety_buffer
        spread = book.spread
        liq = _liquidity_usd(price, book.best_ask.size)

        detail = (
            f"{side}: model {prob:.0%} vs ask {price:.0%} → edge {raw_edge:+.0%}, "
            f"after buffer {edge_after:+.0%}, spread "
            f"{spread:.0%} " if spread is not None else f"{side}: "
        )
        candidates.append(
            {
                "side": side,
                "token_id": token_id,
                "price": price,
                "raw_edge": raw_edge,
                "edge_after": edge_after,
                "spread": spread,
                "liq": liq,
                "detail": detail,
            }
        )

    if not candidates:
        return Decision(False, None, None, None, None, None, 0.0, reasons)

    best = max(candidates, key=lambda c: c["edge_after"])
    reasons.append(best["detail"].strip())

    # ── Gates on the chosen side ─────────────────────────────
    ok = True
    if best["edge_after"] < settings.min_edge:
        reasons.append(
            f"edge after buffer {best['edge_after']:+.0%} < MIN_EDGE "
            f"{settings.min_edge:.0%} → skip"
        )
        ok = False
    if best["spread"] is None or best["spread"] > settings.max_spread:
        reasons.append(
            f"spread {best['spread'] if best['spread'] is not None else 'n/a'} "
            f"> MAX_SPREAD {settings.max_spread:.0%} → skip"
        )
        ok = False
    if best["liq"] < settings.min_liquidity_usd:
        reasons.append(
            f"top-of-book liquidity ${best['liq']:.0f} < "
            f"${settings.min_liquidity_usd:.0f} → skip"
        )
        ok = False

    size = settings.effective_size_usd
    # Don't try to take more than what's resting at the top level.
    size = min(size, best["liq"]) if best["liq"] > 0 else 0.0

    if ok and size <= 0:
        reasons.append("no size available → skip")
        ok = False

    if ok:
        reasons.append(f"ALL GATES PASSED → alert, suggested ${size:.0f}")

    return Decision(
        should_alert=ok,
        side=best["side"],
        token_id=best["token_id"],
        price=best["price"],
        raw_edge=best["raw_edge"],
        edge_after_buffer=best["edge_after"],
        size_usd=size,
        reasons=reasons,
    )
