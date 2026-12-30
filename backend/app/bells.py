"""Bell times of the school day."""

from datetime import time

# period -> (starts_at, ends_at)
PERIODS: dict[int, tuple[time, time]] = {
    1: (time(8, 40), time(9, 20)),
    2: (time(9, 25), time(10, 5)),
    3: (time(10, 15), time(10, 55)),
    4: (time(11, 0), time(11, 40)),
    5: (time(11, 45), time(12, 25)),
    6: (time(12, 30), time(13, 10)),
    7: (time(13, 15), time(13, 55)),
}
