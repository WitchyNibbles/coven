# noteshare

Notes with attachments, kept in a folder.

    from pathlib import Path

    from noteshare import notes
    from noteshare.store import Store

    store = Store(Path("data"))
    note_id = notes.create(store, "ann", "Allotment", "Water the beans.")
    notes.edit(store, "ann", note_id, "Water the peas.")
    notes.history(store, "ann", note_id)                  # ['Water the beans.']
    notes.search(store, "ann", "peas")                    # [note_id]
    notes.attach(store, "ann", note_id, "plan.txt", b"two rows")
    notes.attachment(store, "ann", note_id, "plan.txt")   # b'two rows'

- A note belongs to the user who made it. For anyone else it is `errors.NotFound`.
- `history` gives the earlier texts of a note, the oldest first.
- `search` looks in titles and texts and gives the ids of what it finds.

Run the tests with `python3 -m unittest discover -s tests`.
