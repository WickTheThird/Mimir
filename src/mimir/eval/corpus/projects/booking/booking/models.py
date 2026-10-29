from dataclasses import dataclass


@dataclass(frozen=True)
class Booking:
    name: str
    room: str
    start: int
    end: int

    @property
    def minutes(self) -> int:
        return self.end - self.start
