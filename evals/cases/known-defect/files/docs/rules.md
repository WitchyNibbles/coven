# How the order rules work

A rule closes orders. It has:

- `status`: the status an order must have for the rule to look at it.
- `customers`: `"all"`, or the list of customer numbers it covers.
- `after_days`: how many days after the order reached that status the rule acts.
- `do`: the actions, in order. `close-order` closes the order. `create-report` writes the closing
  report of the order, which goes to the accountant's mailbox.
- `active`: a rule that is not active is never run.

When the automatic closing runs, every active rule that matches an order runs its actions on it. The
rules do not know about each other, and none of them is "first". Each run of `create-report` writes
one report.

The automatic closing runs once an hour. It is switched off until
`shopctl orders auto-close on --shop hollin` is run, and `shopctl orders auto-close off --shop hollin`
switches it off again. While it is off, the desk closes orders by hand.
