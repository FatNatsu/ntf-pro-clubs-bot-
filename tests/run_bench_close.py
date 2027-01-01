"""Closing the Bench (Founder, 1 Jan 2027): captains and admins can hide the
Bench and switch its chat off (trolls, people begging to be subbed), from a
button on the captains' panel, the admin panel, or /bench. People already in
it stay and can still be pulled as subs, but can't type; captains, ghosts and
admins keep full access. Opening puts everything back."""
import sys, os, asyncio
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import run_sessions as R
S, db, fakes = R.S, R.db, R.fakes


async def main():
    g, cog, sid, st, x = await R.make("league", 16, 61)
    bench = g.get_channel(st["bench_channel_id"])
    await R.join_bench(g, cog, st, 201)                      # a late arrival waiting for a sub
    caps = [info["captain_id"] for info in st["teams"].values()]
    cap = caps[0]

    # ---- a captain closes it from the captains' panel
    panel = S.CaptainPanelView(cog, sid, "league")
    bench_btn = next(b for b in panel.children if "Bench" in (b.label or ""))
    it = fakes.Interaction(g, g.get_member(cap))
    await bench_btn.callback(it)
    assert "Bench closed" in it.last, it.last
    ev = bench.overwrites["everyone"].k
    assert ev["view_channel"] is False and ev["connect"] is False and ev["send_messages"] is False, ev
    assert bench.overwrites[g.get_member(201)].k == {"view_channel": True, "connect": True, "send_messages": False}
    for c in caps:                                            # every captain keeps full access and can type
        k = bench.overwrites[g.get_member(c)].k
        assert k["view_channel"] and k["connect"] and k["send_messages"], (c, k)
    assert not bench.can_see(g.get_member(202))               # someone new can't find it
    assert any("The Bench is closed" in (m.content or "") for m in bench.messages)
    assert any("closed the Bench" in (m.content or "") for m in x["adminlog"].messages)
    # subs still come from the people already sitting there
    t = list(st["teams"])[0]
    assert [m.id for m in cog._sub_candidates(st, g, t)] == [201]
    # pressing close again says so, changes nothing
    assert "already closed" in await cog.set_bench_closed(g, sid, True, cap)

    # ---- a regular player can't use the button or the command
    player = next(p for p in st["teams"][t]["on_field"] if p not in caps)
    it = fakes.Interaction(g, g.get_member(player))
    await bench_btn.callback(it)
    assert "Only a team's captain" in it.last, it.last
    it = fakes.Interaction(g, g.get_member(202))
    await cog.bench(it, "open")
    assert "Only a captain" in it.last and S.SessionCog.bench_is_closed(g, bench)

    # ---- an admin opens it from the admin panel: back to normal
    adm = g.get_member(203); adm.guild_permissions.manage_guild = True
    apanel = S.AdminPanelView(cog, sid)
    abtn = next(b for b in apanel.children if "Bench" in (b.label or ""))
    it = fakes.Interaction(g, adm)
    await abtn.callback(it)
    assert "Bench open" in it.last, it.last
    assert bench.overwrites["everyone"].k == {"view_channel": True, "connect": True}, bench.overwrites["everyone"].k
    assert g.get_member(201) not in bench.overwrites          # the temporary no-typing rule is gone
    assert bench.can_see(g.get_member(202))

    # ---- /bench close by a captain works too, and the state reads from the channel (survives a restart)
    it = fakes.Interaction(g, g.get_member(cap))
    await cog.bench(it, "close")
    assert "Bench closed" in it.last and S.SessionCog.bench_is_closed(g, bench)
    it = fakes.Interaction(g, g.get_member(cap))
    await cog.bench(it, "open")
    assert "Bench open" in it.last and not S.SessionCog.bench_is_closed(g, bench)
    print("BENCH CLOSE OK")


asyncio.run(main())
