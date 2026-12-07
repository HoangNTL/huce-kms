from datetime import UTC, datetime

import pytest

from api.services.crawler.cron import next_cron_run, validate_cron_expression


def test_next_cron_run_uses_utc_and_minutes() -> None:
    after = datetime(2026, 12, 5, 8, 0, 30, tzinfo=UTC)
    assert next_cron_run("*/15 8-9 * * *", after) == datetime(
        2026, 12, 5, 8, 15, tzinfo=UTC
    )


def test_next_cron_run_uses_standard_day_of_month_or_weekday_matching() -> None:
    after = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
    assert next_cron_run("0 0 1 * 1", after) == datetime(
        2026, 12, 7, 0, 0, tzinfo=UTC
    )


def test_weekday_seven_is_sunday_and_naive_datetimes_are_utc() -> None:
    after = datetime(2026, 12, 5, 23, 59)
    assert next_cron_run("0 0 * * 7", after) == datetime(
        2026, 12, 6, 0, 0, tzinfo=UTC
    )


def test_step_with_numeric_base_expands_to_maximum() -> None:
    after = datetime(2026, 12, 5, 8, 5, 0, tzinfo=UTC)
    assert next_cron_run("5/15 * * * *", after) == datetime(
        2026, 12, 5, 8, 20, tzinfo=UTC
    )


def test_step_one_wildcard_matches_only_restricted_calendar_field() -> None:
    # 2026-12-05 is Saturday; 0 0 */1 * 1 should treat */1 as wildcard and match Monday 2026-12-07
    after = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)
    assert next_cron_run("0 0 */1 * 1", after) == datetime(
        2026, 12, 7, 0, 0, tzinfo=UTC
    )


@pytest.mark.parametrize(
    "expression",
    [
        "* * * *",
        "60 * * * *",
        "*/0 * * * *",
        "1-5-8 * * * *",
        "0 0 31 2 *",
    ],
)
def test_invalid_or_impossible_cron_expressions_are_rejected(expression: str) -> None:
    with pytest.raises(ValueError):
        validate_cron_expression(expression)
