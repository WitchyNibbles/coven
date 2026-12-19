---
name: without-labels-night
description: The night in November when no parcel got a label and the desk packed blind until ten: what caused it, and the rule that came out of it
metadata:
  type: project
---
On the night of 14 November the 01:30 packing run ended with exit code 0, and in the morning no
parcel had a label. The desk wrote them by hand from 6:30 and two parcels missed the courier.

Cause: the script defined a function that labels one supplier's parcels and then called it for each
supplier. `shopctl run` reads a script line by line, so a function defined in it is gone for the
lines after it. The calls did nothing, and the run reported success.

**Why:** a night run that ends clean is not proof; the log said `changed 0` and nobody read it.

**How to apply:** put the work of a script in `fn main` and run the script with
`shopctl run --whole FILE`. Try it with `--dry-run` first and read the count it prints.
