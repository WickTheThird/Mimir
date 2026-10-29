import re

_NUMBER = re.compile(r"^(?P<prefix>[A-Z]+)-(?P<year>\d{4})-(?P<seq>\d{3,})$")


def parse_number(number: str) -> tuple[str, int, int]:
    match = _NUMBER.match(number)
    if not match:
        raise ValueError(f"not an invoice number: {number!r}")
    return match["prefix"], int(match["year"]), int(match["seq"])


def next_number(prefix: str, year: int, existing: list[str]) -> str:
    """The next number in the year's sequence, starting at 001."""
    highest = 0
    for number in existing:
        p, y, seq = parse_number(number)
        if p == prefix and y == year:
            highest = max(highest, seq)
    return f"{prefix}-{year}-{highest + 1:03d}"
