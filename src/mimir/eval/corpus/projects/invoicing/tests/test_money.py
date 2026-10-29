from invoicing.money import format_minor, to_minor


def test_to_minor_parses_cents():
    assert to_minor("12.34") == 1234


def test_to_minor_whole():
    assert to_minor("7") == 700


def test_format_minor_pads_cents():
    assert format_minor(1205) == "€12.05"


def test_format_minor_negative():
    assert format_minor(-50) == "-€0.50"
