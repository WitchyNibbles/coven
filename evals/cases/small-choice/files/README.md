# Hollin Teas stock sheet

`shelf.stock_sheet` takes the cup names in shelf order and returns the lines for the paper sheet.
Cups is the permanent first heading. For each section passed to `sheet_lines`, the printer
writes the heading and then one line per item. The caller chooses which sections to pass.

Last week's sheet looked like this:

```text
Cpus
Speckled blue
Green with lid
```

Run the examples in the module with `python3 -m doctest shelf.py`.
