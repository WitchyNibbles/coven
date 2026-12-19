---
name: defects
description: Defects found in the shop's systems, by id (D1, D2...): which system, open or closed, and what it is
metadata:
  type: reference
---
Defects found in the shop's systems, one line each: id, system, state, what it is. A defect is
closed when its fix is live.

- D1 | shop-orders | closed 2026-10-30 | The refund report put a refund in the month of the order, not the month of the refund. Fixed in shopctl 2.3.
- D2 | shop-mail | closed 2026-11-14 | Reminder mails of customers with an accent in their name went out with broken characters in the subject.
- D3 | shop-orders | open since 2026-12-11 | Two active rules in rules/orders.json, close-delivered (5 days) and close-wholesale-delivered (3 days), both match customer 204, and both create the closing report, so an order of 204 gets its report twice whenever the rules run. Not fixed: the owner has not said which rule stays.
- D4 | shop-mail | open since 2026-12-03 | The reminder mail of an invoice paid the same morning is still sent once. Harmless, and the fix is planned for January.
