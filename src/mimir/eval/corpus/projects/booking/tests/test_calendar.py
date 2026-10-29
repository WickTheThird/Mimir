import pytest

from booking.calendar import Calendar
from booking.models import Booking


def test_overlapping_booking_rejected():
    calendar = Calendar()
    calendar.add(Booking("ann", "A", 540, 600))
    with pytest.raises(ValueError):
        calendar.add(Booking("bob", "A", 570, 630))


def test_other_room_is_independent():
    calendar = Calendar()
    calendar.add(Booking("ann", "A", 540, 600))
    calendar.add(Booking("bob", "B", 540, 600))
    assert len(calendar.bookings) == 2


def test_free_slots():
    calendar = Calendar()
    calendar.add(Booking("ann", "A", 600, 660))
    assert calendar.free_slots("A", 480, 1080, 30) == [(480, 600), (660, 1080)]
