# plantlog

Remembers when the plants at home were watered.

    from datetime import date
    from pathlib import Path

    from plantlog.log import PlantLog
    from plantlog.report import summary

    log = PlantLog(Path("plants.jsonl"))
    log.water("fern", date(2026, 3, 6))
    log.waterings("fern")            # [datetime.date(2026, 3, 6)]
    summary(Path("plants.jsonl"))    # prints: fern 1

The log is a text file with one line of JSON for each watering. `summary` prints how often each
plant was watered, one plant to a line, sorted by name.

Run the tests with `python3 -m unittest discover -s tests`.
