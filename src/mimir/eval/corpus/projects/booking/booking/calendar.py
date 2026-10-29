from booking.models import Booking
from booking.times import overlaps


class Calendar:
    def __init__(self) -> None:
        self.bookings: list[Booking] = []

    def add(self, booking: Booking) -> None:
        if booking.end <= booking.start:
            raise ValueError("a booking must end after it starts")
        for other in self.bookings:
            if other.room == booking.room and overlaps(
                other.start, other.end, booking.start, booking.end
            ):
                raise ValueError(f"{booking.room} is taken by {other.name}")
        self.bookings.append(booking)

    def in_room(self, room: str) -> list[Booking]:
        return sorted((b for b in self.bookings if b.room == room), key=lambda b: b.start)

    def free_slots(self, room: str, opening: int, closing: int, length: int) -> list[tuple[int, int]]:
        """Gaps in the room's day that are at least ``length`` minutes long."""
        gaps, cursor = [], opening
        for booking in self.in_room(room):
            if booking.start - cursor >= length:
                gaps.append((cursor, booking.start))
            cursor = max(cursor, booking.end)
        if closing - cursor >= length:
            gaps.append((cursor, closing))
        return gaps
