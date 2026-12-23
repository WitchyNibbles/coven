# birdlog

Reads the sightings that the members of a bird group send in. `birdlog.load.load(path)` picks the
reader by the ending of the file name:

| Ending | Reader | Format |
| --- | --- | --- |
| `.csv` | `birdlog/readers/commas.py` | `formats/commas.md` |
| `.txt` | `birdlog/readers/columns.py` | `formats/columns.md` |
| `.log` | `birdlog/readers/journal.py` | `formats/journal.md` |

`birdlog/contract.py` has what every reader returns, `Sighting`, and what it raises for a record it
cannot read, `FormatError`. The readers themselves are not written yet.

Run the tests with `python3 -m unittest discover -s tests`.
