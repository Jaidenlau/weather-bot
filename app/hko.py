"""Hong Kong Observatory (HKO) official open-data client.

Docs: https://www.hko.gov.hk/en/abouthko/opendata_intro.htm
No API key is required. We use two datasets:

  * rhrread — current weather report: per-station temperatures + update time.
  * fnd     — 9-day forecast: daily min/max temperature per date.

For "lowest temperature in Hong Kong" markets, HKO's headquarters
station reading is the canonical reference, so we surface that station
specifically while also tracking the coldest station as a sanity check.
"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field

import httpx

BASE = "https://data.weather.gov.hk/weatherAPI/opendata/weather.php"
# The HKO headquarters station is generally the reference for HK temp markets.
HKO_HQ_STATION = "Hong Kong Observatory"


@dataclass
class CurrentWeather:
    update_time: dt.datetime
    hq_temp_c: float | None            # reading at HKO headquarters
    min_station_temp_c: float | None   # coldest station right now
    stations: dict[str, float] = field(default_factory=dict)

    @property
    def age_seconds(self) -> float:
        now = dt.datetime.now(dt.timezone.utc)
        return (now - self.update_time).total_seconds()

    def is_fresh(self, max_staleness_sec: int) -> bool:
        return self.age_seconds <= max_staleness_sec


@dataclass
class ForecastDay:
    date: dt.date
    min_temp_c: float
    max_temp_c: float


def _parse_hko_time(raw: str) -> dt.datetime:
    """HKO timestamps look like '2024-07-29T14:30:00+08:00'."""
    d = dt.datetime.fromisoformat(raw)
    if d.tzinfo is None:
        # HKO local time is UTC+8.
        d = d.replace(tzinfo=dt.timezone(dt.timedelta(hours=8)))
    return d.astimezone(dt.timezone.utc)


class HKOClient:
    def __init__(self, client: httpx.AsyncClient | None = None):
        self._client = client

    async def _get(self, params: dict) -> dict:
        if self._client is not None:
            r = await self._client.get(BASE, params=params, timeout=15)
            r.raise_for_status()
            return r.json()
        async with httpx.AsyncClient(timeout=15) as client:
            r = await client.get(BASE, params=params)
            r.raise_for_status()
            return r.json()

    async def current_weather(self, lang: str = "en") -> CurrentWeather:
        data = await self._get({"dataType": "rhrread", "lang": lang})
        stations: dict[str, float] = {}
        for entry in data.get("temperature", {}).get("data", []):
            place = entry.get("place")
            value = entry.get("value")
            if place is not None and value is not None:
                stations[place] = float(value)

        update_raw = (
            data.get("temperature", {}).get("recordTime")
            or data.get("updateTime")
        )
        update_time = (
            _parse_hko_time(update_raw)
            if update_raw
            else dt.datetime.now(dt.timezone.utc)
        )

        hq_temp = stations.get(HKO_HQ_STATION)
        min_station = min(stations.values()) if stations else None
        return CurrentWeather(
            update_time=update_time,
            hq_temp_c=hq_temp,
            min_station_temp_c=min_station,
            stations=stations,
        )

    async def forecast(self, lang: str = "en") -> list[ForecastDay]:
        data = await self._get({"dataType": "fnd", "lang": lang})
        out: list[ForecastDay] = []
        for entry in data.get("weatherForecast", []):
            raw_date = str(entry.get("forecastDate", ""))  # e.g. "20240729"
            try:
                date = dt.datetime.strptime(raw_date, "%Y%m%d").date()
            except ValueError:
                continue
            mn = entry.get("forecastMintemp", {}).get("value")
            mx = entry.get("forecastMaxtemp", {}).get("value")
            if mn is None or mx is None:
                continue
            out.append(
                ForecastDay(date=date, min_temp_c=float(mn), max_temp_c=float(mx))
            )
        return out

    async def forecast_for(self, date: dt.date, lang: str = "en") -> ForecastDay | None:
        for day in await self.forecast(lang=lang):
            if day.date == date:
                return day
        return None
