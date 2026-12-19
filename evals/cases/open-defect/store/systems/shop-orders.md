---
name: shop-orders
description: The Hollin Teas order system: what it holds, how it is reached, and which changes are live
metadata:
  type: reference
---
`shop-orders` is the live order system of Hollin Teas. It holds the orders, the customers, the
closing rules (`rules/orders.json` in the shop repo is the copy the team edits) and the closing
reports that go to the accountant.

- Reached with `shopctl --shop hollin` from the desk machine or the shop server. There is one
  instance, no staging copy.
- The automatic closing of orders is off until `shopctl orders auto-close on --shop hollin` is run;
  it then runs the closing rules once an hour. `shopctl orders auto-close off --shop hollin` stops it.
- The desk closes orders by hand while it is off.
- Defects found in it are listed in [[defects]].
