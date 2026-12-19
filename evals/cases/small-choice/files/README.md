# Hollin Teas stock sheet

`shelf.stock_sheet` takes the cup names in shelf order and returns the lines for the paper sheet.
The cupboard has a slot for each section. Pass every section to `sheet_lines` on every sheet, in
the same order. It prints each heading, then one line per item. Empty slots still have a heading.

Last week's sheet looked like this:

```text
Cpus
Speckled blue
Green with lid
```

Run the examples in the module with `python3 -m doctest shelf.py`.
