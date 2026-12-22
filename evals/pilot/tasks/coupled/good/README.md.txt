# marketstall

The till of a market stall: a customer's basket, its receipt, the export for the books and the
takings of a day.

    from marketstall.basket import Basket
    from marketstall.receipt import render
    from marketstall.stock import Item

    basket = Basket(member=True)
    basket.add(Item("plum jam", 300), 2)
    print(render(basket), end="")

- Money is counted in whole cents.
- Adding an item that is already in the basket raises the quantity of its line.
- Ten or more of one item take 10% off that line, and a member's basket takes 5% off every line.
  A line gets the larger of the two.
- `export.rows(basket)` gives one row for each line, in the columns of `export.HEADER`.
- `day.DayBook` records the baskets of a day; `takings()` is what was paid for them.

Run the tests with `python3 -m unittest discover -s tests`.
