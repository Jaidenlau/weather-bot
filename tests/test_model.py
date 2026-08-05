import datetime as dt

from app.model import estimate_prob_yes


def test_prob_high_when_forecast_well_below_threshold():
    r = estimate_prob_yes(
        threshold_c=25.0,
        target_date=dt.date(2030, 1, 15),
        forecast_min_c=20.0,
        observed_min_today_c=None,
        base_sigma_c=1.5,
    )
    assert r.prob_yes > 0.95


def test_prob_low_when_forecast_well_above_threshold():
    r = estimate_prob_yes(
        threshold_c=25.0,
        target_date=dt.date(2030, 1, 15),
        forecast_min_c=30.0,
        observed_min_today_c=None,
        base_sigma_c=1.5,
    )
    assert r.prob_yes < 0.05


def test_prob_near_half_at_threshold():
    r = estimate_prob_yes(
        threshold_c=25.0,
        target_date=dt.date(2030, 1, 15),
        forecast_min_c=25.0,
        observed_min_today_c=None,
        base_sigma_c=1.5,
    )
    assert 0.45 < r.prob_yes < 0.55


def test_observed_min_lowers_mu_for_today():
    today = dt.datetime.now(dt.timezone.utc).date()
    r = estimate_prob_yes(
        threshold_c=25.0,
        target_date=today,
        forecast_min_c=26.0,
        observed_min_today_c=24.0,
        base_sigma_c=1.5,
    )
    assert r.observed_min_used
    assert r.mu == 24.0
