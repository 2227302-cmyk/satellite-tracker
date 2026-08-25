"""Time helpers shared across services. All times in this project are UTC."""

from datetime import datetime, timedelta, timezone


def utc_now() -> datetime:
    """Current time as a timezone-aware UTC datetime."""
    return datetime.now(timezone.utc)


def tle_epoch_to_datetime(tle_line1: str) -> datetime:
    """Parse the epoch field out of TLE line 1 into a UTC datetime.

    Columns 19-32 (0-indexed 18:32) of a TLE's first line encode the epoch
    as ``YYDDD.DDDDDDDD`` — a two-digit year and a fractional day-of-year.
    Per the standard TLE convention, two-digit years 57-99 mean 1957-1999
    and 00-56 mean 2000-2056 (the cutoff follows Sputnik-era numbering and
    is what CelesTrak and every SGP4 reference implementation assume).
    """
    epoch_field = tle_line1[18:32]
    two_digit_year = int(epoch_field[0:2])
    day_of_year_fraction = float(epoch_field[2:])
    year = 2000 + two_digit_year if two_digit_year < 57 else 1900 + two_digit_year
    # Day-of-year is 1-indexed (day 1.0 == Jan 1st, 00:00 UTC).
    return datetime(year, 1, 1, tzinfo=timezone.utc) + timedelta(days=day_of_year_fraction - 1)


def days_since(dt: datetime) -> float:
    """Number of days between a UTC datetime and now (positive if `dt` is in the past)."""
    return (utc_now() - dt).total_seconds() / 86400.0
