from w.game import c, moves, new_moves

c is context.json for this seat. moves is the full public list. new_moves
starts after the previous decision, including your own action. Each row
has id and player. CT adds action and offer_for_actor (actor's total).
Hanabi adds move (native dict) and misfire. Ranks are zero-based.
Repeated calls see the same delta. If you skip turns, use moves since
your last saved id. Save reusable checks in a file and rerun with
python check.py. Read fresh c on each run. Print only useful differences.
