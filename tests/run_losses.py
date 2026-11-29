"""Win/loss counts stay exact (Founder check, 29 Nov 2026): after double clicks,
two people reporting at once, undo and re-report, pause and sub, transfers
and a full session, every player's W-L equals the games they were actually
locked into, and nobody is counted twice in one round."""
import sys, os, asyncio
sys.argv = sys.argv[:2]
src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "run_sessions.py")).read().rsplit("asyncio.run(league())", 1)[0]
exec(src)


def control(g, st, slot):
    capch = g.get_channel(slot["captains_channel_id"])
    return next(m for m in capch.messages if isinstance(m.view, S.MatchControlView) and m.view.match_id == slot["match_id"])


def check_counts(g, mode, label):
    """Every player's W-L in the stats table must equal their result rows,
    and nobody may have two rows for one match or two games in one round."""
    with db.get_conn() as conn:
        rows = conn.execute(
            "SELECT player_id, result, match_id FROM match_participants WHERE guild_id=? AND mode=?", (g.id, mode)
        ).fetchall()
        rounds = conn.execute(
            "SELECT mp.player_id, m.session_id, m.round_no, COUNT(*) c FROM match_participants mp "
            "JOIN matches m ON m.id = mp.match_id WHERE mp.guild_id=? AND mp.mode=? "
            "GROUP BY mp.player_id, m.session_id, m.round_no HAVING c > 1", (g.id, mode)
        ).fetchall()
    seen, hist = set(), {}
    for pid, result, mid in rows:
        assert (pid, mid) not in seen, f"{label}: player {pid} has two rows for match {mid}"
        seen.add((pid, mid))
        w, l = hist.get(pid, (0, 0))
        hist[pid] = (w + (result == "win"), l + (result == "loss"))
    assert not rounds, f"{label}: counted twice in one round: {[tuple(r) for r in rounds]}"
    for pid, (w, l) in hist.items():
        s = db.get_player_mode_stats(g.id, pid, mode)
        assert (s["wins"], s["losses"]) == (w, l), f"{label}: player {pid} stats {s['wins']}W-{s['losses']}L, games {w}W-{l}L"
    return hist


async def report(g, cog, st, x, slot, winner, user=None):
    mmsg = control(g, st, slot)
    a, b = slot["team_ids"]
    loser = b if winner == a else a
    await go_live(g, st, mmsg)
    await cog.finalize_match(fakes.Interaction(g, user or x["admin"], message=mmsg), slot["match_id"], winner, loser, 2, 1, mmsg.view, mmsg)


async def main():
    g, cog, sid, st, x = await make("league", 24, 31)
    s1, s2 = st["slots"]
    a, b = s1["team_ids"]; c, d = s2["team_ids"]

    # 1. double click + a captain and an admin at the same moment -> one result
    m1 = control(g, st, s1)
    await go_live(g, st, m1)
    await asyncio.gather(
        cog.finalize_match(fakes.Interaction(g, x["admin"], message=m1), s1["match_id"], a, b, 2, 1, m1.view, m1),
        cog.finalize_match(fakes.Interaction(g, x["admin"], message=m1), s1["match_id"], a, b, 2, 1, m1.view, m1),
        cog.finalize_match(fakes.Interaction(g, cap_of(g, st, a), message=m1), s1["match_id"], a, b, 2, 1, m1.view, m1),
    )
    hist = check_counts(g, "league", "double report")
    for p in st["teams"][b]["on_field"]:
        assert hist[p] == (0, 1), (p, hist[p])

    # 2. undo then re-report the other way -> the loss moves, never stacks
    await m1.view.btn_undo.callback(fakes.Interaction(g, x["admin"], message=m1))
    check_counts(g, "league", "after undo")
    await report(g, cog, st, x, s1, b)
    hist = check_counts(g, "league", "re-report")
    for p in st["teams"][a]["on_field"]:
        assert hist[p] == (0, 1), (p, hist[p])
    for p in st["teams"][b]["on_field"]:
        assert hist[p] == (1, 0), (p, hist[p])

    # 3. pause, the lagged-out player is transferred off, resume -> they get nothing for that game
    m2 = control(g, st, s2)
    await go_live(g, st, m2)
    leaver = next(p for p in st["teams"][d]["on_field"] if p != st["teams"][d]["captain_id"])
    await m2.view.btn_pause.callback(fakes.Interaction(g, x["admin"], message=m2))
    await cog.remove_player_from_roster(g, sid, d, leaver)
    await go_live(g, st, m2)
    await report(g, cog, st, x, s2, c)
    hist = check_counts(g, "league", "pause and remove")
    assert leaver not in hist, f"removed player got {hist.get(leaver)}"
    await settle()

    # 4. round 2: a player moved mid-game to a team whose game hasn't kicked
    #    off yet. He was locked into the first game, so he must not ALSO be
    #    counted in the second one (one game per round).
    assert st["current_round"] == 2
    s1, s2 = st["slots"]
    a, b = s1["team_ids"]; c, d = s2["team_ids"]
    await go_live(g, st, control(g, st, s1))
    mover = next(p for p in st["teams"][a]["on_field"] if p != st["teams"][a]["captain_id"])
    gone = next(p for p in st["teams"][c]["on_field"] if p != st["teams"][c]["captain_id"])
    await cog.remove_player_from_roster(g, sid, c, gone)   # makes room on c
    ok = await cog.transfer_player(g, sid, st, mover, c)
    assert ok[0] if isinstance(ok, tuple) else ok, ok
    assert mover in st["teams"][c]["on_field"]
    # not dragged (29 Nov 2026): told which call to join instead
    announce = g.get_channel(st["announce_channel_id"])
    assert any(f"<@{mover}> you've been moved onto" in (m.content or "") and f"<#{st['teams'][c]['voice_channel_id']}>" in m.content
               for m in announce.messages), "no join-the-call ping"
    await report(g, cog, st, x, s2, d)   # goes live now, with the mover on c
    await report(g, cog, st, x, s1, b)
    hist = check_counts(g, "league", "moved mid-game")
    assert hist[mover] == (0, 2), hist[mover]   # round 1 loss + ONE round 2 result (game 1, b won)
    assert any("one game per round" in (m.content or "") for ch in g.channels.values() if ch.kind == "text" for m in ch.messages), "no log note"
    await settle()

    # 5. play the session to the end (decider included if it comes up)
    guard = 0
    while sid in cog.active_sessions and guard < 12:
        guard += 1
        for slot in list(st["slots"]):
            if db.get_match(slot["match_id"])["status"] != "reported":
                await report(g, cog, st, x, slot, slot["team_ids"][0])
        await settle()
    hist = check_counts(g, "league", "full session")
    with db.get_conn() as conn:
        lost = conn.execute(
            "SELECT COUNT(*) FROM match_participants WHERE guild_id=? AND result='loss'", (g.id,)
        ).fetchone()[0]
        reported = conn.execute("SELECT COUNT(*) FROM matches WHERE session_id=? AND status='reported'", (sid,)).fetchone()[0]
    print(f"  {reported} games, {lost} losses handed out, every player's W-L matches their games")

    # 6. Rivals: same checks
    g, cog, sid, st, x = await make("rivals", 12, 32)
    slot = st["slots"][0]
    await report(g, cog, st, x, slot, slot["team_ids"][0])
    m = control(g, st, slot)
    await m.view.btn_undo.callback(fakes.Interaction(g, x["admin"], message=m))
    await report(g, cog, st, x, slot, slot["team_ids"][1])
    check_counts(g, "rivals", "rivals undo")
    print("PASS run_losses")


asyncio.run(main())
