"""EA friendly stats (18 Dec 2026): EA's page is matched to NTF results, only
players who linked their EA name and actually played that NTF game are
credited, nothing is counted twice, and the boards rank fairly."""
import sys, os, json, time, tempfile
os.environ["PRO_CLUBS_DB_PATH"] = os.path.join(tempfile.mkdtemp(), "ea.db")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import database as db
import ea_stats

db.init_db()
G = 9100
NTF, TFP = "No Troll Fifa", "The Fifth Pass"
for c in (NTF, TFP):
    db.add_club(G, c)


def result(session_id, a, b, a_ids, b_ids, sa, sb, pens=False, a_won=None, stats=True):
    db.create_matches(session_id, [[(a, b)]])
    m = [x for x in db.get_matches_for_session(session_id) if x["status"] == "pending"][-1]
    a_won = sa > sb if a_won is None else a_won
    ok = db.record_match_result(
        m["id"], a if a_won else b, sa, sb, pens, guild_id=G, session_id=session_id, mode="rivals",
        team_a_id=a, team_b_id=b, team_a_player_ids=a_ids, team_b_player_ids=b_ids, club_a=NTF, club_b=TFP,
        a_won=a_won, new_mmr={p: 500 for p in a_ids + b_ids}, record_stats=stats)
    assert ok
    return m["id"]


for p in range(1, 11):
    db.ensure_player(G, p, f"p{p}")
sid = db.create_session(G, "rivals")
A, B = db.create_team(sid, NTF, 1), db.create_team(sid, TFP, 6)
NTF_IDS, TFP_IDS = [1, 2, 3, 4, 5], [6, 7, 8, 9, 10]
m1 = result(sid, A, B, NTF_IDS, TFP_IDS, 3, 1)                              # NTF win 3-1
m2 = result(sid, A, B, NTF_IDS, TFP_IDS, 2, 2, pens=True, a_won=False)      # TFP win on pens after 2-2

now = int(time.time())


def player(name, pos, rating, goals=0, assists=0, mom=0, cs=0):
    return {"playername": name, "pos": pos, "rating": f"{rating:.2f}", "goals": str(goals), "assists": str(assists),
            "mom": str(mom), "saves": "0", "cleansheetsany": str(cs), "secondsPlayed": "5400"}


def game(mid, ts, clubs, players):
    return {
        "matchId": mid, "timestamp": ts,
        "clubs": {cid: {"score": str(score), "details": {"name": name}} for cid, (name, score) in clubs.items()},
        "players": {cid: {pid: pl for pid, pl in ps.items()} for cid, ps in players.items()},
    }


g1 = game("E1", now - 900, {"338654": (NTF, 3), "103917": (TFP, 1)}, {
    "338654": {"P1": player("Alpha", "forward", 8.5, 2, 1, mom=1), "P2": player("Bravo", "defender", 7.0),
               "PG": player("Ghost", "forward", 9.9, 5), "PU": player("Unknown_1", "midfielder", 6.0)},
    "103917": {"P6": player("Foxy", "forward", 7.4, 1)},
})
g2 = game("E2", now - 300, {"338654": (NTF, 2), "103917": (TFP, 3)}, {     # EA adds the shootout goal
    "338654": {"P1": player("Alpha", "forward", 7.9, 1)},
    "103917": {"P6": player("Foxy", "forward", 8.0, 2, mom=1), "P7": player("Golf", "goalkeeper", 7.2, cs=0)},
})
g3 = game("E3", now - 600, {"338654": (NTF, 4), "555": ("Randoms FC", 0)}, {"338654": {"P1": player("Alpha", "forward", 9, 4)}})
g4 = game("E4", now - 700, {"338654": (NTF, 5), "103917": (TFP, 0)}, {"338654": {"P1": player("Alpha", "forward", 9, 5)}})
page = "Pretty print\n" + json.dumps([g1, g2, g3, g4])   # Chrome's JSON view puts this text in front

assert db.ea_set_link(G, 1, "alpha") is None
assert db.ea_set_link(G, 2, "Bravo") is None
assert db.ea_set_link(G, 6, "Foxy") is None
assert db.ea_set_link(G, 99, "Ghost") is None          # linked, but never on an NTF team
assert db.ea_set_link(G, 3, "ALPHA") == 1              # a name can't be claimed twice

s = ea_stats.import_games(G, page)
assert (s["received"], s["new"], s["matched"], s["waiting"]) == (4, 4, 2, 2), s
assert s["unlinked"] == ["Golf", "Unknown_1"], s["unlinked"]
assert s["not_on_team"] == [(99, "Ghost")], s
linked = {e["ea_match_id"]: e["ntf_match_id"] for e in db.ea_unmatched(G)}
assert set(linked) == {"E3", "E4"}                     # outside NTF / wrong score: never counted

boot = ea_stats.golden_boot(G)
assert [(r["discord_id"], r["goals"]) for r in boot] == [(1, 3), (6, 3)], boot   # Alpha ties Foxy on goals, wins on assists
assert all(r["discord_id"] != 99 for r in boot)        # Ghost's 5 goals don't count
summ = ea_stats.player_summary(G, 1)
assert summ == {"games": 2, "goals": 3, "assists": 1, "avg_rating": 8.2, "motm": 1, "clean_sheets": 0, "saves": 0}, summ

# sending the same page again changes nothing
s2 = ea_stats.import_games(G, page)
assert (s2["new"], s2["matched"]) == (0, 0) and ea_stats.golden_boot(G) == boot

# the link survives a gamertag change (EA's permanent id was learned)
assert next(l for l in db.ea_get_links(G) if l["discord_id"] == 1)["persona_id"] == "P1"
sid2 = db.create_session(G, "rivals")
A2, B2 = db.create_team(sid2, NTF, 1), db.create_team(sid2, TFP, 6)
result(sid2, A2, B2, NTF_IDS, TFP_IDS, 1, 0)
g5 = game("E5", int(time.time()) - 120, {"338654": (NTF, 1), "103917": (TFP, 0)},
          {"338654": {"P1": player("AlphaRenamed", "forward", 8.0, 1)}})
s3 = ea_stats.import_games(G, json.dumps([g5]))
assert s3["matched"] == 1 and ea_stats.player_summary(G, 1)["goals"] == 4

# a result reported for an earlier game arrives later: the waiting game is matched on the next send
sid3 = db.create_session(G, "rivals")
A3, B3 = db.create_team(sid3, NTF, 1), db.create_team(sid3, TFP, 6)
result(sid3, A3, B3, NTF_IDS, TFP_IDS, 5, 0)
s4 = ea_stats.import_games(G, json.dumps([g5]))
assert s4["matched"] == 1 and s4["waiting"] == 1, s4    # E4 (5-0) now matched; E3 (Randoms) still waiting
assert ea_stats.player_summary(G, 1)["goals"] == 9

# a test session (no recorded stats) is never matched
sid4 = db.create_session(G, "rivals")
A4, B4 = db.create_team(sid4, NTF, 1), db.create_team(sid4, TFP, 6)
result(sid4, A4, B4, NTF_IDS, TFP_IDS, 7, 6, stats=False)
g6 = game("E6", int(time.time()) - 60, {"338654": (NTF, 7), "103917": (TFP, 6)}, {"338654": {"P1": player("AlphaRenamed", "forward", 8, 7)}})
assert ea_stats.import_games(G, json.dumps([g6]))["matched"] == 0

# two EA games with the same clubs and score but only one NTF result: only one counts
sid5 = db.create_session(G, "rivals")
A5, B5 = db.create_team(sid5, NTF, 1), db.create_team(sid5, TFP, 6)
result(sid5, A5, B5, NTF_IDS, TFP_IDS, 2, 1)
twins = [game(f"E{n}", int(time.time()) - 30 * n, {"338654": (NTF, 2), "103917": (TFP, 1)},
              {"338654": {"P1": player("AlphaRenamed", "forward", 8, 2)}}) for n in (7, 8)]
before = ea_stats.player_summary(G, 1)["goals"]
assert ea_stats.import_games(G, json.dumps(twins))["matched"] == 1
assert ea_stats.player_summary(G, 1)["goals"] == before + 2

# not EA data
for bad in ("hello", "{}", "[1, 2]", "<html>Access Denied</html>"):
    try:
        ea_stats.import_games(G, bad)
        raise AssertionError(f"accepted {bad!r}")
    except ValueError:
        pass

# tier list: ratings are compared within each position
lines = []
def lines_for(pid, pos, ratings, result="win", ga=0):
    for r in ratings:
        lines.append({"discord_id": pid, "pos": pos, "rating": r, "goals": ga, "assists": 0, "mom": 0,
                      "clean_sheet": 0, "saves": 0, "result": result})
lines_for(10, "defender", [7.8] * 5)          # best defender
lines_for(11, "defender", [6.6] * 5)
lines_for(12, "forward", [8.0] * 5, ga=1)     # forwards rate higher overall...
lines_for(13, "forward", [8.6] * 5, ga=1)
lines_for(14, "forward", [8.3] * 5, ga=1)
lines_for(15, "midfielder", [7.0] * 2)        # too few games to rank
real = ea_stats.credited_lines
ea_stats.credited_lines = lambda g, s: {"credited": lines, "unlinked": [], "not_on_team": []}
tiers, short = ea_stats.tier_list(G)
ea_stats.credited_lines = real
order = [p["discord_id"] for t in "SABCD" for p in tiers[t]]
assert sorted(order) == [10, 11, 12, 13, 14] and short == [(15, 2)], (order, short)
assert order.index(10) < order.index(12), order   # ...but the best defender outranks an average forward
assert len(tiers["S"]) == 1 and tiers["S"][0]["discord_id"] == 10   # furthest above his position's average

# the bookmark
code = ea_stats.bookmarklet("https://discord.com/api/webhooks/1/abc", "338654", None, 4242)
assert code.startswith("javascript:") and "\n" not in code
assert "https://discord.com/api/webhooks/1/abc" in code and "clubIds=338654" in code and "common-gen5" in code
assert "<@4242>" in code
# several clubs (EA shows one per page): every club's page is in the bookmark, friendlies only
assert ea_stats.club_ids("338654, 103917 2528269,338654") == ["338654", "103917", "2528269"]
code3 = ea_stats.bookmarklet("https://discord.com/api/webhooks/1/abc", "338654,103917,2528269", None, 4242)
assert all(f"clubIds={c}" in code3 for c in ("338654", "103917", "2528269")) and "leagueMatch" not in code3
assert ea_stats.ea_url("338654,103917").endswith("clubIds=338654")
# the same game on two clubs' pages only counts once
dup = game("E9", int(time.time()) - 10, {"338654": (NTF, 9), "103917": (TFP, 9)}, {})
assert ea_stats.import_games(G, json.dumps([dup, dup]))["new"] == 1
print("EA STATS OK")
