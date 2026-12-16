from datetime import UTC, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from hatoq import ValidationError
from hatoq.datetime_utils import (
    as_utc,
    format_time,
    get_zone,
    parse_datetime,
    utc_string,
    validate_send_at,
)

NOW = datetime(2026, 1, 1, 0, 0, 23, tzinfo=UTC)
TOKYO = ZoneInfo("Asia/Tokyo")
NY = ZoneInfo("America/New_York")


@pytest.mark.parametrize(
    "text",
    [
        "2026-12-14 09:00",
        "2026-12-14T09:00",
        "2026-12-14T09:00:00+09:00",
        "2026-12-14T00:00Z",
        "2026-12-13T19:00-05:00",
    ],
)
def test_explicit_instant_displayed_in_requested_zone(text):
    dt = parse_datetime(text, TOKYO, now=NOW)
    assert validate_send_at(dt, now=NOW) == "2026-12-14T09:00+09:00"
    assert utc_string(dt) == "2026-12-14T00:00:00Z"
    assert "2026-12-14 (月) 09:00 +09:00" in format_time(dt, TOKYO, now=NOW)


def test_dst_future_offset_fold_gap_and_elapsed_time(monkeypatch):
    monkeypatch.setenv("TZ", "America/New_York")
    assert get_zone() == NY
    assert parse_datetime("2026-07-10 09:00", NY, now=NOW).utcoffset() == timedelta(hours=-4)
    for text in ("2026-03-08 02:30", "2026-11-01T01:30"):
        with pytest.raises(ValidationError, match="オフセット"):
            parse_datetime(text, NY, now=NOW)
    early = parse_datetime("2026-11-01T01:30-04:00", NY, now=NOW)
    late = parse_datetime("2026-11-01T01:30-05:00", NY, now=NOW)
    assert early.fold == 0 and late.fold == 1
    assert utc_string(parse_datetime("+1h", NY, now=early)) == utc_string(late)
    with pytest.raises(ValidationError):
        validate_send_at(datetime(2026, 3, 8, 2, 30, tzinfo=NY), now=NOW)


@pytest.mark.parametrize(
    "text, expected",
    [
        ("+30m", "2026-01-01T00:31:00Z"),
        ("+2h", "2026-01-01T02:01:00Z"),
        ("+1d", "2026-01-02T00:01:00Z"),
    ],
)
def test_relative(text, expected):
    assert parse_datetime(text, NY, now=NOW) == as_utc(expected)
    exact = parse_datetime(text, NY, now=NOW.replace(second=0))
    assert exact == as_utc(expected) - timedelta(minutes=1)


@pytest.mark.parametrize(
    "text",
    [
        "",
        "tomorrow",
        "+0h",
        "+1y",
        "-1m",
        "+9999999999999999999999h",
        "2026-01-01 00:00",
        "2025-12-31T23:59Z",
        "2026-02-29 00:00",
        "2026-12-14",
        "2026-12-14T00:00:01",
        "2026-12-14T00:00+14:01",
        "2026-12-14T00:00-12:01",
        "2026-12-14T00:00+00:60",
        "2026-12-14T00:00+0900",
        "2026-12-14 09:00:00",
    ],
)
def test_invalid_inputs(text):
    with pytest.raises(ValidationError):
        parse_datetime(text, TOKYO, now=NOW)


def test_api_rejects_fractional_timezone_and_microseconds():
    with pytest.raises(ValidationError):
        validate_send_at(NOW.replace(second=0, tzinfo=timezone(timedelta(seconds=1))), now=NOW)
    with pytest.raises(ValidationError):
        validate_send_at(NOW.replace(day=2, second=0, microsecond=1), now=NOW)
    with pytest.raises(ValidationError):
        get_zone("../etc/passwd")
