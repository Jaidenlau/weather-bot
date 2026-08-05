import datetime as dt

from app.config import Settings
from app.edge import evaluate
from app.model import estimate_prob_yes
from app.polymarket import Market, OrderBook, OrderBookSide


def _market():
    return Market(
        id="m1",
        question="Lowest temp in Hong Kong on July 29, 2030 under 25C?",
        yes_token_id="yes",
        no_token_id="no",
        end_date=None,
        threshold_c=25.0,
        target_date=dt.date(2030, 7, 29),
        active=True,
        closed=False,
        raw={},
    )


def _model(prob_forecast_min):
    return estimate_prob_yes(
        threshold_c=25.0,
        target_date=dt.date(2030, 7, 29),
        forecast_min_c=prob_forecast_min,
        observed_min_today_c=None,
        base_sigma_c=1.5,
    )


def _settings(**kw):
    base = dict(
        min_edge=0.08,
        safety_buffer=0.05,
        max_spread=0.06,
        min_liquidity_usd=100.0,
        default_size_usd=50.0,
        max_size_usd=50.0,
    )
    base.update(kw)
    return Settings(**base)


def test_alerts_on_clear_edge():
    m = _model(20.0)  # forecast min 20 << 25 → prob_yes ~ 1.0
    book_yes = OrderBook(
        best_bid=OrderBookSide(0.80, 500),
        best_ask=OrderBookSide(0.82, 500),  # model ~100% vs 82% → big edge
    )
    book_no = OrderBook(best_bid=OrderBookSide(0.16, 10), best_ask=OrderBookSide(0.18, 10))
    d = evaluate(
        market=_market(), model=m, book_yes=book_yes, book_no=book_no,
        settings=_settings(), hko_fresh=True,
    )
    assert d.should_alert
    assert d.side == "YES"
    assert d.size_usd > 0


def test_no_alert_when_stale():
    m = _model(20.0)
    book = OrderBook(best_bid=OrderBookSide(0.80, 500), best_ask=OrderBookSide(0.82, 500))
    d = evaluate(
        market=_market(), model=m, book_yes=book, book_no=book,
        settings=_settings(), hko_fresh=False,
    )
    assert not d.should_alert
    assert any("stale" in r.lower() for r in d.reasons)


def test_no_alert_when_spread_too_wide():
    m = _model(20.0)
    book_yes = OrderBook(
        best_bid=OrderBookSide(0.50, 500),
        best_ask=OrderBookSide(0.82, 500),  # 32% spread
    )
    d = evaluate(
        market=_market(), model=m, book_yes=book_yes, book_no=None,
        settings=_settings(), hko_fresh=True,
    )
    assert not d.should_alert


def test_no_alert_when_liquidity_thin():
    m = _model(20.0)
    book_yes = OrderBook(
        best_bid=OrderBookSide(0.80, 5),
        best_ask=OrderBookSide(0.82, 5),  # 0.82*5 = $4.10 << $100
    )
    d = evaluate(
        market=_market(), model=m, book_yes=book_yes, book_no=None,
        settings=_settings(), hko_fresh=True,
    )
    assert not d.should_alert
    assert any("liquidity" in r.lower() for r in d.reasons)


def test_no_alert_when_no_edge():
    m = _model(25.0)  # forecast min == threshold → prob_yes ~50%
    # Book is priced fairly on both sides, so no exploitable edge.
    book_yes = OrderBook(best_bid=OrderBookSide(0.50, 500), best_ask=OrderBookSide(0.52, 500))
    book_no = OrderBook(best_bid=OrderBookSide(0.50, 500), best_ask=OrderBookSide(0.52, 500))
    d = evaluate(
        market=_market(), model=m, book_yes=book_yes, book_no=book_no,
        settings=_settings(), hko_fresh=True,
    )
    assert not d.should_alert
