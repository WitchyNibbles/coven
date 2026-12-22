Give the stall two discounts. Ten or more of one item takes 10% off that line. A basket made with
Basket(member=True) takes 5% off every line. They do not add up: a line gets the larger one.

Replace pricing.line_total with pricing.price_line(item, quantity, member=False). It returns a frozen
dataclass LinePrice(gross, discount, net) in whole cents. The discount is worked out on the whole
line and rounded half up.

Everything that shows or adds up money follows it. A receipt line and the export's amount_cents column
keep the gross amount. The receipt prints "  discount  -0.50" under a line that has a discount, and
nothing under one that has none. Basket.total(), which the receipt prints last, adds the net amounts.
export.HEADER gets a last column, discount_cents, and every row its value. DayBook.takings() counts
what was paid. A basket without discounts prints the same receipt as today.
