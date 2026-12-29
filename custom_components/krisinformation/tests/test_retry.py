"""Retry-After syntax and fallback policy."""

from datetime import UTC, datetime, timedelta

import pytest

from custom_components.krisinformation.retry import RetryPolicy, retry_seconds


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("0", 0),
        ("-1", None),
        ("1", 1),
        ("60", 60),
        ("900", 900),
        ("1800", 1800),
        (" 1800 ", 1800),
        ("1.5", None),
        ("+1", None),
        ("9" * 5000, None),
        ("Tue, 01 Dec 2026 10:30:00 GMT", 1800),
        ("Tue, 01 Dec 2026 09:59:59 GMT", 0),
        ("Tue, 01 Dec 2026 25:00:00 GMT", None),
        ("nonsense", None),
        ("", None),
        (None, None),
    ],
)
def test_retry_seconds(value, expected) -> None:
    now = datetime(2026, 12, 1, 10, tzinfo=UTC)
    assert retry_seconds(value, now) == expected


def test_only_fallback_is_capped(freezer) -> None:
    policy = RetryPolicy(60)
    for expected in [120, 240, 480, 900, 900]:
        assert policy.defer(429, None).retry_after == expected
        freezer.tick(timedelta(seconds=expected))
    assert policy.defer(429, "2700").retry_after == 2700
    freezer.tick(timedelta(seconds=2700))
    policy.success()
    assert policy.defer(503, "-1").retry_after == 120
