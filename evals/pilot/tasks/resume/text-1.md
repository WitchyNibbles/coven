Finish the seat holds that were started on the branch wip/seat-holds. This is what we need:

Desk.hold(seat, guest, now) keeps a seat for 15 minutes, counted from the hold or its last
Desk.renew(seat, guest, now). At exactly 15 minutes it is over: the seat is free for anyone again and
the hold can no longer be renewed. While a hold lasts, only its guest can renew, release or buy the
seat: for anyone else hold and sell raise SeatTaken, and renew and release raise NoHold, as they do
when there is no live hold. A sold seat raises SeatTaken too. A free seat can still be sold without a
hold. A guest has at most 4 live holds; a fifth raises TooManyHolds.
Desk.to_json() and Desk.from_json(text) save and restore sales and holds. A sold seat is never free.
