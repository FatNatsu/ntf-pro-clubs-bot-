"""Force Start with a number that doesn't split evenly: everyone gets a team
(sizes differ by at most one), nobody starts on the Bench."""
import sys, os, asyncio
sys.argv = sys.argv[:2]
src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "run_sessions.py")).read().rsplit("asyncio.run(league())", 1)[0]
exec(src)
import team_balance


def draft(n, num_teams, cap, na=0, girls=0):
    players = [{"discord_id": i, "mmr": 400 + 7 * i, "is_captain": False,
                "is_na": i < na, "is_girl": na <= i < na + girls} for i in range(n)]
    built = team_balance.build_teams(players, num_teams, initial_team_size=max(1, n // num_teams), max_team_size=cap)
    sizes = sorted(len(t["members"]) for t in built)
    seated = [m["discord_id"] for t in built for m in t["members"]]
    assert len(built) == num_teams, (n, num_teams, len(built))
    assert not any(t["bench"] for t in built), f"{n} players: someone started on the Bench"
    assert sorted(seated) == list(range(n)), f"{n} players: not everyone was seated exactly once"
    assert sizes[-1] - sizes[0] <= 1 and sizes[-1] <= cap, (n, sizes)
    return sizes


async def main():
    # ---- the draft itself, every count a queue can hold
    lg, rv = config.MODE_RULES["league"], config.MODE_RULES["rivals"]
    for n in range(lg["force_start"], config.QUEUE_CAP["league"] + 1):
        draft(n, 4, lg["cap"])
    for n in range(rv["force_start"], config.QUEUE_CAP["rivals"] + 1):
        draft(n, 2, rv["cap"])
    assert draft(14, 4, 7) == [3, 3, 4, 4] and draft(7, 2, 11) == [3, 4] and draft(24, 4, 7) == [6, 6, 6, 6]
    # more NA players (or girls) ready than two teams hold: still nobody benched, no team left short
    assert draft(12, 4, 7, na=7) == [3, 3, 3, 3]
    assert draft(16, 4, 7, na=9) == [4, 4, 4, 4]
    assert draft(13, 4, 7, na=7) == [3, 3, 3, 4]
    assert draft(14, 4, 7, na=3, girls=7) == [3, 3, 4, 4]
    # the hard cap still holds: only past it does anyone wait on the Bench
    over = team_balance.build_teams(
        [{"discord_id": i, "mmr": 500, "is_captain": False, "is_na": False, "is_girl": False} for i in range(30)],
        4, initial_team_size=7, max_team_size=7)
    assert [len(t["members"]) for t in over] == [7, 7, 7, 7] and sum(len(t["bench"]) for t in over) == 2

    # ---- a real League force start with 14: 4, 4, 3, 3, nobody on the Bench
    g, cog, sid, st, x = await make("league", 14, 71)
    sizes = sorted(len(t["on_field"]) for t in st["teams"].values())
    assert sizes == [3, 3, 4, 4], sizes
    on_teams = set().union(*(t["on_field"] for t in st["teams"].values()))
    assert on_teams == set(range(101, 115))
    bench = g.get_channel(st["bench_channel_id"])
    assert not bench.members, [m.id for m in bench.members]
    for t in st["teams"].values():                                   # everyone is in their own team's call
        for pid in t["on_field"]:
            assert g.get_member(pid).voice.channel.id == t["voice_channel_id"]
    assert not any("🪑" in (m.content or "") for m in x["announce"].messages), "a Bench line was posted at the start"
    assert not st["bench_hidden"]                                    # teams aren't full, so late arrivals can still use the Bench

    # ---- a Rivals force start with 7: 4 v 3
    g, cog, sid, st, x = await make("rivals", 7, 72)
    assert sorted(len(t["on_field"]) for t in st["teams"].values()) == [3, 4]
    assert not g.get_channel(st["bench_channel_id"]).members
    print("FORCE START OK")


asyncio.run(main())
