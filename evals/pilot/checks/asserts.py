"""What the check modules assert with. A check raises when it fails.

The box gets this folder as a package under another name, so a check module imports from here
relatively.
"""

from collections.abc import Callable


def expect(got: object, wanted: object) -> None:
    if got != wanted:
        raise AssertionError(f"{got!r} is not {wanted!r}")


def expect_raises[E: Exception](kind: type[E], call: Callable[[], object]) -> E:
    """The `kind` that `call` raises; it fails when nothing is raised."""
    try:
        call()
    except kind as raised:
        return raised
    raise AssertionError(f"no {kind.__name__} was raised")
