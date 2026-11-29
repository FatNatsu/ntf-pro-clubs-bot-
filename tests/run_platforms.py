"""PC players are dragged into their calls, console players never are
(Founder, 29 Nov 2026): console players, and PC players who weren't in
voice, get their call link with a ping instead. Same for subs and transfers."""
import sys, os, asyncio
sys.argv = sys.argv[:2]
src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "run_sessions.py")).read().rsplit("asyncio.run(league())", 1)[0]
exec(src)


def calls_text(g, st):
    announce = g.get_channel(st["announce_channel_id"])
    return "\n".join(m.content for m in announce.messages if (m.content or "").startswith("**Join your team's call:**"))


def pings(g, st):
    announce = g.get_channel(st["announce_channel_id"])
    return [m.content for m in announce.messages if " — join <#" in (m.content or "")]


async def main():
    # ---- half PC, half console (players 101-116: even index PC)
    g, cog, sid, st, x = await make("league", 16, 91, platform=lambda i: "PC" if i % 2 == 0 else "Console")
    lobby = x["lobby"]
    text = calls_text(g, st)
    for t in st["teams"].values():
        for pid in t["on_field"]:
            member = g.get_member(pid)
            if st["platforms"][pid] == "PC":
                assert member.voice.channel.id == t["voice_channel_id"], pid   # dragged
                assert f"<@{pid}>" not in text                                 # no ping needed
            else:
                assert member.voice.channel is lobby, pid                      # left where they were
                assert f"<@{pid}>" in text                                     # tagged...
                line = next(l for l in text.splitlines() if f"<@{pid}>" in l)
                assert f"<#{t['voice_channel_id']}>" in line                   # ...next to their own call
            assert g.get_channel(t["voice_channel_id"]).overwrites[member].connect   # and let in

    # ---- a PC player who isn't in voice can't be moved, so they're tagged too
    g = fakes.Guild(93)
    announce = g._mk("queue", "text"); lobby = g._mk("lobby", "voice")
    progress = g._mk("in-progress", "text"); adminlog = g._mk("admin-log", "text")
    db.upsert_guild_config(g.id, progress_channel_id=progress.id, admin_log_channel_id=adminlog.id)
    for name in ["Dhafar", "NTF", "Fram Esports", "The Fifth Pass"]: db.add_club(g.id, name)
    players = []
    for i in range(12):
        uid = 101 + i
        m = g.add_member(uid)
        if i != 5:
            m.join(lobby)
        db.ensure_player(g.id, uid, m.display_name)
        if i < 2: db.set_captain(g.id, uid, True)
        p = db.get_player(g.id, uid); s = db.get_player_mode_stats(g.id, uid, "rivals")
        players.append({**p, "mmr": s["mmr"], "wins": s["wins"], "losses": s["losses"], "platform": "PC"})
    cog = S.SessionCog(fakes.Bot(g))
    sid = await cog.start_session(g, "rivals", players, announce.id)
    st = cog.active_sessions[sid]
    text = calls_text(g, st)
    assert "<@106>" in text and text.count("<@") == 1, text          # only the one who wasn't in voice

    # ---- subs: a console sub is pinged, not moved; a PC sub is moved
    g, cog, sid, st, x = await make("league", 16, 94)
    admin = x["admin"]
    bench = g.get_channel(st["bench_channel_id"])
    tid = next(iter(st["teams"]))
    gone = next(p for p in st["teams"][tid]["on_field"] if p != st["teams"][tid]["captain_id"])
    await cog.remove_player_from_roster(g, sid, tid, gone)
    sub = g.add_member(301); db.ensure_player(g.id, 301, "sub"); sub.join(bench)
    st["platforms"][301] = "Console"
    it = fakes.Interaction(g, admin)
    await cog.request_sub(it, sid, tid, st["teams"][tid]["club_name"])
    assert 301 in st["teams"][tid]["on_field"]
    assert sub.voice.channel is bench                                  # console: not moved
    assert any("<@301> you're subbed on" in p and f"<#{st['teams'][tid]['voice_channel_id']}>" in p for p in pings(g, st))

    gone = next(p for p in st["teams"][tid]["on_field"] if p not in (st["teams"][tid]["captain_id"], 301))
    await cog.remove_player_from_roster(g, sid, tid, gone)
    sub2 = g.add_member(302); db.ensure_player(g.id, 302, "sub2"); sub2.join(bench)
    st["platforms"][302] = "PC"
    await cog.request_sub(fakes.Interaction(g, admin), sid, tid, st["teams"][tid]["club_name"])
    assert sub2.voice.channel.id == st["teams"][tid]["voice_channel_id"]   # PC: moved
    assert not any("<@302>" in p for p in pings(g, st))

    # a late bench player who never readied (platform unknown) is treated as console
    gone = next(p for p in st["teams"][tid]["on_field"] if p not in (st["teams"][tid]["captain_id"], 301, 302))
    await cog.remove_player_from_roster(g, sid, tid, gone)
    sub3 = g.add_member(303); db.ensure_player(g.id, 303, "sub3"); sub3.join(bench)
    await cog.request_sub(fakes.Interaction(g, admin), sid, tid, st["teams"][tid]["club_name"])
    assert sub3.voice.channel is bench and any("<@303>" in p for p in pings(g, st))

    # ---- transfers: console pinged, PC moved
    g, cog, sid, st, x = await make("league", 16, 95, platform=lambda i: "PC" if i % 2 == 0 else "Console")
    a, b = list(st["teams"])[:2]
    room = next(p for p in st["teams"][b]["on_field"] if p != st["teams"][b]["captain_id"])
    await cog.remove_player_from_roster(g, sid, b, room)
    def pick(kind):
        return next(p for t, info in st["teams"].items() if t != b for p in info["on_field"]
                    if st["platforms"][p] == kind and p != info["captain_id"])
    console_p = pick("Console")
    where = g.get_member(console_p).voice.channel
    await cog.transfer_player(g, sid, st, console_p, b)
    assert g.get_member(console_p).voice.channel is where
    assert any(f"<@{console_p}> you've been moved onto" in p for p in pings(g, st))

    room = next(p for p in st["teams"][b]["on_field"] if p not in (st["teams"][b]["captain_id"], console_p))
    await cog.remove_player_from_roster(g, sid, b, room)
    pc_p = pick("PC")
    await cog.transfer_player(g, sid, st, pc_p, b)
    assert g.get_member(pc_p).voice.channel.id == st["teams"][b]["voice_channel_id"]
    print("PLATFORMS OK")


asyncio.run(main())
