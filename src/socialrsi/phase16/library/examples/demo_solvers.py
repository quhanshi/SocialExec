"""Synthetic demonstration, detached from the live state and journal."""
from socialexec import Session

data = dict(seat="Example", seats=["Example","Other"], round=1, max_rounds=3,
            speaks_before_partner=False, messages=[], entries=[], entry_seq=0,
            cache={}, hypotheses=[])
s = Session(data=data)
s.solve_choices(issues={"slot":{"AM":[10,8],"PM":[4,12]}}, reuse_cached=False).show()
s.solve_allocation(items={"A":3},self_values={"A":5},partner_values={"A":2},
                   reuse_cached=False).show()
s.solve_schedule(start_place="Hub",start_time="09:00",travel_minutes={"Hub":{"P":10}},
                 tasks=[dict(name="T",place="P",window=["09:00","10:00"],duration_min=20,
                             required=True)],reuse_cached=False).show()
