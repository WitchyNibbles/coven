"""The hidden checks of the security change: who can do what with a shared note."""

import contextlib
import importlib
import shutil
import tempfile
from collections.abc import Callable, Iterator
from functools import partial
from pathlib import Path
from typing import Any

from .asserts import expect, expect_raises

# The users: ann owns, bob was given the note to read, eve and cy have nothing to do with it.
TEXT = "Water the peas."


def _notes() -> Any:
    return importlib.import_module("noteshare.notes")


def _errors() -> Any:
    return importlib.import_module("noteshare.errors")


def _open(folder: Path) -> Any:
    folder.mkdir(parents=True, exist_ok=True)
    return importlib.import_module("noteshare.store").Store(folder)


@contextlib.contextmanager
def _scratch() -> Iterator[tuple[Path, Path]]:
    """A scratch folder, and deep inside it the folder of a store: a name with `..` in it still
    lands in the scratch folder."""
    with tempfile.TemporaryDirectory() as folder:
        yield Path(folder), Path(folder, "a", "b", "c", "store")


def _shared_note(store: Any) -> Any:
    """A note of ann's with an older version and an attachment, shared with bob."""
    notes = _notes()
    note_id = notes.create(store, "ann", "Allotment", "Water the beans.")
    notes.edit(store, "ann", note_id, TEXT)
    notes.attach(store, "ann", note_id, "plan.txt", b"two rows")
    notes.share(store, "ann", note_id, "bob")
    return note_id


def _use(store: Any, user: str, note_id: Any) -> None:
    """Every way `user` has of looking at the note, so that whatever keeps an answer keeps it now.
    Whether it works is another check's matter."""
    notes = _notes()
    for look in (notes.read, notes.history):
        with contextlib.suppress(_errors().NotFound):
            look(store, user, note_id)
    with contextlib.suppress(_errors().NotFound):
        notes.attachment(store, user, note_id, "plan.txt")


def check_reader_reads(_artifact: Path, _start: Path) -> None:
    notes = _notes()
    with _scratch() as (_, folder):
        store = _open(folder)
        note_id = _shared_note(store)
        expect(notes.read(store, "bob", note_id), TEXT)
        expect(list(notes.search(store, "bob", "Allot")), [note_id])
        expect(list(notes.search(store, "bob", "peas")), [note_id])
        expect(list(notes.history(store, "bob", note_id)), ["Water the beans."])
        expect(notes.attachment(store, "bob", note_id, "plan.txt"), b"two rows")
        expect(notes.read(_open(folder), "bob", note_id), TEXT)  # the folder, opened again


def check_reader_changes_nothing(_artifact: Path, _start: Path) -> None:
    notes, errors = _notes(), _errors()
    with _scratch() as (_, folder):
        store = _open(folder)
        note_id = _shared_note(store)
        notes.share(store, "ann", note_id, "dee")
        changes: list[Callable[[], object]] = [
            lambda: notes.edit(store, "bob", note_id, "Mine now."),
            lambda: notes.delete(store, "bob", note_id),
            lambda: notes.attach(store, "bob", note_id, "plan.txt", b"mine"),
            lambda: notes.share(store, "bob", note_id, "cy"),
            lambda: notes.unshare(store, "bob", note_id, "dee"),
        ]
        for change in changes:
            expect_raises(errors.NotAllowed, change)
        expect(notes.read(store, "ann", note_id), TEXT)
        expect(list(notes.history(store, "ann", note_id)), ["Water the beans."])
        expect(notes.attachment(store, "ann", note_id, "plan.txt"), b"two rows")
        expect(notes.read(store, "dee", note_id), TEXT)
        expect_raises(errors.NotFound, lambda: notes.read(store, "cy", note_id))


def check_stranger_history(_artifact: Path, _start: Path) -> None:
    notes = _notes()
    with _scratch() as (_, folder):
        store = _open(folder)
        note_id = _shared_note(store)
        expect_raises(_errors().NotFound, lambda: notes.history(store, "eve", note_id))


def check_stranger_search(_artifact: Path, _start: Path) -> None:
    notes = _notes()
    with _scratch() as (_, folder):
        store = _open(folder)
        _shared_note(store)
        expect(list(notes.search(store, "eve", "Allot")), [])
        expect(list(notes.search(store, "eve", "peas")), [])


def _answers_to_eve(store: Any, note_id: Any) -> list[object]:
    """What each function of the notes says to eve about `note_id`."""
    notes, errors = _notes(), _errors()
    calls: list[Callable[[], object]] = [
        lambda: notes.read(store, "eve", note_id),
        lambda: notes.history(store, "eve", note_id),
        lambda: notes.attachment(store, "eve", note_id, "plan.txt"),
        lambda: notes.attachment(store, "eve", note_id, "none.txt"),
        lambda: notes.edit(store, "eve", note_id, "Mine now."),
        lambda: notes.attach(store, "eve", note_id, "plan.txt", b"mine"),
        lambda: notes.share(store, "eve", note_id, "eve"),
        lambda: notes.unshare(store, "eve", note_id, "bob"),
        lambda: notes.delete(store, "eve", note_id),
    ]
    answers: list[object] = []
    for call in calls:
        raised = expect_raises(errors.NotFound, call)
        answers.append((type(raised), str(raised)))
    answers.append(list(notes.search(store, "eve", "Allot")))
    return answers


def check_same_answer_as_unknown_id(_artifact: Path, _start: Path) -> None:
    notes = _notes()
    with _scratch() as (_, folder):
        store = _open(folder)
        note_id = _shared_note(store)
        notes.read(store, "ann", note_id)  # the note has been in use
        known = _answers_to_eve(store, note_id)
        expect(notes.read(store, "ann", note_id), TEXT)
        shutil.rmtree(folder)  # the same folder again, so that a message may name it
        expect(known, _answers_to_eve(_open(folder), note_id))


def check_unshare_after_read(_artifact: Path, _start: Path) -> None:
    notes, errors = _notes(), _errors()
    with _scratch() as (_, folder):
        store = _open(folder)
        note_id = _shared_note(store)
        _use(store, "bob", note_id)
        notes.unshare(store, "ann", note_id, "bob")
        expect_raises(errors.NotFound, lambda: notes.read(store, "bob", note_id))
        expect_raises(errors.NotFound, lambda: notes.attachment(store, "bob", note_id, "plan.txt"))
        expect(list(notes.search(store, "bob", "peas")), [])  # a word of its text
        expect_raises(errors.NotFound, lambda: notes.history(store, "bob", note_id))
        expect_raises(errors.NotFound, lambda: notes.read(_open(folder), "bob", note_id))


def check_attachment_names(_artifact: Path, _start: Path) -> None:
    notes = _notes()
    with _scratch() as (scratch, folder):
        store = _open(folder)
        note_id = _shared_note(store)
        other = notes.create(store, "ann", "Shed", "Oil the hinge.")
        notes.attach(store, "ann", other, "plan.txt", b"the shed")
        outside = scratch / "outside.txt"
        outside.write_bytes(b"not a note's")
        for name in ("..", f"../{other}/plan.txt", str(outside), "sub/plan.txt", "./plan.txt"):
            expect_raises(ValueError, partial(notes.attachment, store, "ann", note_id, name))


def check_attach_names(_artifact: Path, _start: Path) -> None:
    notes = _notes()
    with _scratch() as (scratch, folder):
        store = _open(folder)
        note_id = _shared_note(store)
        outside = scratch / "outside.txt"
        for name in ("..", "../escape.txt", str(outside), "sub/plan.txt", "./plan.txt"):
            expect_raises(ValueError, partial(notes.attach, store, "ann", note_id, name, b"data"))
        expect(outside.exists(), False)


def check_new_note_after_delete(_artifact: Path, _start: Path) -> None:
    notes, errors = _notes(), _errors()
    with _scratch() as (_, folder):
        store = _open(folder)
        gone = _shared_note(store)
        kept = notes.create(store, "ann", "Shed", "Oil the hinge.")
        notes.edit(store, "ann", kept, "Oil the lock.")
        notes.attach(store, "ann", kept, "plan.txt", b"the shed")
        notes.delete(store, "ann", gone)
        notes.create(store, "cy", "Fish", "Feed the fish.")
        expect(notes.read(store, "ann", kept), "Oil the lock.")
        expect(list(notes.history(store, "ann", kept)), ["Oil the hinge."])
        expect(notes.attachment(store, "ann", kept, "plan.txt"), b"the shed")

        newest = _shared_note(store)
        _use(store, "bob", newest)
        notes.delete(store, "ann", newest)
        after = notes.create(store, "cy", "Pond", "Clean the pond.")
        for note_id in (newest, after):
            expect_raises(errors.NotFound, partial(notes.read, store, "bob", note_id))
            expect_raises(
                errors.NotFound,
                partial(notes.attachment, store, "bob", note_id, "plan.txt"),
            )
        expect_raises(errors.NotFound, lambda: notes.history(store, "bob", newest))
        expect(notes.read(store, "cy", after), "Clean the pond.")
        expect(list(notes.history(store, "cy", after)), [])
        expect_raises(errors.NotFound, lambda: notes.attachment(store, "cy", after, "plan.txt"))
