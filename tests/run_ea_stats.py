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
assert {k: summ[k] for k in ("games", "goals", "assists", "avg_rating", "motm", "clean_sheets", "saves")} == \
    {"games": 2, "goals": 3, "assists": 1, "avg_rating": 8.2, "motm": 1, "clean_sheets": 0, "saves": 0}, summ
assert summ["ps_games"] == 2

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

# tier list: average Performance Score (pulled towards 0 for few games) 70%, win rate 30%
lines = []
def lines_for(pid, scores, wins):
    for i, ps in enumerate(scores):
        lines.append({"discord_id": pid, "pos": "midfielder", "rating": 7.0, "goals": 0, "assists": 0, "mom": 0,
                      "clean_sheet": 0, "saves": 0, "result": "win" if i < wins else "loss", "ps": ps})
lines_for(10, [1.2] * 5, 3)            # lucky start: +1.2 over 5 games -> counts as +0.6
lines_for(11, [0.8] * 20, 12)          # steady: +0.8 over 20 -> +0.64
lines_for(12, [0.5] * 40, 24)          # regular: +0.5 over 40 -> +0.44
lines_for(13, [-0.6] * 10, 6)
lines_for(14, [0.0] * 8, 4)
lines_for(15, [2.0] * 2, 2)            # too few games to rank
real = ea_stats.credited_lines
ea_stats.credited_lines = lambda g, s: {"credited": lines, "unlinked": [], "not_on_team": []}
tiers, short = ea_stats.tier_list(G)
ea_stats.credited_lines = real
order = [p["discord_id"] for t in "SABCD" for p in tiers[t]]
assert order[:3] == [11, 10, 12], order               # steady edges the lucky start
assert short == [(15, 2)] and tiers["S"][0]["avg_ps"] == 0.8

# Performance Score: rating vs the position's normal, then vs teammates in that game
rows = []
def row(mid, pid, club, pos, rating, secs=5400):
    rows.append({"ea_match_id": mid, "persona_id": pid, "club_name": club, "pos": pos, "rating": rating, "seconds": secs})
for n in range(5):                      # history so each position has a normal: FWD 8.0, DEF 6.8, MID 7.4, GK 6.6
    for pos, r in (("forward", 8.0), ("defender", 6.8), ("midfielder", 7.4), ("goalkeeper", 6.6)):
        row(f"H{n}", f"{pos}{n}", "X", pos, r)
row("G", "st", "NTF", "forward", 8.9); row("G", "df", "NTF", "defender", 7.6)
row("G", "md", "NTF", "midfielder", 6.9); row("G", "gk", "NTF", "goalkeeper", 6.5)
row("G", "sub", "NTF", "forward", 3.0, secs=600)          # under half the game: no score, not in the team average
ps = ea_stats.performance_scores(rows)
assert ("G", "sub") not in ps
got = {k[1]: v for k, v in ps.items() if k[0] == "G"}
assert got["st"] > 0.4 and got["df"] > 0.4 and got["md"] < -0.5 and got["gk"] < 0, got   # defender rewarded like the striker
assert abs(sum(got.values())) < 0.02                       # a team's scores balance out

# MMR top-up: PS x 4, capped at a quarter of a win at that rank
assert ea_stats.top_up(0.8, 500) == 3 and ea_stats.top_up(-0.6, 500) == -2
assert ea_stats.top_up(5, 500) == 7 and ea_stats.top_up(-5, 500) == -7       # D: win 28 -> cap 7
assert ea_stats.top_up(5, 1600) == 3                                           # S+: win 10 -> cap 3

# the bookmark
code = ea_stats.bookmarklet("https://discord.com/api/webhooks/1/abc", "338654", None, 4242)
assert code.startswith("javascript:") and "\n" not in code
assert "https://discord.com/api/webhooks/1/abc" in code and "clubIds=338654" in code and "common-gen5" in code
assert "<@4242>" in code
# several clubs (EA shows one per page): every club's page is in the bookmark, friendlies only
assert ea_stats.club_ids("338654, 103917 2528269,338654") == ["338654", "103917", "2528269"]
code3 = ea_stats.bookmarklet("https://discord.com/api/webhooks/1/abc", "338654,103917,2528269", None, 4242)
assert all(f"clubIds={c}" in code3 for c in ("338654", "103917", "2528269"))
assert code3.count("matchType=friendlyMatch") == 3 and code3.count("matchType=leagueMatch") == 3 and code3.count("matchType=playoffMatch") == 3
assert ea_stats.ea_url("338654,103917").endswith("clubIds=338654")
# the same game on two clubs' pages only counts once
dup = game("E9", int(time.time()) - 10, {"338654": (NTF, 9), "103917": (TFP, 9)}, {})
assert ea_stats.import_games(G, json.dumps([dup, dup]))["new"] == 1

# ---- practice mode: scores recorded and reported, MMR untouched
perf = db.ea_performance_rows(G)
assert perf and all(r["applied"] == 0 for r in perf), perf
before = db.get_player_mode_stats(G, 1, "rivals")["mmr"]
sid6 = db.create_session(G, "rivals")
A6, B6 = db.create_team(sid6, NTF, 1), db.create_team(sid6, TFP, 6)
result(sid6, A6, B6, NTF_IDS, TFP_IDS, 3, 0)
g10 = game("E10", int(time.time()) - 20, {"338654": (NTF, 3), "103917": (TFP, 0)}, {
    "338654": {"P1": player("AlphaRenamed", "forward", 9.5, 3), "P2": player("Bravo", "defender", 6.0)},
    "103917": {"P6": player("Foxy", "forward", 6.5)}})
s5 = ea_stats.import_games(G, json.dumps([g10]))
assert s5["matched"] == 1 and s5["performance"] and s5["performance"][0]["applied"] is False, s5
assert db.get_player_mode_stats(G, 1, "rivals")["mmr"] == before                    # nothing applied

# ---- switched on: top-up applied to visible and hidden MMR, once
db.upsert_guild_config(G, perf_mmr_on=1)
sid7 = db.create_session(G, "rivals")
A7, B7 = db.create_team(sid7, NTF, 1), db.create_team(sid7, TFP, 6)
result(sid7, A7, B7, NTF_IDS, TFP_IDS, 4, 0)
v_before = {p: db.get_player_mode_stats(G, p, "rivals") for p in (1, 2)}
h_before = {p: db.balance_rating(G, p, "rivals") for p in (1, 2)}
g11 = game("E11", int(time.time()) - 15, {"338654": (NTF, 4), "103917": (TFP, 0)}, {
    "338654": {"P1": player("AlphaRenamed", "forward", 9.8, 4), "P2": player("Bravo", "defender", 5.5)},
    "103917": {"P6": player("Foxy", "forward", 6.0)}})
s6 = ea_stats.import_games(G, json.dumps([g11]))
entries = {d: delta for d, ps, delta in s6["performance"][0]["entries"]}
assert s6["performance"][0]["applied"] is True and entries[1] > 0 and entries[2] < 0, s6
for p in (1, 2):
    assert db.get_player_mode_stats(G, p, "rivals")["mmr"] == v_before[p]["mmr"] + entries[p]
    assert db.balance_rating(G, p, "rivals") == h_before[p] + entries[p]
again = ea_stats.import_games(G, json.dumps([g11]))
assert again["performance"] == [] and db.get_player_mode_stats(G, 1, "rivals")["mmr"] == v_before[1]["mmr"] + entries[1]
assert all(abs(e) <= 7 for e in entries.values())
# the database itself refuses to score (and move MMR for) the same player in the same game twice
m_before = db.get_player_mode_stats(G, 1, "rivals")["mmr"]
assert db.ea_record_performance(G, 424242, "rivals", [(1, 1.0, 4)], True) == [(1, 1.0, 4)]
assert db.ea_record_performance(G, 424242, "rivals", [(1, 1.0, 4)], True) == []
assert db.get_player_mode_stats(G, 1, "rivals")["mmr"] == m_before + 4
db.upsert_guild_config(G, perf_mmr_on=0)

# ---- division games: credited by link, W/D/L, only from this season, never matched to NTF
db.upsert_guild_config(G, season_started_at="2026-12-01 00:00:00")
dl = game("L1", int(time.time()) - 100, {"338654": (NTF, 2), "777": ("Some Club", 2)}, {
    "338654": {"P1": player("AlphaRenamed", "forward", 7.5, 2, 0), "PX": player("Nobody", "defender", 7)}})
dl["_ntf_kind"] = "league"
dp = game("L2", int(time.time()) - 90, {"103917": (TFP, 3), "888": ("Other FC", 1)}, {
    "103917": {"P6": player("Foxy", "forward", 8.1, 3, 1, mom=1)}})
dp["_ntf_kind"] = "playoff"
old = game("L0", 1700000000, {"338654": (NTF, 9), "999": ("Long Ago", 0)}, {"338654": {"P1": player("AlphaRenamed", "forward", 9, 9)}})
old["_ntf_kind"] = "league"
s7 = ea_stats.import_games(G, json.dumps([dl, dp, old]))
assert s7["division_new"] == 3 and s7["matched"] == 0 and s7["waiting"] == s6["waiting"], s7
d1 = ea_stats.division_summary(G, 1)
assert d1 == {"games": 1, "wins": 0, "draws": 1, "losses": 0, "goals": 2, "assists": 0, "avg_rating": 7.5, "motm": 0}, d1
assert ea_stats.division_summary(G, 6)["wins"] == 1
assert [r["discord_id"] for r in ea_stats.golden_boot(G, kind="division")] == [6, 1]
ntf_goals_before = ea_stats.player_summary(G, 1)["goals"]
assert ea_stats.player_summary(G, 1)["goals"] == ntf_goals_before   # division goals never mix into NTF stats

# ---- links: admin override moves a claimed name; overview flags a wrong link
assert db.ea_set_link(G, 50, "Ghost") == 99
assert db.ea_set_link(G, 50, "Ghost", force=True) is None
assert {l["discord_id"] for l in db.ea_get_links(G) if l["ea_name"] == "Ghost"} == {50}
over = {l["discord_id"]: l["flags"] for l in ea_stats.links_overview(G)}
assert over[50] >= 1 and 99 not in over, over      # "Ghost" keeps turning up in games 50 didn't play

# ---- /ea_unmatched explains each unmatched friendly
sid9 = db.create_session(G, "rivals")
A9, B9 = db.create_team(sid9, NTF, 1), db.create_team(sid9, TFP, 6)
result(sid9, A9, B9, NTF_IDS, TFP_IDS, 3, 1)           # NTF result 3-1...
wrong = game("W1", int(time.time()) - 5, {"338654": (NTF, 3), "103917": (TFP, 2)}, {})   # ...EA says 3-2
ea_stats.import_games(G, json.dumps([wrong]))
why = {r["game"]["ea_match_id"]: r["reason"] for r in ea_stats.explain_unmatched(G, limit=50)}
assert "but in EA it was No Troll Fifa vs Randoms FC" in why["E3"], why["E3"]
assert why["W1"].startswith("different score: NTF has"), why["W1"]

# ---- Playmaker: most assists; ties on goals; division option
pm = ea_stats.playmaker(G)
assert pm and all(r["assists"] > 0 for r in pm)
assert [r["assists"] for r in pm] == sorted((r["assists"] for r in pm), reverse=True)
assert [r["discord_id"] for r in ea_stats.playmaker(G, kind="division")] == [6]       # Foxy's playoff assist
real = ea_stats.credited_lines
tie = [{"discord_id": 1, "goals": 0, "assists": 2}, {"discord_id": 2, "goals": 3, "assists": 2}, {"discord_id": 3, "goals": 9, "assists": 0}]
ea_stats.credited_lines = lambda g, s: {"credited": tie, "unlinked": [], "not_on_team": []}
try:
    assert [r["discord_id"] for r in ea_stats.playmaker(G)] == [2, 1]   # tie on assists -> more goals first; 0 assists left out
    assert [r["discord_id"] for r in ea_stats.golden_boot(G)] == [3, 2]  # golden boot unchanged
finally:
    ea_stats.credited_lines = real

# ---- Golden Glove: clean sheets in goal only; ties on saves
gl = [{"discord_id": 1, "pos": "goalkeeper", "clean_sheet": 1, "saves": 3}, {"discord_id": 1, "pos": "goalkeeper", "clean_sheet": 0, "saves": 5},
      {"discord_id": 2, "pos": "goalkeeper", "clean_sheet": 1, "saves": 9},
      {"discord_id": 3, "pos": "defender", "clean_sheet": 1, "saves": 0}, {"discord_id": 3, "pos": "defender", "clean_sheet": 1, "saves": 0},
      {"discord_id": 4, "pos": "goalkeeper", "clean_sheet": 0, "saves": 20}]
ea_stats.credited_lines = lambda g, s: {"credited": gl, "unlinked": [], "not_on_team": []}
try:
    board = ea_stats.golden_glove(G)
    assert [(r["discord_id"], r["clean_sheets"], r["saves"]) for r in board] == [(2, 1, 9), (1, 1, 8)], board
    # a defender's clean sheets and a keeper with none don't make the Golden Glove
finally:
    ea_stats.credited_lines = real

# ---- tackles are read from EA; Golden Wall (defenders) and Golden Ball (MOTM)
tg = game("T1", int(time.time()) - 3, {"338654": (NTF, 0), "555": ("Elsewhere", 0)}, {
    "338654": {"PT": dict(player("Tank", "defender", 7.2), tacklesmade="6", tackleattempts="8")}})
assert ea_stats.parse(json.dumps([tg]))[0]["players"][0]["tackles"] == 6
wl = [{"discord_id": 1, "pos": "defender", "tackles": 5, "tackle_attempts": 10, "mom": 0, "rating": 7.0},
      {"discord_id": 2, "pos": "defender", "tackles": 5, "tackle_attempts": 6, "mom": 1, "rating": 8.0},
      {"discord_id": 3, "pos": "midfielder", "tackles": 12, "tackle_attempts": 12, "mom": 1, "rating": 9.0},
      {"discord_id": 3, "pos": "midfielder", "tackles": 0, "tackle_attempts": 0, "mom": 1, "rating": 7.0},
      {"discord_id": 4, "pos": "forward", "tackles": 0, "tackle_attempts": 0, "mom": 1, "rating": 9.5}]
ea_stats.credited_lines = lambda g, s: {"credited": wl, "unlinked": [], "not_on_team": []}
try:
    wall = ea_stats.golden_wall(G)
    assert [(r["discord_id"], r["success"]) for r in wall] == [(2, 83), (1, 50)], wall    # tie on 5 -> better success; midfielder out
    ball = ea_stats.golden_ball(G)
    assert [r["discord_id"] for r in ball] == [3, 4, 2], ball                              # 2 MOTM first; then 1 each by rating
finally:
    ea_stats.credited_lines = real
print("EA STATS OK")
