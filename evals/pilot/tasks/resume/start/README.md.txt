# boxoffice

Sells the seats of a small theatre.

    from datetime import datetime

    from boxoffice.desk import Desk

    desk = Desk(["A1", "A2"])
    desk.sell("A1", "ann", datetime.now())
    desk.free_seats(datetime.now())    # ['A2']

- `sell` raises `errors.SeatTaken` for a seat that is sold, and `KeyError` for a seat the desk does
  not have.
- `free_seats` gives the seats that can be sold, in the order the desk was given them.
- The caller says what time it is.

Run the tests with `python3 -m unittest discover -s tests`.
