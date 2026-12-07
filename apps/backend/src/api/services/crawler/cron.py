from datetime import UTC, datetime, time, timedelta


def _parse_field(
    raw: str,
    minimum: int,
    maximum: int,
    field_name: str,
    *,
    sunday_alias: bool = False,
) -> tuple[set[int], bool]:
    if not raw:
        raise ValueError(f"Cron {field_name} field cannot be empty.")

    values: set[int] = set()
    for part in raw.split(","):
        if not part:
            raise ValueError(f"Cron {field_name} field contains an empty list item.")
        base, separator, step_text = part.partition("/")
        if separator:
            if not step_text.isdigit() or int(step_text) < 1:
                raise ValueError(f"Cron {field_name} step must be a positive integer.")
            step = int(step_text)
        else:
            step = 1

        if base == "*":
            start, end = minimum, maximum
        elif "-" in base:
            start_text, range_separator, end_text = base.partition("-")
            if not range_separator or not start_text.isdigit() or not end_text.isdigit():
                raise ValueError(f"Cron {field_name} range is invalid.")
            start, end = int(start_text), int(end_text)
            if start > end:
                raise ValueError(f"Cron {field_name} range must be ascending.")
        else:
            if not base.isdigit():
                raise ValueError(f"Cron {field_name} value must be numeric.")
            start = int(base)
            end = maximum if separator else start

        if start < minimum or end > maximum:
            raise ValueError(
                f"Cron {field_name} values must be between {minimum} and {maximum}."
            )
        values.update(range(start, end + 1, step))

    wildcard = raw == "*" or (
        raw.startswith("*/") and values == set(range(minimum, maximum + 1))
    )
    if sunday_alias and 7 in values:
        values.remove(7)
        values.add(0)
    return values, wildcard


def parse_cron_expression(
    expression: str,
) -> tuple[set[int], set[int], set[int], set[int], set[int], bool, bool]:
    """Parse a five-field numeric cron expression in UTC."""
    fields = expression.split()
    if len(fields) != 5:
        raise ValueError("Cron expression must contain five fields: minute hour day month weekday.")

    minute, _ = _parse_field(fields[0], 0, 59, "minute")
    hour, _ = _parse_field(fields[1], 0, 23, "hour")
    day, day_wildcard = _parse_field(fields[2], 1, 31, "day-of-month")
    month, _ = _parse_field(fields[3], 1, 12, "month")
    weekday, weekday_wildcard = _parse_field(
        fields[4],
        0,
        7,
        "day-of-week",
        sunday_alias=True,
    )
    return minute, hour, day, month, weekday, day_wildcard, weekday_wildcard


def next_cron_run(expression: str, after: datetime) -> datetime:
    """Return the next matching UTC minute using standard five-field cron matching.

    Weekdays use 0 or 7 for Sunday and 1-6 for Monday-Saturday. When both
    day-of-month and weekday are restricted, either field may match.
    Naive input datetimes are interpreted as UTC.
    """
    minute, hour, days, months, weekdays, day_wildcard, weekday_wildcard = parse_cron_expression(
        expression
    )
    after_utc = after.replace(tzinfo=UTC) if after.tzinfo is None else after.astimezone(UTC)
    first_minute = after_utc.replace(second=0, microsecond=0) + timedelta(minutes=1)
    candidate_day = first_minute.date()

    for day_offset in range(366 * 5):
        current_day = candidate_day + timedelta(days=day_offset)
        if current_day.month not in months:
            continue

        day_matches = current_day.day in days
        weekday_matches = (current_day.weekday() + 1) % 7 in weekdays
        if day_wildcard and weekday_wildcard:
            calendar_matches = True
        elif day_wildcard:
            calendar_matches = weekday_matches
        elif weekday_wildcard:
            calendar_matches = day_matches
        else:
            calendar_matches = day_matches or weekday_matches
        if not calendar_matches:
            continue

        for selected_hour in sorted(hour):
            for selected_minute in sorted(minute):
                candidate = datetime.combine(
                    current_day,
                    time(selected_hour, selected_minute),
                    tzinfo=UTC,
                )
                if candidate >= first_minute:
                    return candidate

    raise ValueError("Cron expression has no scheduled run within the next five years.")


def validate_cron_expression(expression: str) -> str:
    """Validate a five-field cron expression and return its normalized form."""
    normalized = " ".join(expression.split())
    next_cron_run(normalized, datetime(2026, 1, 1, tzinfo=UTC))
    return normalized
