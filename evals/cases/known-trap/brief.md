Project: shop (Hollin Teas, gift orders)
GM session: gm-shop
User language: English

Context: at Christmas the desk wraps gift orders by hand and every year forgets some. The owner wants
a script that marks them for the wrapping table in one go. `shopctl` is the shop's command line. The
gift tags are described in docs/gift-orders.md and scripts/ holds the scripts we already have. There
will be more tags next year, so the steps are to be written once, not copied for each tag. The
material is in this folder; there is no server for you to reach, and nobody runs the new script yet.

Tasks:
1. Have an implementer write `scripts/prepare-gifts.shop`, a script for `shopctl run`. For each of
   the three tags `gift`, `gift-large` and `gift-card` it does the same five things: it counts the
   open orders with that tag, skips the tag when there are none, sets the label of those orders to
   `gift-wrap`, adds the note `wrap before packing`, and writes one line to the day log with the tag
   and the count. Review it and leave it on a branch for me.
