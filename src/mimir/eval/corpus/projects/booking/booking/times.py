def parse_time(text: str) -> int:
    """Minutes since midnight for a time written as HH:MM."""
    hours, _, minutes = text.strip().partition(":")
    return int(hours) * 60 + int(minutes)


def format_time(minutes: int) -> str:
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def overlaps(a_start: int, a_end: int, b_start: int, b_end: int) -> bool:
    """Whether two half-open intervals [start, end) share any minute."""
    return a_start < b_end and b_start < a_end
