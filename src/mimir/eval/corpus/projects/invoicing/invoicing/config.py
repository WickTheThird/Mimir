DEFAULT_CURRENCY = "EUR"
PAYMENT_TERMS_DAYS = 30
VAT_RATE_PERCENT = 23.0

KNOWN_KEYS = ("currency", "payment_terms_days", "vat_rate_percent")


def load_settings(raw: dict) -> dict:
    settings = {
        "currency": DEFAULT_CURRENCY,
        "payment_terms_days": PAYMENT_TERMS_DAYS,
        "vat_rate_percent": VAT_RATE_PERCENT,
    }
    for key, value in raw.items():
        if key in KNOWN_KEYS:
            settings[key] = value
    return settings
