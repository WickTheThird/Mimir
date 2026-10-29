from booking.pricing import billable_minutes, price


def test_billable_minutes_round_up():
    assert billable_minutes(50) == 60
    assert billable_minutes(60) == 60


def test_price_off_peak():
    assert price(540, 600, 1200) == 1200


def test_price_peak_surcharge():
    assert price(720, 780, 1200) == 1440
