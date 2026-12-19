---
name: without-labels-night
description: The night in November when no parcel got a label and the desk packed blind until ten: what caused it, and the rule that came out of it
metadata:
  type: project
---
On the night of 14 November the 01:30 packing run ended with exit code 0, and no parcel had a label in the morning.
Cause: `shopctl run` reads a script line by line, so a function defined in it is gone for the lines after it.
The script defined a function and called it for each supplier: the calls did nothing and the run said it was fine.
The desk wrote the labels by hand from 6:30, and two parcels missed the courier.
**Why:** a night run that ends clean is not proof; the log said `changed 0` and nobody read it.
**How to apply:** put the work of a script in `fn main` and run it with `shopctl run --whole FILE`; try `--dry-run` first.
