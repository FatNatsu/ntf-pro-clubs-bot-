"""/club_stats card (18 Dec 2026): shows the club's EA division record (W-D-L,
goals, form), its EA stat leaders for bot games and division games, and hides
an NTF mode the club hasn't played instead of showing 0W - 0L."""
import sys, os, asyncio
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "cogs"))
src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "run_sessions.py")).read().rsplit("asyncio.run(league())", 1)[0]
exec(src)
import json, time
import cogs.stats_cog as S
import types
S.app_commands.Choice = lambda name, value: types.SimpleNamespace(name=name, value=value)   # the fake Choice keeps no value
import ea_stats

NTF = "No Troll Fifa"


def player(name, pos, rating, goals=0, assists=0, mom=0):
    return {"playername": name, "pos": pos, "rating": f"{rating:.2f}", "goals": str(goals), "assists": str(assists),
            "mom": str(mom), "saves": "0", "cleansheetsany": "0", "secondsPlayed": "5400"}


def league(mid, ts, us, them, players):
    return {"matchId": mid, "timestamp": ts, "matchType": "leagueMatch",
            "clubs": {"338654": {"details": {"name": NTF}, "goals": str(us)},
                      "999": {"details": {"name": "Some Other Club"}, "goals": str(them)}},
            "players": {"338654": players}}


async def main():
    g = fakes.Guild(7400)
    db.add_club(g.id, NTF)
    cog = S.StatsCog(fakes.Bot(g))
    it = fakes.Interaction(g, fakes.Member(g, 1))

    # nothing at all yet: the plain "no history" reply
    await cog.club_stats(it, NTF)
    assert "No match history" in it.last

    db.upsert_guild_config(g.id, ea_club_id="338654, 103917, 2528269")
    db.ea_set_link(g.id, 11, "Striker"); db.ea_set_link(g.id, 12, "Mid")
    now = int(time.time())
    games = [league("L1", now - 300, 3, 1, {"a": player("Striker", "forward", 8.4, goals=2, mom=1), "b": player("Mid", "midfielder", 7.0, assists=2)}),
             league("L2", now - 200, 1, 1, {"a": player("Striker", "forward", 6.5), "b": player("Mid", "midfielder", 7.6, goals=1)}),
             league("L3", now - 100, 0, 2, {"a": player("Striker", "forward", 6.0), "b": player("Mid", "midfielder", 6.4)})]
    ea_stats.import_games(g.id, json.dumps(games), "league")

    d = ea_stats.club_division(g.id, NTF)
    assert (d["wins"], d["draws"], d["losses"], d["goals_for"], d["goals_against"]) == (1, 1, 1, 4, 4), d
    assert d["form"] == ["L", "D", "W"], d                     # newest first
    lead = ea_stats.club_leaders(g.id, NTF, "division")
    assert lead["goals"] == {"discord_id": 11, "value": 2} and lead["assists"] == {"discord_id": 12, "value": 2}
    assert lead["motm"] == {"discord_id": 11, "value": 1} and lead["games"] == 3
    assert lead["rating"]["discord_id"] == 12                 # 7.0 avg beats 6.97
    assert ea_stats.club_leaders(g.id, NTF, "ntf") is None    # no bot games with stats

    # division-only club still gets a card; unplayed NTF modes are hidden
    it = fakes.Interaction(g, fakes.Member(g, 1))
    await cog.club_stats(it, NTF)
    e = it.embeds[-1]
    names = [f[0] for f in e.fields]
    assert not any("Rivals" in n or "League" in n and "Division" not in n for n in names), names
    div = dict(e.fields)["🏟️ Division (EA, vs other clubs)"]
    assert "1W - 1D - 1L" in div and "4 scored" in div and "🔴 ⚪ 🟢" in div, div
    stats = dict(e.fields)["📊 Player stats (EA, division)"]
    assert "Most goals: <@11> (2)" in stats and "Most assists: <@12> (2)" in stats, stats

    # another club's division game never lands on this card
    assert ea_stats.club_division(g.id, "The Fifth Pass") is None
    # a division-only club (never on the NTF club list) shows up in the club picker and gets a card
    sellers = [league("S1", now - 50, 2, 0, {"a": player("Striker", "forward", 7.9, goals=2)})]
    sellers[0]["clubs"] = {"2528269": {"details": {"name": "Sellers V2"}, "goals": "2"},
                           "999": {"details": {"name": "Some Other Club"}, "goals": "0"}}
    # EA sends the opponents' players too - they must not make the opponent "ours"
    sellers[0]["players"] = {"2528269": sellers[0]["players"]["338654"],
                             "999": {"z": player("Rival", "forward", 6.0)}}
    ea_stats.import_games(g.id, json.dumps(sellers), "league")
    assert "Sellers V2" not in db.list_clubs(g.id)
    picks = [c.value for c in await cog.club_name_autocomplete(fakes.Interaction(g, fakes.Member(g, 1)), "sell")]
    assert picks == ["Sellers V2"], picks
    every = [c.value for c in await cog.club_name_autocomplete(fakes.Interaction(g, fakes.Member(g, 1)), "")]
    assert "Some Other Club" not in every and "No Troll Fifa" in every and "Sellers V2" in every, every
    assert sorted(db.ea_own_club_names(g.id)) == ["No Troll Fifa", "Sellers V2"]
    it = fakes.Interaction(g, fakes.Member(g, 1))
    await cog.club_stats(it, "Sellers V2")
    assert "1W - 0D - 0L" in dict(it.embeds[-1].fields)["🏟️ Division (EA, vs other clubs)"]
    print("CLUB CARD OK")


asyncio.run(main())
