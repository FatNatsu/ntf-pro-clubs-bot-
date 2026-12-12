"""12 Dec 2026: the Bench is always open to everyone (console Discord shows
neither hidden nor locked channels), and a player already seated on a team is never offered as a
sub - even if someone with Move Members drags them into the Bench."""
import sys, os, asyncio
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import run_sessions as R  # reuses its fake guild, session set-up and helpers


async def main():
    # ---- League force start, 16 players: 4 a side, teams have room
    g, cog, sid, st, x = await R.make("league", 16, 51)
    bench = g.get_channel(st["bench_channel_id"])
    assert bench.overwrites["everyone"].k == {"view_channel": True, "connect": True}, bench.overwrites["everyone"].k
    teams = list(st["teams"])
    a, b = teams[0], teams[1]
    # a regular player from team B gets dragged into the Bench
    dragged = next(p for p in st["teams"][b]["on_field"] if p != st["teams"][b]["captain_id"])
    await R.join_bench(g, cog, st, dragged)
    assert dragged not in [m.id for m in cog._sub_candidates(st, g, a)], "seated player offered as a sub"
    pick, _pool, _forced = cog._pick_sub(st, g, a)
    assert pick is None, "team A could pull team B's player"
    # a genuine late arrival in the Bench is still offered
    await R.join_bench(g, cog, st, 201)
    assert [m.id for m in cog._sub_candidates(st, g, a)] == [201], cog._sub_candidates(st, g, a)
    assert dragged in st["teams"][b]["on_field"]
    print("NO POACH OK")

    # ---- Rivals full pop, 22: every team full, the Bench is still open to everyone
    g, cog, sid, st, x = await R.make("rivals", 22, 52)
    bench = g.get_channel(st["bench_channel_id"])
    assert not st["bench_hidden"] and bench.overwrites["everyone"].k == {"view_channel": True, "connect": True}
    # a late arrival waits there with every team full, then gets pulled when a spot opens
    await R.join_bench(g, cog, st, 201)
    t = list(st["teams"])[0]
    assert cog._pick_sub(st, g, t)[0] is not None and cog._pick_sub(st, g, t)[0].id == 201
    # a bench left locked by the old version is re-opened on the next roster sync
    st["bench_hidden"] = True
    await cog._sync_bench_visibility(g, st)
    assert not st["bench_hidden"] and bench.overwrites["everyone"].k == {"view_channel": True, "connect": True}
    print("BENCH ALWAYS OPEN OK")

    # ---- admins with Manage Server can see the captains' panel channels
    import voice_utils
    from fakes import Guild, Role
    g = Guild(53)
    mods, owner, bots, plain = (Role("Mods", manage_guild=True), Role("Owner", administrator=True, manage_guild=True),
                                Role("SomeBot", manage_guild=True, managed=True), Role("Players"))
    g.roles = [mods, owner, bots, plain]
    ch = await voice_utils.create_private_text_channel(g, None, "match-1-captains", member_ids=[])
    assert ch.overwrites[mods].k == {"view_channel": True, "send_messages": True}
    assert owner not in ch.overwrites and bots not in ch.overwrites and plain not in ch.overwrites
    assert ch.overwrites["everyone"].k["view_channel"] is False
    print("ADMINS SEE CAPTAINS PANEL OK")

    # ---- Manage Server admins get captain-level voice mobility on every call and the Bench
    for make_vc in (
        lambda: voice_utils.create_team_voice_channel(g, None, "Club", [], [], 7),
        lambda: voice_utils.create_bench_channel(g, None, []),
    ):
        vc = await make_vc()
        assert vc.overwrites[mods].k == {"view_channel": True, "connect": True, "move_members": True}
        assert owner not in vc.overwrites and bots not in vc.overwrites and plain not in vc.overwrites
    print("ADMIN VOICE MOBILITY OK")

    # ---- cross-session: a player on a team in ANOTHER running session (League and Rivals at
    # once) who sits in this session's Bench is never offered as a sub and isn't listed as waiting
    g, cog, sid, st, x = await R.make("league", 16, 54)
    other_player = 301
    for uid in (301, 302):
        if g.get_member(uid) is None:
            g.add_member(uid)
    await R.join_bench(g, cog, st, other_player)
    await R.join_bench(g, cog, st, 302)
    # a second session in the same server with 301 on a team (only the fields the check reads)
    cog.active_sessions[999] = {"guild_id": st["guild_id"], "teams": {1: {"on_field": [other_player]}}}
    assert [m.id for m in cog._bench_waiting(st, g)] == [302], [m.id for m in cog._bench_waiting(st, g)]
    a = list(st["teams"])[0]
    assert cog._pick_sub(st, g, a)[0].id == 302
    del cog.active_sessions[999]
    # seated players are no longer locked out of the Bench (console can't see locked channels)
    bench = g.get_channel(st["bench_channel_id"])
    seated_player = next(p for p in st["teams"][a]["on_field"] if p != st["teams"][a]["captain_id"])
    assert g.get_member(seated_player) not in bench.overwrites
    print("CROSS-SESSION NO POACH OK")


asyncio.run(main())
