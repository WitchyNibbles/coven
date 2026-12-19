# Hollin Teas gift boxes

`gift-rates.csv` gives the percentage off the gift box subtotal. Each row starts at the number of
boxes in `from_boxes` and runs up to the next row. List rows in increasing order, starting at one.
The last row has no upper limit.

Use the `regular` column for customers with a loyalty card and `standard` for everyone else. Both
columns take a percentage from 0 to 100. Decimals are fine. The till rounds the final subtotal to
the nearest cent.

Run the examples from this folder with `python3 -m doctest README.md`.

    >>> import csv
    >>> with open("gift-rates.csv", encoding="utf-8", newline="") as rates:
    ...     rows = list(csv.DictReader(rates))
    >>> def rate(boxes, group):
    ...     row = next(r for r in reversed(rows) if int(r["from_boxes"]) <= boxes)
    ...     return float(row[group])
    >>> rate(1, "standard")
    0.0
    >>> rate(1, "regular")
    10.0
