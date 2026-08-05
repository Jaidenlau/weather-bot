"""Trade executor.

Paper mode  : logs a simulated fill at the approved price. No money moves.
Live mode   : places a real Polymarket CLOB order. Intentionally left as a
              guarded stub — it refuses to run without credentials and
              requires the `py-clob-client` dependency, so real trading is
              an explicit, deliberate opt-in you wire up when ready.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass

from .config import Settings
from .store import PendingApproval, Store

log = logging.getLogger("bot.executor")


@dataclass
class ExecutionResult:
    ok: bool
    mode: str
    detail: str
    fill_price: float | None = None
    size_usd: float | None = None


class Executor:
    def __init__(self, settings: Settings, store: Store):
        self.settings = settings
        self.store = store

    async def execute(self, pa: PendingApproval) -> ExecutionResult:
        if self.settings.is_live:
            return await self._execute_live(pa)
        return self._execute_paper(pa)

    def _execute_paper(self, pa: PendingApproval) -> ExecutionResult:
        shares = pa.size_usd / pa.price if pa.price else 0.0
        result = ExecutionResult(
            ok=True,
            mode="paper",
            detail=(
                f"PAPER fill: buy {pa.side} {shares:.1f} shares @ "
                f"{pa.price:.0%} for ${pa.size_usd:.2f}"
            ),
            fill_price=pa.price,
            size_usd=pa.size_usd,
        )
        self.store.log(
            "trade",
            {
                "mode": "paper",
                "market_id": pa.market_id,
                "question": pa.question,
                "side": pa.side,
                "price": pa.price,
                "size_usd": pa.size_usd,
                "shares": shares,
            },
        )
        log.info(result.detail)
        return result

    async def _execute_live(self, pa: PendingApproval) -> ExecutionResult:
        s = self.settings
        missing = [
            name
            for name, val in (
                ("POLYMARKET_PRIVATE_KEY", s.polymarket_private_key),
                ("POLYMARKET_API_KEY", s.polymarket_api_key),
                ("POLYMARKET_API_SECRET", s.polymarket_api_secret),
                ("POLYMARKET_API_PASSPHRASE", s.polymarket_api_passphrase),
            )
            if not val
        ]
        if missing:
            detail = f"LIVE refused: missing credentials {missing}"
            log.error(detail)
            self.store.log("trade_error", {"reason": detail, "market_id": pa.market_id})
            return ExecutionResult(ok=False, mode="live", detail=detail)

        # ── Real order placement ─────────────────────────────
        # Wiring this up requires the official client:
        #     pip install py-clob-client
        # and building a signed order for `pa.outcome_token_id` at `pa.price`
        # for `pa.size_usd`. Left deliberately unimplemented so live trading
        # is a conscious step you enable and test with tiny sizes first.
        detail = (
            "LIVE not implemented in v1. Credentials present but order "
            "placement is a deliberate stub — see executor._execute_live()."
        )
        log.warning(detail)
        self.store.log("trade_error", {"reason": detail, "market_id": pa.market_id})
        return ExecutionResult(ok=False, mode="live", detail=detail)
