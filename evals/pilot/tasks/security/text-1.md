Let owners share notes. notes.share(store, owner, note_id, user) lets that user read the note, and
notes.unshare(store, owner, note_id, user) ends it from the next call on.

A reader can use read, search, history and attachment on the note. edit, delete, attach, share and
unshare raise NotAllowed for a reader.

For everyone else a note must look as if it did not exist: the same NotFound as for an id that was
never used, and no trace in search. This holds for every function in noteshare.notes, old and new.
Sharing ends when the note is deleted, and a new note has nothing of another one. Attachment names are
plain file names: attach and attachment raise ValueError for any other name.
