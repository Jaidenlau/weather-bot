import datetime as dt

from app.polymarket import (
    _extract_token_ids,
    _parse_target_date,
    _parse_threshold,
)


def test_parse_threshold_variants():
    assert _parse_threshold("... under 25°C?") == 25.0
    assert _parse_threshold("... below 20.5 C") == 20.5
    assert _parse_threshold("... less than 18 c") == 18.0
    assert _parse_threshold("no threshold here") is None


def test_parse_target_date():
    assert _parse_target_date("Lowest temp in Hong Kong on July 29, 2030?") == dt.date(
        2030, 7, 29
    )
    assert _parse_target_date("Hong Kong coldest on 3 January 2031") == dt.date(
        2031, 1, 3
    )


def test_extract_token_ids_from_outcomes():
    raw = {
        "clobTokenIds": '["111", "222"]',
        "outcomes": '["Yes", "No"]',
    }
    yes, no = _extract_token_ids(raw)
    assert yes == "111"
    assert no == "222"


def test_extract_token_ids_fallback_order():
    raw = {"clobTokenIds": ["aaa", "bbb"]}
    yes, no = _extract_token_ids(raw)
    assert yes == "aaa"
    assert no == "bbb"
