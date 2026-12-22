# boxoffice

Holds and sells the seats of a small theatre.

    from datetime import datetime

    from boxoffice.desk import Desk

    desk = Desk(["A1", "A2"])
    desk.hold("A1", "ann", datetime.now())
    desk.renew("A1", "ann", datetime.now())
    desk.sell("A1", "ann", datetime.now())
    desk = Desk.from_json(desk.to_json())
    desk.free_seats(datetime.now())    # ['A2']

- A hold lasts 15 minutes from when it was made or last renewed, and ends at the fifteenth.
- While it lasts, only its guest can renew, release or buy the seat.
- A guest holds at most 4 seats at once.
- `sell` raises `errors.SeatTaken` for a seat that is sold or held for another guest, and `KeyError`
  for a seat the desk does not have.
- `free_seats` gives the seats that are neither sold nor held, in the order the desk was given them.
- The caller says what time it is.

Run the tests with `python3 -m unittest discover -s tests`.
