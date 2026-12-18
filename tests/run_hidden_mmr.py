"""Skill-based hidden MMR (18 Dec 2026): the balancing rating comes from
team-vs-team expected results, not copied from the ladder; a player who wins
half their games stays put however often they play; undo reverses it exactly;
and an admin can rebuild it from history (preview first, nothing changes
until Apply, visible MMR and records never touched)."""
import sys, os, tempfile, random
os.environ["PRO_CLUBS_DB_PATH"] = os.path.join(tempfile.mkdtemp(), "hid.db")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import config
import database as db
import mmr

P = lambda i, r, g=20: {"discord_id": i, "rating": r, "games": g}

# ---- the formula
c = mmr.hidden_changes([P(1, 600)], [P(2, 600)], True)
assert c == {1: 12, 2: -12}, c                                          # even teams: +-12
c = mmr.hidden_changes([P(1, 650)], [P(2, 550)], True)
assert c == {1: 9, 2: -9}, c                                            # favourite wins: small
c = mmr.hidden_changes([P(1, 650)], [P(2, 550)], False)
assert c == {1: -15, 2: 15}, c                                          # upset: big
c = mmr.hidden_changes([P(1, 600, 3)], [P(2, 600, 3)], True)
assert c == {1: 20, 2: -20}, c                                          # new players move faster
c = mmr.hidden_changes([P(1, 2000)], [P(2, 100)], True)
assert c == {1: 1, 2: -1}, c                                            # a result always moves at least 1
c = mmr.hidden_changes([P(1, 100)], [P(2, 2000)], True)
assert c[1] <= config.HIDDEN_K and c[2] >= -config.HIDDEN_K             # never more than K once established
c = mmr.hidden_changes([P(1, 700), P(2, 500)], [P(3, 600), P(4, 600)], True)
assert c[1] == c[2] == 12, c                                            # team averages, not individuals

# ---- the Founder's example: volume no longer beats skill
rng = random.Random(7)
games = []
for n in range(40):   # A: average, 50% wins, plays a lot - always vs evenly rated opponents
    games.append({"mode": "rivals", "team_a": [1], "team_b": [100 + n], "a_won": n % 2 == 0})
for n in range(10):   # B: good, 7 wins in 10
    games.append({"mode": "rivals", "team_a": [2], "team_b": [200 + n], "a_won": n < 7})
state = mmr.replay_hidden(games)
a, b = state[(1, "rivals")][0], state[(2, "rivals")][0]
assert abs(a - 500) <= 25 and b > a, (a, b)
assert state[(1, "rivals")][1] == 40 and state[(2, "rivals")][1] == 10
old_a = 20 * 28 - 20 * 18; old_b = 7 * 28 - 3 * 18
assert old_a > old_b                                                    # what the old copy-the-ladder rule did

# ---- recording a result: hidden is skill-based, visible stays as given, undo is exact
db.init_db(); G = 4242
for p in range(1, 9):
    db.ensure_player(G, p, f"p{p}")
for p in (1, 2): db.set_hidden_mmr(G, p, "rivals", 700)
for p in (3, 4): db.set_hidden_mmr(G, p, "rivals", 500)
with db.get_conn() as conn:
    conn.execute("UPDATE player_mode_stats SET hidden_games=20 WHERE guild_id=?", (G,))
sid = db.create_session(G, "rivals")
A, B = db.create_team(sid, "Red", 1), db.create_team(sid, "Blue", 3)
db.create_matches(sid, [[(A, B)]])
m = [x for x in db.get_matches_for_session(sid) if x["status"] == "pending"][-1]
ok = db.record_match_result(m["id"], B, 1, 2, False, guild_id=G, session_id=sid, mode="rivals", team_a_id=A, team_b_id=B,
                            team_a_player_ids=[1, 2], team_b_player_ids=[3, 4], club_a="Red", club_b="Blue", a_won=False,
                            new_mmr={1: 480, 2: 480, 3: 528, 4: 528}, mmr_deltas={1: -20, 2: -20, 3: 28, 4: 28})
assert ok
s1, s3 = db.get_player_mode_stats(G, 1, "rivals"), db.get_player_mode_stats(G, 3, "rivals")
assert (s1["mmr"], s3["mmr"]) == (480, 528)                              # the ladder is unchanged by this
assert s1["hidden_mmr"] == 700 - 18 and s3["hidden_mmr"] == 500 + 18, (s1, s3)   # 200 gap upset: 24 x 0.76 = 18
assert s1["hidden_games"] == 21 and s1["wins"] == 0 and s1["losses"] == 1
with db.get_conn() as conn:
    hd = dict(conn.execute("SELECT player_id, hidden_delta FROM match_participants WHERE match_id=?", (m["id"],)).fetchall())
assert hd == {1: -18, 2: -18, 3: 18, 4: 18}, hd
db.undo_match_result(m["id"])
s1, s3 = db.get_player_mode_stats(G, 1, "rivals"), db.get_player_mode_stats(G, 3, "rivals")
assert (s1["hidden_mmr"], s1["hidden_games"], s3["hidden_mmr"], s3["hidden_games"]) == (700, 20, 500, 20), (s1, s3)

# re-report it, plus a test session game that must never count
m = [x for x in db.get_matches_for_session(sid) if x["status"] == "pending"][-1]
assert db.record_match_result(m["id"], A, 3, 0, False, guild_id=G, session_id=sid, mode="rivals", team_a_id=A, team_b_id=B,
                              team_a_player_ids=[1, 2], team_b_player_ids=[3, 4], club_a="Red", club_b="Blue", a_won=True,
                              new_mmr={1: 528, 2: 528, 3: 480, 4: 480}, mmr_deltas={1: 28, 2: 28, 3: -20, 4: -20})
tsid = db.create_session(G, "rivals")
TA, TB = db.create_team(tsid, "Red", 5), db.create_team(tsid, "Blue", 6)
db.create_matches(tsid, [[(TA, TB)]])
tm = [x for x in db.get_matches_for_session(tsid) if x["status"] == "pending"][-1]
assert db.record_match_result(tm["id"], TA, 9, 0, False, guild_id=G, session_id=tsid, mode="rivals", team_a_id=TA, team_b_id=TB,
                              team_a_player_ids=[5], team_b_player_ids=[6], club_a="Red", club_b="Blue", a_won=True,
                              new_mmr={5: 600, 6: 400}, record_stats=False)

# ---- rebuild from history: preview changes nothing, apply writes hidden only
hist = db.hidden_history(G)
assert len(hist) == 1 and hist[0]["team_a"] == [1, 2] and hist[0]["a_won"] is True, hist   # test session left out
before = {p: dict(db.get_player_mode_stats(G, p, "rivals")) for p in (1, 2, 3, 4)}
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tests"))
import fakes
fakes.install()
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "cogs"))
import cogs.admin_cog as AC
values, embeds = AC.hidden_rebuild_preview(G)
# replayed from 500 as new players (K 40), the one real game is even: +-20. Now: 700 + 6 (favourite won) = 706
assert embeds and "<@1> 706 → **520** (-186) · 1 games" in embeds[0].description, embeds[0].description
assert {p: dict(db.get_player_mode_stats(G, p, "rivals")) for p in (1, 2, 3, 4)} == before   # preview changed nothing
db.apply_hidden_rebuild(G, values)
after = {p: db.get_player_mode_stats(G, p, "rivals") for p in (1, 2, 3, 4)}
assert after[1]["hidden_mmr"] == 520 and after[3]["hidden_mmr"] == 480 and after[1]["hidden_games"] == 1, after
for p in (1, 2, 3, 4):
    assert (after[p]["mmr"], after[p]["wins"], after[p]["losses"]) == (before[p]["mmr"], before[p]["wins"], before[p]["losses"])
assert db.get_player_mode_stats(G, 5, "rivals")["hidden_games"] == 0       # test-session player untouched
print("HIDDEN MMR OK")
