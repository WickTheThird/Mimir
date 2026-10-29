from decimal import ROUND_HALF_UP, Decimal


def vat_for(net_minor: int, rate_percent: float) -> int:
    """VAT on a net amount, rounded half up to the nearest minor unit."""
    exact = Decimal(net_minor) * Decimal(str(rate_percent)) / Decimal(100)
    return int(exact.quantize(Decimal(1), rounding=ROUND_HALF_UP))
