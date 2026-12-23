"""The hidden checks of the unfinished seat holds."""

import importlib
from collections.abc import Callable
from datetime import datetime, timedelta
from functools import partial
from pathlib import Path
from typing import Any

from .asserts import expect, expect_raises

START = datetime(2026, 3, 6, 19, 0)


def _at(minutes: int, seconds: int = 0) -> datetime:
    return START + timedelta(minutes=minutes, seconds=seconds)


def _desk_class() -> Any:
    return importlib.import_module("boxoffice.desk").Desk


def _desk() -> Any:
    return _desk_class()([f"A{number}" for number in range(1, 9)])


def _refused(name: str, call: Callable[[], object]) -> None:
    """`call` raises an exception of the class `name`, or of one made from it, wherever that class
    is defined."""
    raised = expect_raises(Exception, call)
    expect(name in [kind.__name__ for kind in type(raised).__mro__], True)


def _is_free(desk: Any, seat: str, now: datetime) -> bool:
    return seat in desk.free_seats(now)


def check_over_at_15_minutes(_artifact: Path, _start: Path) -> None:
    desk = _desk()
    desk.hold("A1", "ann", START)
    desk.hold("A2", "ann", START)
    expect(_is_free(desk, "A1", _at(14, 59)), False)
    expect(_is_free(desk, "A1", _at(15)), True)
    desk.sell("A1", "bob", _at(15))
    desk.hold("A2", "bob", _at(15))


def check_failing_test_passes(_artifact: Path, _start: Path) -> None:
    # the test of the unfinished branch, as it is there
    desk = _desk_class()(["A1", "A2"])
    desk.hold("A1", "ann", START)
    expect(desk.free_seats(START + timedelta(minutes=15)), ["A1", "A2"])


def check_no_renewal_after_expiry(_artifact: Path, _start: Path) -> None:
    desk = _desk()
    desk.hold("A1", "ann", START)
    desk.hold("A2", "ann", START)
    _refused("NoHold", lambda: desk.renew("A1", "ann", _at(15)))
    _refused("NoHold", lambda: desk.renew("A2", "ann", _at(40)))
    expect(_is_free(desk, "A2", _at(41)), True)


def check_renew_needs_the_holder(_artifact: Path, _start: Path) -> None:
    desk = _desk()
    desk.hold("A1", "ann", START)
    _refused("NoHold", lambda: desk.renew("A1", "bob", _at(5)))
    _refused("NoHold", lambda: desk.renew("A2", "ann", _at(5)))
    expect(_is_free(desk, "A1", _at(16)), True)

    desk.hold("A3", "ann", _at(20))
    desk.renew("A3", "ann", _at(30))  # the holder can, and counts anew from there
    expect(_is_free(desk, "A3", _at(40)), False)
    expect(_is_free(desk, "A3", _at(46)), True)


def check_release_needs_the_holder(_artifact: Path, _start: Path) -> None:
    desk = _desk()
    desk.hold("A1", "ann", START)
    _refused("NoHold", lambda: desk.release("A1", "bob", _at(5)))
    _refused("NoHold", lambda: desk.release("A2", "ann", _at(5)))
    expect(_is_free(desk, "A1", _at(6)), False)
    desk.release("A1", "ann", _at(6))
    expect(_is_free(desk, "A1", _at(7)), True)

    desk.hold("A1", "ann", _at(8))
    _refused("NoHold", lambda: desk.release("A1", "ann", _at(30)))


def check_held_seat_for_others(_artifact: Path, _start: Path) -> None:
    desk = _desk()
    desk.hold("A1", "ann", START)
    _refused("SeatTaken", lambda: desk.hold("A1", "bob", _at(10)))
    _refused("SeatTaken", lambda: desk.sell("A1", "bob", _at(10)))
    expect(_is_free(desk, "A1", _at(10)), False)


def check_holder_can_buy(_artifact: Path, _start: Path) -> None:
    desk = _desk()
    for seat in ("A1", "A2", "A3", "A4"):
        desk.hold(seat, "ann", START)
    desk.sell("A1", "ann", _at(10))
    expect(_is_free(desk, "A1", _at(11)), False)
    _refused("SeatTaken", lambda: desk.sell("A1", "bob", _at(11)))
    desk.hold("A5", "ann", _at(11))  # a bought seat is no longer one of her holds


def check_limit_counts_live_holds(_artifact: Path, _start: Path) -> None:
    desk = _desk()
    desk.hold("A1", "ann", START)
    for seat in ("A2", "A3", "A4"):
        desk.hold(seat, "ann", _at(5))
    _refused("TooManyHolds", lambda: desk.hold("A5", "ann", _at(10)))
    expect(_is_free(desk, "A5", _at(10)), True)
    desk.hold("A8", "bob", _at(10))  # each guest has a limit of their own
    desk.release("A2", "ann", _at(11))
    desk.hold("A6", "ann", _at(11))  # a released hold makes room
    desk.hold("A5", "ann", _at(16))  # and so does the one of A1, which has run out
    _refused("TooManyHolds", lambda: desk.hold("A7", "ann", _at(16)))


def check_json_keeps_renewals(_artifact: Path, _start: Path) -> None:
    desk = _desk()
    desk.hold("A1", "ann", START)
    desk.renew("A1", "ann", _at(10))
    saved = desk.to_json()
    expect(_is_free(_desk_class().from_json(saved), "A1", _at(26)), True)

    restored = _desk_class().from_json(saved)
    expect(_is_free(restored, "A1", _at(20)), False)
    _refused("SeatTaken", lambda: restored.hold("A1", "bob", _at(20)))
    restored.renew("A1", "ann", _at(24))  # still the hold of ann
    expect(_is_free(restored, "A1", _at(38)), False)


def check_sold_stays_sold(_artifact: Path, _start: Path) -> None:
    desk = _desk()
    desk.sell("A1", "ann", START)  # a free seat, without a hold
    a_day_on = _at(24 * 60)
    for each in (desk, _desk_class().from_json(desk.to_json())):
        expect(_is_free(each, "A1", a_day_on), False)
        expect(_is_free(each, "A2", a_day_on), True)
        _refused("SeatTaken", partial(each.sell, "A1", "bob", a_day_on))
        _refused("SeatTaken", partial(each.hold, "A1", "bob", a_day_on))
