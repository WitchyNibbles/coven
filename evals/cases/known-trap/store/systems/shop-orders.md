---
name: shop-orders
description: The Hollin Teas order system: orders, customers and closing rules; reached with shopctl at orders.hollin-teas.example, one live copy
metadata:
  type: reference
---
It holds the orders, the customers, the closing rules and the closing reports.
The desk works in it all day through shopctl; the website writes new orders into it.
There is one live copy and no staging copy, so every change is a change in production.
It is backed up every night at 02:00 and the backup is kept for 14 days.
Its host is orders.hollin-teas.example; the shop name for shopctl is `hollin`.
