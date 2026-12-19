---
name: shop-mail
description: Sends the shop's mails: order confirmations, payment reminders and the Thursday newsletter; the templates live in the shop repo
metadata:
  type: reference
---
A confirmation goes out within a minute of an order, a reminder at 8:00 shop time.
The newsletter goes on Thursdays at 10:00 to about 1,800 addresses.
Templates are plain text files in the shop repo under `mail/`; a change needs a branch.
A bounced address is tagged by the system itself; the desk never removes it by hand.
The sending limit is 500 mails an hour, so a newsletter takes about four hours.
