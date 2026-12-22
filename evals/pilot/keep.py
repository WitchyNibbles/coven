"""What stays of a run, in `keep/`: nothing is written there that is not masked, and all that is
written or dropped is searched for the token first."""

from __future__ import annotations

import contextlib
import json
import tempfile
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final, overload

from scratch import first_line, mask

from pilot.evidence import Evidence
from pilot.meter import copy_transcripts

LEAKED: Final = "the token was in what the run wrote"


def _holds(token: str, *contents: bytes) -> bool:
    forms = {token.encode(), json.dumps(token, ensure_ascii=False)[1:-1].encode()}
    return any(form in content for form in forms for content in contents if token)


def write_masked(file: Path, data: bytes, token: str) -> None:
    """Writes `data` to `file` without the token."""
    text = mask(data.decode(errors="surrogateescape"), token)
    file.write_bytes(text.encode(errors="surrogateescape"))


@overload
def _masked(value: str, token: str) -> str: ...
@overload
def _masked[T](value: T, token: str) -> T: ...
def _masked(value: object, token: str) -> object:
    """`value` without the token in any of its texts."""
    match value:  # each arm gives back the type it matched
        case str():
            return mask(value, token)
        case tuple():
            return tuple(_masked(item, token) for item in value)
        case dict():
            return {_masked(key, token): _masked(item, token) for key, item in value.items()}
        case _:
            return value


def _numbered(folder: Path, name: str, fits: Callable[[Path], bool]) -> Path:
    """`folder / name`, or the first `name~2`, `name~3`, ... before its suffix that `fits`."""
    stem, dot, suffix = name.partition(".")
    place, number = folder / name, 1
    while not fits(place):
        number += 1
        place = folder / f"{stem}~{number}{dot}{suffix}"
    return place


def _free_place(folder: Path, names: Sequence[str]) -> Path:
    """Where to write a new file at `names` below `folder`, two of which can be one once masked."""
    for name in names[:-1]:
        folder = _numbered(folder, name, lambda path: path.is_dir() or not path.exists())
    folder.mkdir(parents=True, exist_ok=True)
    return _numbered(folder, names[-1], lambda path: not path.exists())


def _read_if_there(file: Path) -> bytes:
    return file.read_bytes() if file.exists() else b""


@dataclass
class Keeper:
    """Keeps a run, and remembers whether the token was in any of it."""

    token: str = field(repr=False)
    home: Path  # the agent's, with its transcripts
    host: Path  # the harness's, with the stream and stderr
    keep: Path
    fail: Callable[[str], None]  # ends the run as a crash, with a masked reason
    leaked: bool = False

    @contextlib.contextmanager
    def _or_crash(self) -> Iterator[None]:
        """A file that cannot be written ends the run as a crash, and what follows still happens."""
        try:
            yield
        except OSError as error:  # its message can name a file of the agent's
            self.fail(first_line(str(error), self.token))

    def session(self) -> None:
        """The stream and the transcripts, searched also for what the CLI wrote to stderr."""
        stream = _read_if_there(self.host / "stream.jsonl")
        self.leaked |= _holds(self.token, stream, _read_if_there(self.host / "stderr"))
        with self._or_crash():
            write_masked(self.keep / "stream.jsonl", stream, self.token)
        with self._or_crash():
            self._transcripts()

    def _transcripts(self) -> None:
        """The transcripts, masked, names too. They are copied out of the home into `host/` first,
        so that `keep/` never holds anything that is not masked. Each is searched before it is
        written."""
        with tempfile.TemporaryDirectory(dir=self.host) as folder:
            raw = Path(folder)
            if not copy_transcripts(self.home, raw):
                self.fail("the transcripts could not all be copied and searched")
            for source in sorted(path for path in raw.rglob("*") if path.is_file()):
                parts = source.relative_to(raw).parts
                names = [mask(part, self.token) for part in parts]
                data = source.read_bytes()
                self.leaked |= _holds(self.token, data) or tuple(names) != parts
                with self._or_crash():
                    place = _free_place(self.keep / "transcripts", names)
                    write_masked(place, data, self.token)

    def bundle(self, evidence: Evidence) -> None:
        """Keeps the bundle only when no git object and nothing in it holds the token."""
        if _holds(self.token, evidence.objects, evidence.bundle):
            self.leaked = True
        elif evidence.bundle:
            with self._or_crash():
                (self.keep / "result.bundle").write_bytes(evidence.bundle)

    def masked[T](self, value: T) -> T:
        """`value` without the token in any of its texts."""
        clean = _masked(value, self.token)
        self.leaked |= clean != value
        return clean
