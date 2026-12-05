"""The end of a session: a 20-second wait (not 60), channels removed together,
and players free to ready up again as soon as the final standings are in."""
import sys, os, asyncio
sys.argv = sys.argv[:2]
src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "run_sessions.py")).read().rsplit("asyncio.run(league())", 1)[0]
exec(src)
import queue_cog as Q

# the value the bot ships with (run_sessions.py sets it to 0 for the other tests)
shipped = open(os.path.join(repo, "config.py")).read()
assert "\nSESSION_CLOSE_DELAY_SECONDS = 20\n" in shipped, "the close wait should be 20 seconds"


async def main():
    config.SESSION_CLOSE_DELAY_SECONDS = 0.3
    g, cog, sid, st, x = await make("rivals", 22, 81)
    bot = cog.bot; bot.cogs = {"SessionCog": cog}
    queue = Q.QueueCog(bot)
    player = next(iter(next(iter(st["teams"].values()))["on_field"]))

    # while the session is being played, its players can't ready up elsewhere
    assert queue._rostered_session(g.id, player) == sid

    # every delete takes a moment and we count how many run at once
    running = {"now": 0, "most": 0, "total": 0}
    real_delete = fakes.Channel.delete
    async def slow_delete(self, reason=None):
        running["now"] += 1; running["most"] = max(running["most"], running["now"]); running["total"] += 1
        await asyncio.sleep(0.02)
        running["now"] -= 1
        await real_delete(self, reason=reason)
    fakes.Channel.delete = slow_delete

    category_ids = list(st["category_ids"])
    channel_ids = [c.id for cid in category_ids for c in g.get_channel(cid).channels]
    assert len(channel_ids) >= 6, channel_ids

    # play it out
    while not st.get("finished"):
        slot = st["slots"][0]; a, b = slot["team_ids"]
        capch = g.get_channel(slot["captains_channel_id"])
        mmsg = next(m for m in capch.messages if isinstance(m.view, S.MatchControlView) and m.view.match_id == slot["match_id"])
        await go_live(g, st, mmsg)
        await cog.finalize_match(fakes.Interaction(g, x["admin"], message=mmsg), slot["match_id"], a, b, 2, 0, mmsg.view, mmsg)
        await settle()

    # final standings are in: the session is still open (channels there, the
    # wait is running) but its players are already free to ready up again
    assert sid in cog.active_sessions and all(g.get_channel(c) for c in channel_ids)
    for info in st["teams"].values():
        for pid in info["on_field"]:
            assert queue._rostered_session(g.id, pid) is None, pid
    footer = next(m for m in g.get_channel(st["slots"][0]["public_channel_id"]).messages
                  if m.embeds and "Final Standings" in (m.embeds[-1].title or ""))
    assert footer is not None

    # ... and it then closes by itself, the channels going together
    for _ in range(100):
        if sid not in cog.active_sessions:
            break
        await asyncio.sleep(0.02)
    await settle()
    assert sid not in cog.active_sessions
    assert not any(g.get_channel(c) for c in channel_ids + category_ids), "channels left behind"
    assert running["total"] == len(channel_ids) + len(category_ids), running
    assert running["most"] >= len(channel_ids) - 1, f"channels were deleted one at a time: {running}"

    # ---- an admin ending a session early releases its players straight away too
    fakes.Channel.delete = real_delete
    g, cog, sid, st, x = await make("league", 24, 82)
    cog.bot.cogs = {"SessionCog": cog}
    queue = Q.QueueCog(cog.bot)
    player = next(iter(next(iter(st["teams"].values()))["on_field"]))
    assert queue._rostered_session(g.id, player) == sid
    cats_before = list(st["category_ids"])
    await cog.end_session(sid, ended_by=x["admin"]); await settle()
    assert queue._rostered_session(g.id, player) is None
    assert not any(g.get_channel(c) for c in cats_before)
    print("SESSION END OK")


asyncio.run(main())
