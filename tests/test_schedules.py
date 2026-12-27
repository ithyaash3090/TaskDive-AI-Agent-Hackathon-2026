from datetime import datetime, date

import pytest

from taskdive.schedules import Schedule


@pytest.mark.parametrize(
    "repeat, expected",
    [
        ("hourly", "2024-01-31T10:00"),
        ("daily", "2024-02-01T09:00"),
        ("weekly", "2024-02-07T09:00"),
        ("monthly", "2024-02-29T09:00"),
        ("custom", "2024-02-03T09:00"),
    ],
)
def test_next(repeat, expected):
    spec = Schedule(
        command="Test", start=datetime(2024, 1, 31, 9), repeat=repeat, days=3
    )
    assert spec.next_at(datetime(2024, 1, 31, 9, 1)) == datetime.fromisoformat(expected)
    if repeat == "monthly":
        assert spec.next_at(datetime(2024, 3, 1)) == datetime(2024, 3, 31, 9)


def test_weekend_and_inclusive_end():
    spec = Schedule(
        command="Test",
        start=datetime(2024, 2, 3, 9),
        repeat="weekdays",
        end=date(2024, 2, 5),
    )
    assert spec.next_at(spec.start) == datetime(2024, 2, 5, 9)
    assert spec.next_at(datetime(2024, 2, 5, 10)) is None
