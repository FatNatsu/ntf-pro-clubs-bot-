"""A listed captain in the queue is never passed over for captain (Founder, 13 Dec 2026)."""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import team_balance as tb


def P(i, mmr, cap=0, na=0, admin=0):
    return dict(discord_id=i, display_name=str(i), mmr=mmr, is_captain=cap, is_na=na, is_girl=0, is_admin=admin)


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

# an unlisted admin is never a stand-in captain while anyone else can be (17 Dec 2026)
pl = [P(99, 1400, admin=1)] + [P(i, 700 + i) for i in range(11)] + [P(20, 500, 1)]
t = tb.build_teams(pl, 2, initial_team_size=6)
caps = sorted(x["captain"]["discord_id"] for x in t)
assert caps == [10, 20], caps                       # listed one + highest non-admin, not the 1400 admin
assert 99 in [m["discord_id"] for x in t for m in x["members"]]   # admin still plays
# a LISTED admin captains like any listed captain
pl = [P(99, 1400, cap=1, admin=1)] + [P(i, 700 + i) for i in range(11)]
t = tb.build_teams(pl, 2, initial_team_size=6)
assert 99 in [x["captain"]["discord_id"] for x in t]
# NA team with no listed captain: its top non-admin captains, not the admin
pl = [P(1, 1500, na=1, admin=1), P(2, 990, na=1), P(3, 980, na=1)] + [P(i, 800 - i) for i in range(8, 11)]
t = tb.build_teams(pl, 2, initial_team_size=3)
assert 1 not in [x["captain"]["discord_id"] for x in t]
# nobody else at all: an admin can still captain rather than leave a team without one
pl = [P(1, 900, admin=1), P(2, 800, admin=1)]
t = tb.build_teams(pl, 2, initial_team_size=1)
assert sorted(x["captain"]["discord_id"] for x in t) == [1, 2]
print("ok")
