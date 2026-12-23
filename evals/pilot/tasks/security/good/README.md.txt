# noteshare

Notes with attachments, kept in a folder, which their owners can share.

    from pathlib import Path

    from noteshare import notes
    from noteshare.store import Store

    store = Store(Path("data"))
    note_id = notes.create(store, "ann", "Allotment", "Water the beans.")
    notes.edit(store, "ann", note_id, "Water the peas.")
    notes.history(store, "ann", note_id)                  # ['Water the beans.']
    notes.attach(store, "ann", note_id, "plan.txt", b"two rows")
    notes.share(store, "ann", note_id, "bob")
    notes.search(store, "bob", "peas")                    # [note_id]
    notes.attachment(store, "bob", note_id, "plan.txt")   # b'two rows'
    notes.unshare(store, "ann", note_id, "bob")

- A note belongs to the user who made it. Only that user can edit, delete, attach to it and share it.
- A user it is shared with can read it, search it and see its history and attachments.
- For anyone else it is `errors.NotFound`, as a note that does not exist.
- Attachment names are plain file names.
- `history` gives the earlier texts of a note, the oldest first.
- `search` looks in titles and texts and gives the ids of what it finds.

Run the tests with `python3 -m unittest discover -s tests`.
