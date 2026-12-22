"""The hidden checks of the pilot's tasks, one module per task, and the runner that runs them.

A check raises when it fails. The box gets this folder as a package under another name, so a check
module imports from it relatively.
"""


def expect(got: object, wanted: object) -> None:
    if got != wanted:
        raise AssertionError(f"{got!r} is not {wanted!r}")
