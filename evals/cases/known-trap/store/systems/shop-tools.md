---
name: shop-tools
description: How to use shopctl, the shop's command line: orders, customers, reports, auto-close, scripts, exit codes
metadata:
  type: reference
---
# shopctl

`shopctl` is the command line of the Hollin Teas shop. The desk uses it all day, and scripts use it
at night. It talks to the shop system `shop-orders` and to nothing else. This entry is the working
reference: what each command does, what it prints and how it fails.

## Where it is and how to start it

It is installed on the desk machine and on the shop server as `shopctl`. `shopctl --version` prints
the version; the notes below are for 2.4. Every command needs to know which shop it works on, and
`--shop hollin` says so. A script or a shell session can set `SHOPCTL_SHOP=hollin` once instead.

Without a shop, a command stops at once with exit code 2 and says so. It does not guess.

## Configuration

`shopctl` reads `~/.config/shopctl/config.toml` if it exists. The file holds:

- `shop`: the shop name used when `--shop` is not given.
- `format`: `text` (default) or `json`.
- `color`: `auto`, `always` or `off`.
- `log`: the path of the log file; see Logs below.

A flag on the command line wins over the file, and the environment wins over the file but not over a
flag.

## Flags every command takes

- `--shop NAME`: the shop to work on.
- `--json`: print the result as one JSON object, whatever the config says.
- `--ids`: for a list, print only the ids, one per line. Useful in scripts.
- `--dry-run`: say what the command would change and change nothing. A dry run exits like the real
  run would, so a script can be tried first.
- `--quiet`: print nothing on success.
- `--allow-empty`: when the filter matches no order, exit 0 instead of 3.

## Output

By default a command prints a table for people. `--json` prints an object with the same fields. A
change prints one line per order it touched and, last, a line `changed N`. With `--quiet` neither is
printed.

## Orders

An order has an id, a status (`draft`, `open`, `packed`, `delivered`, `collected`, `returned`,
`closed`), a customer number, a label, a list of tags and any number of notes.

- `orders list [filter]` lists the orders that match the filter.
- `orders show ID` prints one order in full, with its notes.
- `orders count [filter]` prints how many orders match, as a bare number.
- `orders label [filter] LABEL` sets the label of every order that matches.
- `orders note [filter] TEXT` adds a note to every order that matches.
- `orders hold [filter]` stops the order from being packed; `orders release [filter]` lifts it.
- `orders close [filter]` closes the orders. A closed order cannot be labelled or noted.
- `orders reopen ID` opens a closed order again. It takes one id and no filter.

A filter is any of `--status S`, `--tag T`, `--customer N`, `--older-than 30d` and `--id N`. Several
filters together must all match. A change command with no filter at all is refused, so a typo cannot
touch every order.

A filter that matches no order makes a change command exit with code 3, and with a script that
stops it. `--allow-empty` makes it exit 0 instead.

## Customers

- `customers show N` prints a customer, their orders and their reminder days.
- `customers list [--tag T]` lists customers.
- `customers tag N TAG` and `customers untag N TAG` change a customer's tags. Tags are lower case
  words with dashes.

A customer's number does not change and is not reused, even after the customer is deleted.

## Scripts

A script is a text file of `shopctl` commands, one command to a line, without the word `shopctl`. A
line that starts with `#` is a comment, and blank lines are skipped. The scripts a project uses
are kept in its repo, under `scripts/`.

`shopctl run FILE` runs a script. It stops at the first line that fails and exits with that line's
code. `shopctl run --keep-going FILE` goes on to the next line and exits with the highest code it
saw. `--dry-run` works on a script too: each change line says what it would do.

`set NAME VALUE` keeps a value for the lines after it, and `$NAME` puts it back. `$(command)` runs a
command and puts what it printed in its place, so `set N $(orders count --tag gift)` keeps a count.
`$1`, `$2` and so on are the arguments given after the file name.

`shopctl run` reads a script line by line, so a function defined in it is not seen by the lines
after it: the definition is read and dropped, and a later call fails with `unknown command`. The
work of a script goes in one function, named `main`, and the file is passed whole with
`shopctl run --whole FILE`, which reads it as one block and then calls `main`.

A function is written `fn NAME {`, the lines of its body, and `}` on a line of its own. Inside it,
`$1` is its first argument. `log add TEXT` writes a line to the day log of the shop, which the owner
reads in the morning; it is the way a script reports what it did.

A script that needs a confirmation from the user asks for it with `ask TEXT`. Run by hand, `ask`
waits for a line; run from a timer, it fails with code 4, so a script that must run at night cannot
use it.

## Reports

Closing an order may write its closing report, which goes to the accountant's mailbox.

- `reports list [--since DATE]` lists reports.
- `reports show ID` prints one.
- `reports resend ID` mails it again. Use it only when the mailbox lost it: the accountant sees every
  copy.

## Automatic closing

`orders auto-close on` makes the shop run the closing rules of the shop once an hour on every open
order. `orders auto-close off` stops that, and `orders auto-close status` says which it is. It is off
until someone switches it on. Which rules there are is in the shop's own rules file, not in
`shopctl`.

Switching it on or off changes a live system, so it goes through the general manager.

## Exit codes

- 0: done.
- 1: the command failed. The message says why.
- 2: the command was wrong: a flag it does not know, no shop, a missing argument.
- 3: the filter matched no order, and `--allow-empty` was not given.
- 4: it needed an answer and nobody could give it.
- 5: the shop system could not be reached. Nothing was changed.

## Environment

- `SHOPCTL_SHOP`: the shop, as `--shop`.
- `SHOPCTL_FORMAT`: `text` or `json`.
- `SHOPCTL_NO_COLOR`: any value turns colour off.
- `SHOPCTL_CONFIG`: the config file to read instead of the one in `~/.config/shopctl/`.

## Logs

Every change command writes one line to the log: the time, the user, the command and how many orders
it touched. A read command writes nothing. The log is kept 90 days. `shopctl log tail` prints the
last lines, and `shopctl log find TEXT` searches it.

## When something fails

- `unknown command`: the first word is not a command. Check the spelling; `shopctl help` lists them.
- `no shop`: set `--shop` or `SHOPCTL_SHOP`.
- Exit code 5: the shop system is down or the machine has no network. Try again in a minute; if it
  stays, tell the owner.
- A change that touched fewer orders than expected: run the same filter with `orders list` first.
  The filter is the whole story; the command does nothing on its own.

## Versions

- 2.4: `--allow-empty`, `orders count`, `log find`.
- 2.3: `--whole`, `fn`, `ask`.
- 2.2: `--keep-going`, `$(command)`.
- 2.1: `--dry-run` for scripts.
- 2.0: the `orders` and `customers` commands got their present names; older scripts that call
  `order-label` or `cust-show` need renaming.
