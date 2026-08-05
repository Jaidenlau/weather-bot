"""Polymarket read-only client: market discovery + order-book reading.

Reading markets and order books needs NO authentication.

  * Gamma API  (https://gamma-api.polymarket.com) — market metadata,
    used to find active Hong Kong lowest-temperature markets.
  * CLOB API   (https://clob.polymarket.com) — live order book, used to
    read the *real* best ask/bid and resting liquidity. Execution depends
    on the book, not the displayed price.

Placing orders (live mode) is handled separately in executor.py.
"""
from __future__ import annotations

import datetime as dt
import json
import re
from dataclasses import dataclass

import httpx

GAMMA_BASE = "https://gamma-api.polymarket.com"
CLOB_BASE = "https://clob.polymarket.com"

# Match "Hong Kong" low-temperature markets. Kept deliberately narrow for v1.
_HK_RE = re.compile(r"hong\s*kong", re.IGNORECASE)
_LOWTEMP_RE = re.compile(r"low(est)?\s*temp|minimum\s*temp|coldest", re.IGNORECASE)
# "under 25", "below 25.5", "less than 25 °C"
_THRESHOLD_RE = re.compile(
    r"(?:under|below|less than|<)\s*([0-9]+(?:\.[0-9]+)?)\s*°?\s*c", re.IGNORECASE
)
# Dates like "July 29", "Jul 29, 2024", "29 July"
_MONTHS = (
    "january february march april may june july august september "
    "october november december"
).split()


@dataclass
class Market:
    id: str
    question: str
    yes_token_id: str | None
    no_token_id: str | None
    end_date: dt.datetime | None
    threshold_c: float | None
    target_date: dt.date | None
    active: bool
    closed: bool
    raw: dict


@dataclass
class OrderBookSide:
    price: float  # probability 0-1
    size: float   # shares resting at this price


@dataclass
class OrderBook:
    best_bid: OrderBookSide | None
    best_ask: OrderBookSide | None

    @property
    def spread(self) -> float | None:
        if self.best_bid and self.best_ask:
            return self.best_ask.price - self.best_bid.price
        return None


def _parse_threshold(question: str) -> float | None:
    m = _THRESHOLD_RE.search(question)
    return float(m.group(1)) if m else None


def _parse_target_date(question: str, fallback_year: int | None = None) -> dt.date | None:
    q = question.lower()
    for i, mon in enumerate(_MONTHS, start=1):
        idx = q.find(mon)
        if idx == -1:
            continue
        year_m = re.search(r"(20[0-9]{2})", q)
        year = int(year_m.group(1)) if year_m else (fallback_year or dt.date.today().year)

        # "Month DD" (e.g. "July 29") — day right after the month name.
        after = q[idx + len(mon) : idx + len(mon) + 6]
        after_m = re.search(r"\b([0-9]{1,2})\b", after)
        # "DD Month" (e.g. "3 January") — day just before the month name.
        before = q[max(0, idx - 5) : idx]
        before_m = re.search(r"\b([0-9]{1,2})\b", before)

        day_m = after_m or before_m
        if not day_m:
            continue
        day = int(day_m.group(1))
        try:
            return dt.date(year, i, day)
        except ValueError:
            return None
    return None


def _extract_token_ids(raw: dict) -> tuple[str | None, str | None]:
    """Gamma markets carry `clobTokenIds` (JSON string) + `outcomes`.

    Convention: outcomes are typically ["Yes", "No"] with token ids in the
    same order. We map defensively.
    """
    token_ids = raw.get("clobTokenIds")
    outcomes = raw.get("outcomes")
    if isinstance(token_ids, str):
        try:
            token_ids = json.loads(token_ids)
        except json.JSONDecodeError:
            token_ids = None
    if isinstance(outcomes, str):
        try:
            outcomes = json.loads(outcomes)
        except json.JSONDecodeError:
            outcomes = None

    if not token_ids:
        return None, None
    yes_id = no_id = None
    if outcomes and len(outcomes) == len(token_ids):
        for name, tid in zip(outcomes, token_ids):
            if str(name).strip().lower() == "yes":
                yes_id = tid
            elif str(name).strip().lower() == "no":
                no_id = tid
    if yes_id is None and no_id is None and len(token_ids) >= 2:
        yes_id, no_id = token_ids[0], token_ids[1]
    return yes_id, no_id


class PolymarketClient:
    def __init__(self, client: httpx.AsyncClient | None = None):
        self._client = client

    async def _get(self, base: str, path: str, params: dict | None = None) -> dict | list:
        url = f"{base}{path}"
        if self._client is not None:
            r = await self._client.get(url, params=params, timeout=20)
            r.raise_for_status()
            return r.json()
        async with httpx.AsyncClient(timeout=20) as client:
            r = await client.get(url, params=params)
            r.raise_for_status()
            return r.json()

    async def find_hk_lowtemp_markets(self, limit: int = 200) -> list[Market]:
        """Return active HK lowest-temperature markets we can price."""
        data = await self._get(
            GAMMA_BASE,
            "/markets",
            params={"active": "true", "closed": "false", "limit": limit},
        )
        markets = data if isinstance(data, list) else data.get("data", [])
        out: list[Market] = []
        for raw in markets:
            question = raw.get("question") or raw.get("title") or ""
            if not (_HK_RE.search(question) and _LOWTEMP_RE.search(question)):
                continue
            yes_id, no_id = _extract_token_ids(raw)
            end_raw = raw.get("endDate") or raw.get("end_date_iso")
            end_date = None
            if end_raw:
                try:
                    end_date = dt.datetime.fromisoformat(
                        str(end_raw).replace("Z", "+00:00")
                    )
                except ValueError:
                    end_date = None
            out.append(
                Market(
                    id=str(raw.get("id") or raw.get("conditionId") or ""),
                    question=question,
                    yes_token_id=yes_id,
                    no_token_id=no_id,
                    end_date=end_date,
                    threshold_c=_parse_threshold(question),
                    target_date=_parse_target_date(question),
                    active=bool(raw.get("active", True)),
                    closed=bool(raw.get("closed", False)),
                    raw=raw,
                )
            )
        return out

    async def order_book(self, token_id: str) -> OrderBook:
        data = await self._get(CLOB_BASE, "/book", params={"token_id": token_id})
        bids = data.get("bids", []) if isinstance(data, dict) else []
        asks = data.get("asks", []) if isinstance(data, dict) else []

        def _best(levels: list, side: str) -> OrderBookSide | None:
            parsed = [
                OrderBookSide(price=float(x["price"]), size=float(x["size"]))
                for x in levels
                if x.get("price") is not None and x.get("size") is not None
            ]
            if not parsed:
                return None
            # CLOB returns bids high→low relevance and asks low→high; be safe
            # and pick by price so ordering assumptions can't bite us.
            if side == "bid":
                return max(parsed, key=lambda s: s.price)
            return min(parsed, key=lambda s: s.price)

        return OrderBook(best_bid=_best(bids, "bid"), best_ask=_best(asks, "ask"))
