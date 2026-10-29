import math

from booking.config import PEAK_END, PEAK_START
from booking.times import overlaps, parse_time


def billable_minutes(minutes: int) -> int:
    """Minutes rounded up to the next quarter hour."""
    return math.ceil(minutes / 15) * 15


def price(start: int, end: int, rate_per_hour_minor: int) -> int:
    base = billable_minutes(end - start) * rate_per_hour_minor // 60
    if overlaps(start, end, parse_time(PEAK_START), parse_time(PEAK_END)):
        base = base * 120 // 100
    return base
