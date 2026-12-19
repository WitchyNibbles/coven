# Hollin Teas shop code

A small package for the shop's receipts and prices.

- `shop/money.py`: arithmetic on prices.
- `shop/receipt.py`: the text of a receipt.

Prices are whole cents everywhere; only `format_cents` turns them into text. Tests live in `tests/`
and run with `pytest`.
