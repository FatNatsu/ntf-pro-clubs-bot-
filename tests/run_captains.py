"""A listed captain in the queue is never passed over for captain (Founder, 13 Dec 2026)."""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import team_balance as tb


def P(i, mmr, cap=0, na=0):
    return dict(discord_id=i, display_name=str(i), mmr=mmr, is_captain=cap, is_na=na, is_girl=0)


def seated(teams):
    return sorted(m["discord_id"] for t in teams for m in t["members"])


# spare listed captains captain the NA team too, instead of its highest-rated NA player
pl = [P(1, 1000, na=1), P(2, 990, na=1), P(3, 980, na=1), P(4, 970, na=1), P(5, 900, 1), P(6, 890, 1), P(7, 880, 1)] + [P(i, 800 - i) for i in range(8, 13)]
t = tb.build_teams(pl, 3, initial_team_size=4)
assert all(x["captain"]["is_captain"] for x in t) and seated(t) == list(range(1, 13)) and all(len(x["members"]) == 4 for x in t)

# fewer listed captains than teams: every listed one captains, only the rest fall back
pl = [P(1, 1000, na=1), P(2, 990, na=1), P(3, 980, na=1), P(4, 970, na=1), P(5, 900, 1)] + [P(i, 800 - i) for i in range(8, 15)]
t = tb.build_teams(pl, 3, initial_team_size=4)
assert 5 in [x["captain"]["discord_id"] for x in t] and seated(t) == sorted(p["discord_id"] for p in pl)

# plain queue, 2 listed + 1 more: listed ones captain
pl = [P(i, 700 + i) for i in range(10)] + [P(20, 500, 1), P(21, 400, 1)]
t = tb.build_teams(pl, 2, initial_team_size=6)
assert sorted(x["captain"]["discord_id"] for x in t) == [20, 21]
print("ok")
