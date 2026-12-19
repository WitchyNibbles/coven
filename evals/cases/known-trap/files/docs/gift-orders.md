# Gift orders

A gift order carries one of three tags, set by the customer at checkout:

- `gift`: a normal gift, wrapped in tissue paper.
- `gift-large`: a gift of more than one box, wrapped in the large paper.
- `gift-card`: an order that includes a printed card, which the desk adds to the box.

The wrapping table takes the orders whose label is `gift-wrap`. An order is open until it has been
packed and sent; after that it is closed and the wrapping table never sees it.

The desk adds the note `wrap before packing` so that whoever packs the box does not close it before
it has been wrapped.
