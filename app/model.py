"""Simple, transparent probability model for HK lowest-temperature markets.

The market resolves YES when the daily MINIMUM temperature on the target
date is below the threshold. We model the eventual daily minimum as a
normal distribution:

    min_temp ~ Normal(mu, sigma)

    mu    = HKO forecast minimum for the target date. If the target date
            is today and we've already observed a lower temperature, we
            use that (the daily min can only go down from what we've seen).
    sigma = configurable forecast uncertainty (°C), shrunk as the day
            progresses on the target date (less time left = less variance).

    P(Yes) = P(min_temp < threshold) = Phi((threshold - mu) / sigma)

This is intentionally conservative and easy to reason about. It is NOT a
calibrated meteorological model — treat its probabilities as a starting
point and tighten MIN_EDGE / SAFETY_BUFFER until you trust the alerts.
"""
from __future__ import annotations

import datetime as dt
import math
from dataclasses import dataclass


def _normal_cdf(x: float, mu: float, sigma: float) -> float:
    if sigma <= 0:
        return 1.0 if x >= mu else 0.0
    return 0.5 * (1.0 + math.erf((x - mu) / (sigma * math.sqrt(2.0))))


@dataclass
class ModelResult:
    prob_yes: float
    mu: float
    sigma: float
    threshold_c: float
    target_date: dt.date
    observed_min_used: bool
    notes: str


def estimate_prob_yes(
    *,
    threshold_c: float,
    target_date: dt.date,
    forecast_min_c: float,
    observed_min_today_c: float | None,
    base_sigma_c: float,
    now: dt.datetime | None = None,
) -> ModelResult:
    """Estimate P(daily minimum < threshold) for the target date."""
    now = now or dt.datetime.now(dt.timezone.utc)
    today = now.date()

    mu = forecast_min_c
    observed_used = False
    sigma = base_sigma_c
    notes = "forecast min"

    if target_date < today:
        # Date already passed; we can't price it meaningfully here.
        sigma = base_sigma_c
        notes = "target date already passed"
    elif target_date == today:
        # HK's daily minimum typically occurs in the early morning, so as
        # the day advances the eventual minimum is increasingly locked in.
        hk_now = now.astimezone(dt.timezone(dt.timedelta(hours=8)))
        hour = hk_now.hour + hk_now.minute / 60.0
        # Shrink uncertainty from full sigma at midnight to ~0.25x by 18:00.
        shrink = max(0.25, 1.0 - (hour / 18.0) * 0.75)
        sigma = base_sigma_c * shrink
        if observed_min_today_c is not None and observed_min_today_c < mu:
            mu = observed_min_today_c
            observed_used = True
            notes = f"observed min so far ({observed_min_today_c:.1f}C), sigma shrunk"
        else:
            notes = "forecast min, sigma shrunk for time-of-day"
    else:
        # Future date: forecast only, full uncertainty (grows slightly with
        # lead time so far-out dates aren't overconfident).
        lead_days = (target_date - today).days
        sigma = base_sigma_c * (1.0 + 0.1 * min(lead_days, 8))
        notes = f"forecast min, {lead_days}d lead"

    prob = _normal_cdf(threshold_c, mu, sigma)
    return ModelResult(
        prob_yes=prob,
        mu=mu,
        sigma=sigma,
        threshold_c=threshold_c,
        target_date=target_date,
        observed_min_used=observed_used,
        notes=notes,
    )
