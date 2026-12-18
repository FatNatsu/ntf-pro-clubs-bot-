"""/stats card (18 Dec 2026): Premier League style season stats from EA -
season totals for percentages, per-game numbers over full-game equivalents
(subs aren't punished), sections only when they apply, older games without
passes/shots left out of those stats instead of counted as 0."""
import sys, os, asyncio, json, time
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "cogs"))
src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "run_sessions.py")).read().rsplit("asyncio.run(league())", 1)[0]
exec(src)
import cogs.stats_cog as S
import ea_stats


def pl(name, pos, rating, secs=5400, **kw):
    d = {"playername": name, "pos": pos, "rating": f"{rating:.2f}", "goals": "0", "assists": "0", "mom": "0", "saves": "0",
         "cleansheetsany": "0", "secondsPlayed": str(secs), "tacklesmade": "0", "tackleattempts": "0",
         "passesmade": "0", "passattempts": "0", "shots": "0", "redcards": "0", "goalsconceded": "0"}
    d.update({k: str(v) for k, v in kw.items()})
    return d


def game(mid, ts, us, them, players):
    return {"matchId": mid, "timestamp": ts, "matchType": "leagueMatch",
            "clubs": {"338654": {"details": {"name": "No Troll Fifa"}, "goals": str(us)},
                      "999": {"details": {"name": "Other"}, "goals": str(them)}},
            "players": {"338654": players, "999": {"o": pl("Opp", "forward", 6.0)}}}


async def main():
    g = fakes.Guild(7500)
    db.upsert_guild_config(g.id, ea_club_id="338654")
    db.ea_set_link(g.id, 21, "Hanad"); db.ea_set_link(g.id, 22, "Keeper")
    now = int(time.time())
    ea_stats.import_games(g.id, json.dumps([
        game("D1", now - 300, 2, 1, {"a": pl("Hanad", "midfielder", 7.5, goals=1, assists=1, shots=4, passesmade=20, passattempts=25,
                                             tacklesmade=2, tackleattempts=4, mom=1),
                                     "k": pl("Keeper", "goalkeeper", 7.0, saves=5, goalsconceded=1)}),
        game("D2", now - 200, 0, 0, {"a": pl("Hanad", "midfielder", 6.5, shots=2, passesmade=15, passattempts=25, redcards=1),
                                     "k": pl("Keeper", "goalkeeper", 8.0, saves=3, cleansheetsany=1, goalsconceded=0)}),
        # a 30-minute sub appearance: counts as a third of a game for per-game numbers
        game("D3", now - 100, 1, 3, {"a": pl("Hanad", "forward", 6.0, secs=1800, goals=1, shots=1, passesmade=5, passattempts=5),
                                     "k": pl("Keeper", "goalkeeper", 5.5, goalsconceded=3)}),
    ]), "league")
    # an older game received before passes/shots were saved: NULLs, must be left out of those stats
    with db.get_conn() as conn:
        conn.execute("INSERT INTO ea_matches (guild_id, ea_match_id, played_at, club_a, score_a, club_b, score_b, kind, season_number) "
                     "VALUES (?, 'OLD', ?, 'No Troll Fifa', 1, 'Other', 0, 'league', ?)", (g.id, now - 900, db.current_season(g.id)))
        conn.execute("INSERT INTO ea_player_stats (guild_id, ea_match_id, persona_id, ea_name, club_name, pos, rating, goals, assists, mom, "
                     "saves, clean_sheet, seconds, tackles, tackle_attempts) VALUES (?, 'OLD', 'x', 'Hanad', 'No Troll Fifa', 'midfielder', "
                     "7.0, 1, 0, 0, 0, 0, 5400, 0, 0)", (g.id,))

    c = ea_stats.player_card(g.id, 21, "division")
    assert (c["games"], c["wins"], c["draws"], c["losses"]) == (4, 2, 1, 1), c
    assert c["position"] == "Midfielder" and c["goals"] == 3 and c["assists"] == 1 and c["ga"] == 4 and c["motm"] == 1
    assert c["shots"] == 7 and c["shot_games"] == 3 and c["conversion"] == 29, c           # 2 goals in tracked games / 7 shots
    assert (c["passes"], c["pass_attempts"], c["pass_pct"]) == (40, 55, 73), c             # totals, not an average of 80/60/100
    assert c["passes_pg"] == round(40 / (1 + 1 + 1 / 3), 2), c                              # the sub counts as a third of a game
    assert c["goals_pg"] == round(3 / (3 + 1 / 3), 2), c
    assert (c["tackles"], c["tackle_attempts"], c["tackle_pct"]) == (2, 4, 50) and c["red_cards"] == 1
    assert c["gk_games"] == 0

    k = ea_stats.player_card(g.id, 22, "division")
    assert (k["gk_games"], k["saves"], k["clean_sheets"], k["conceded_pg"]) == (3, 8, 1, round(4 / 3, 2)), k
    assert ea_stats.player_card(g.id, 21, "ntf") is None

    e = S.build_stats_card(g.id, fakes.Member(g, 21), "division")
    f = dict(e.fields)
    assert "**73% completion**" in f["🎯 Passing"] and "**50% success**" in f["🛡️ Defending"], f
    assert "7 shots · 29% scored" in f["⚽ Attacking"] and "🧤 Goalkeeping" not in f and "1 red card" in f["🟥 Discipline"], f
    assert "2W 1D 1L" in f["🗓️ Appearances"] and "only from games sent after" in str(e.footer), (f, e.footer)
    kf = dict(S.build_stats_card(g.id, fakes.Member(g, 22), "division").fields)
    assert "8 saves · 1 clean sheets · 3 games in goal" in kf["🧤 Goalkeeping"], kf
    assert "Not linked yet" in S.build_stats_card(g.id, fakes.Member(g, 99), "ntf").description
    assert "No NTF games" in S.build_stats_card(g.id, fakes.Member(g, 21), "ntf").description

    style = ea_stats.club_style(g.id, "No Troll Fifa", "division")
    assert style == {"pass_pct": 73, "tackle_pct": 50, "shots_pg": round(7 / 3, 1), "games": 3}, style
    print("STATS CARD OK")


asyncio.run(main())
