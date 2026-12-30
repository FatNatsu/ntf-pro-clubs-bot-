"""Run against an isolated database, including startup and duplicate EA delivery."""
import os
import sys
import tempfile
import types

sys.path.insert(0, sys.argv[1])
with tempfile.TemporaryDirectory() as tmp:
    sys.modules["config"] = types.SimpleNamespace(DB_PATH=os.path.join(tmp, "test.db"))
    sys.modules["mmr"] = types.ModuleType("mmr")
    import database as db
    import ea_stats as ea

    db.init_db()
    with db.get_conn() as c:
        c.execute("INSERT INTO sessions(id,guild_id,mode,season_number) VALUES(1,1,'league',3)")
        c.execute("INSERT INTO matches(id,session_id,team_a_id,team_b_id,round_no,status) VALUES(7,1,1,2,1,'reported')")
        c.execute("INSERT INTO match_participants(guild_id,match_id,session_id,player_id,team_id,club_name,result) VALUES(1,7,1,4,1,'A','win')")
        c.execute("INSERT INTO ea_links VALUES(1,4,'Keeper','44')")
        c.execute("INSERT INTO ea_matches(guild_id,ea_match_id,played_at,club_a,club_b,score_a,score_b,ntf_match_id) VALUES(1,'99',1,'A','B',2,0,7)")
        c.execute("INSERT INTO ea_player_stats(guild_id,ea_match_id,persona_id,ea_name,club_name,pos,saves) VALUES(1,'99','44','Keeper','A','goalkeeper',5)")

        c.execute("INSERT INTO teams(id,session_id,club_name) VALUES(1,1,'A'),(2,1,'B')")
        c.execute("UPDATE matches SET reported_at='2026-12-29 22:30:00', score_a=2, score_b=0")
    assert db.match_history(1)[0]["mid"] == 7
    assert not db.match_history(2)
    assert not db.match_history(1, 5)
    assert not db.match_history(2, 4)
    for query in ("#7", "2026-12-29", "2-0", "a"):
        choices = db.match_history(1, 4, add=True, search=query)
        assert db.match_label(choices[0]) == "#7 · 2026-12-29 22:30 · A 2–0 B"
    assert not db.match_history(1, 4, add=False)
    assert not db.match_history(1, 4, search="missing")

    def reject(guild, match, member, add):
        try:
            db.correct_keeper_credit(guild, match, member, 8, add)
        except ValueError:
            return
        raise AssertionError("Invalid change accepted")

    reject(2, 7, 4, True)
    reject(1, 8, 4, True)
    reject(1, 7, 5, True)
    db.correct_keeper_credit(1, 7, 4, 8, True)
    assert not db.match_history(1, 4, add=True)
    assert db.match_history(1, 4, add=False)[0]["mid"] == 7
    reject(1, 7, 4, True)
    assert ea.golden_glove(1, 3)[0]["clean_sheets"] == 1
    assert ea.player_summary(1, 4, 3)["clean_sheets"] == 1
    db.correct_keeper_credit(1, 7, 4, 8, False)
    reject(1, 7, 4, False)
    db.init_db()
    assert not db.ea_save_match(1, dict(match_id="99", played_at=1, club_a="A", club_b="B",
        score_a=2, score_b=0, players=[dict(persona_id="44", club_name="A", pos="goalkeeper", clean_sheet=1)]))
    assert not ea.golden_glove(1, 3)
    with db.get_conn() as c:
        assert c.execute("SELECT saves FROM ea_player_stats").fetchone()[0] == 5
        assert [tuple(r) for r in c.execute("SELECT admin_id,new_credit FROM keeper_corrections ORDER BY id")] == [(8,1),(8,0)]
