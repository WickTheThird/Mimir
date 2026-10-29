from booking.calendar import Calendar


def summary(calendar: Calendar) -> list[str]:
    rooms = sorted({b.room for b in calendar.bookings})
    lines = []
    for room in rooms:
        bookings = calendar.in_room(room)
        total = sum(b.minutes for b in bookings)
        lines.append(f"{room}: {len(bookings)} bookings, {total} min")
    return lines
