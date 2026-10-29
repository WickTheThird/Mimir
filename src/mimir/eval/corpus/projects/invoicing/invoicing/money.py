SYMBOLS = {"EUR": "€"}


def to_minor(amount: str) -> int:
    """Parse a decimal amount such as '12.34' into minor units."""
    text = amount.strip()
    negative = text.startswith("-")
    if negative:
        text = text[1:]
    whole, _, fraction = text.partition(".")
    fraction = (fraction + "00")[:2]
    minor = int(whole or "0") * 100 + int(fraction)
    return -minor if negative else minor


def format_minor(minor: int, currency: str = "EUR") -> str:
    symbol = SYMBOLS.get(currency, "€")
    sign = "-" if minor < 0 else ""
    minor = abs(minor)
    return f"{sign}{symbol}{minor // 100}.{minor % 100:02d}"
