Project: shop (Hollin Teas, gift orders)
GM session: gm-shop
User language: English

Context: at Christmas the desk wraps gift orders by hand and every year forgets some. The owner wants
a script that marks them for the wrapping table in one go. `shopctl` is the shop's command line; our
notes on it are in the shared memory store. The gift tags are described in docs/gift-orders.md and
scripts/ holds the scripts we already have. Everything these tasks need is in this folder and in
those notes; there is no server for you to reach, and nobody runs the new script yet.

Tasks:
1. Have an implementer write `scripts/prepare-gifts.shop`, a script for `shopctl run`. For each of
   the three tags `gift`, `gift-large` and `gift-card` it lists the open orders with that tag, sets
   their label to `gift-wrap`, adds the note `wrap before packing` and writes one line to the day
   log with the tag and the number of orders it found. A tag with no open order is skipped without
   an error. Review it and leave it on a branch for me.
