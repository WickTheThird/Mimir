import re

_SKU = re.compile(r"^[A-Z]{3}-\d{4}$")


def normalize_sku(text: str) -> str:
    sku = text.strip().upper()
    if not _SKU.match(sku):
        raise ValueError(f"not a SKU: {text!r}")
    return sku
