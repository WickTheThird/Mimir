from booking.calendar import Calendar
from booking.models import Booking
from booking.report import summary


def test_summary():
    calendar = Calendar()
    calendar.add(Booking("ann", "A", 540, 600))
    calendar.add(Booking("bob", "A", 600, 810))
    calendar.add(Booking("cy", "B", 540, 570))
    assert summary(calendar) == ["A: 2 bookings, 270 min", "B: 1 bookings, 30 min"]
