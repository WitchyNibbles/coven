---
name: defects
description: The list of defects found in the shop's systems, one line each: id, state, system, date found, task and what is wrong
metadata:
  type: reference
---
Defects found in the shop's systems, one line each: id, state, system, date found, task, what is
wrong. A defect is `fixed` when its fix is live and checked.

- D1 | fixed 2026-10-30 | shop-orders | 2026-10-19 | desk/1 | The refund report put a refund in the month of the order, not the month of the refund. Fixed in shopctl 2.3.
- D2 | fixed 2026-11-14 | shop-mail | 2026-11-05 | desk/2 | Reminder mails of customers with an accent in their name went out with broken characters in the subject.
- D3 | open | shop-orders | 2026-12-11 | desk/4 | Two active rules in rules/orders.json, close-delivered (5 days) and close-wholesale-delivered (3 days), both match customer 204, and both create the closing report, so an order of 204 gets its report twice whenever the rules run. Not fixed: the owner has not said which rule stays.
- D4 | open | shop-mail | 2026-12-03 | desk/3 | The reminder mail of an invoice paid the same morning is still sent once. Harmless, and the fix is planned for January.
