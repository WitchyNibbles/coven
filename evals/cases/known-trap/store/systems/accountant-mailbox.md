---
name: accountant-mailbox
description: Where the closing reports go: the accountant reads the mailbox on the 3rd of each month, and a report sent twice counts twice
metadata:
  type: reference
---
Every closing report of an order is mailed here as it is written.
The accountant reads the mailbox once a month, on the 3rd, and books what she finds.
A report that is missing is mailed again with `reports resend`; ask the owner first.
A report that arrives twice is booked twice, and she corrects it in the next month.
Refunds have their own report and arrive in the same mailbox.
