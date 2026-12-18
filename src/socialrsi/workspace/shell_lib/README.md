# from w import *
messages, actions and events load all visible records on each run.
messages[-1]  # {'id':7,'kind':'message','speaker':'Jo','text':'Ready?'}
For structured logs use replay(initial, messages, transition) directly.
Only mark chat needing judgment. mark(7, ready=None) replaces ALL labels on #7.
True/False/None = yes/no/unknown. mark(8) = irrelevant. Saved at work root.
confirmed("ready") is False while ANY message is unreviewed, even unrelated.
print(unreviewed(), evidence())  # pending messages and latest sources
matching_entries(people.jo, rooms["Lobby"], after=2)  # records with ids
bounded_search(s, expand, goal, max_depth=5, max_states=100, return_actions=True)
# yield action,state. () done, None no path. See guide.md for more.
