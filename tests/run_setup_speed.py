"""Faster session start (GPT audit batch 2, 30 Nov 2026):
1. every channel is created with its final permissions (ghosts, Bench locks,
   round 1's captains, a hidden Bench when every team starts full) - no
   follow-up permission edits;
2. team calls are created inside their round-1 game category, in "A vs B"
   order, and the game categories have their final names from the start -
   no moves or renames at the start (later rounds still move them);
3. console players get their call link before any PC player is moved, and a
   start that fails afterwards removes that message with everything else;
4. the whole start stays within a fixed number of Discord calls."""
import sys, os, asyncio
sys.argv = sys.argv[:2]
src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "run_sessions.py")).read().rsplit("asyncio.run(league())", 1)[0]
exec(src)
import voice_utils

EVENTS = []   # every fake Discord call made, in order
POSITIONS = {}  # voice channel id -> position it was created with


def record(cls, name, label):
    orig = getattr(cls, name)

    async def wrapped(self, *a, **k):
        EVENTS.append(label(self, a, k))
        result = await orig(self, *a, **k)
        if cls is fakes.Guild and name == "create_voice_channel":
            POSITIONS[result.id] = k.get("position")
        return result
    setattr(cls, name, wrapped)


record(fakes.Guild, "create_category", lambda s, a, k: "create")
record(fakes.Guild, "create_text_channel", lambda s, a, k: "create")
record(fakes.Guild, "create_voice_channel", lambda s, a, k: "create")
record(fakes.Channel, "set_permissions", lambda s, a, k: "permissions")
record(fakes.Channel, "edit", lambda s, a, k: "edit channel")
record(fakes.Channel, "send", lambda s, a, k: "call links" if "Join your team's call" in str((a[0] if a else None) or k.get("content") or "") else "send")
record(fakes.Message, "edit", lambda s, a, k: "edit message")
record(fakes.Message, "delete", lambda s, a, k: "delete message")
record(fakes.Member, "move_to", lambda s, a, k: "move")

GHOSTS = (201, 202, 101, 105)   # two spectators, a captain, a drafted player


async def start(mode, n, gid, platform="PC"):
    """make(), with ghosts set up first; returns the calls made by the start alone."""
    orig = S.SessionCog.start_session

    async def with_ghosts(self, guild, *a, **k):
        for uid in GHOSTS:
            db.set_ghost(guild.id, uid, True)
        EVENTS.clear()
        return await orig(self, guild, *a, **k)
    S.SessionCog.start_session = with_ghosts
    try:
        g, cog, sid, st, x = await make(mode, n, gid, platform=platform)
    finally:
        S.SessionCog.start_session = orig
    return g, cog, sid, st, x, list(EVENTS)


def ow(channel, uid):
    o = channel.overwrites.get(channel.guild.get_member(uid))
    return o.k if o else None


async def main():
    mixed = lambda i: "Console" if i % 2 else "PC"

    # ============ 1 + 2. Rivals full pop (22): every permission set at creation, nothing moved or renamed
    g, cog, sid, st, x, calls = await start("rivals", 22, 801)
    assert "permissions" not in calls, calls          # no follow-up permission edits at all
    assert "edit channel" not in calls, calls         # no moves, no renames
    bench = g.get_channel(st["bench_channel_id"])
    seated = {p for t in st["teams"].values() for p in t["on_field"]}
    # every team full: the Bench is still open (console can't see hidden or locked channels)
    assert not st["bench_hidden"] and bench.overwrites["everyone"].k == {"view_channel": True, "connect": True}
    # seated players are no longer locked out of the Bench (12 Dec 2026, console can't see locked
    # channels): captains and a playing ghost keep their roaming access, everyone else has no overwrite
    roamers = {t["captain_id"] for t in st["teams"].values()} | set(GHOSTS)
    for uid in seated:
        want = {"view_channel": True, "connect": True, "move_members": True} if uid in roamers else None
        assert ow(bench, uid) == want, (uid, ow(bench, uid))
    for uid in (201, 202):   # spectator ghosts roam freely
        assert ow(bench, uid) == {"view_channel": True, "connect": True, "move_members": True}
    for team in st["teams"].values():
        vc = g.get_channel(team["voice_channel_id"])
        for uid in GHOSTS:
            assert ow(vc, uid) == {"view_channel": True, "connect": True, "move_members": True}, (uid, ow(vc, uid))
        for uid in team["on_field"]:
            assert ow(vc, uid)["connect"]
    slot = st["slots"][0]
    cat = g.get_channel(slot["category_id"])
    a, b = slot["team_ids"]
    assert cat.name.endswith(f"· {st['teams'][a]['club_name']} vs {st['teams'][b]['club_name']}"), cat.name
    assert cat.renames == 0
    for order, tid in enumerate((a, b)):
        vc = g.get_channel(st["teams"][tid]["voice_channel_id"])
        assert vc.category_id == cat.id and POSITIONS[vc.id] == order, (vc.name, POSITIONS.get(vc.id))
    captains = g.get_channel(slot["captains_channel_id"])
    for tid in (a, b):
        cap = st["teams"][tid]["captain_id"]
        assert captains.can_see(g.get_member(cap)) and cap in slot["captain_access"]
    assert not captains.can_see(g.get_member(next(iter(seated - slot["captain_access"]))))
    assert len(calls) <= 45, len(calls)

    # ============ League, mixed platforms, 24: links first, then moves; round 1 in place; round 2 still moves
    g, cog, sid, st, x, calls = await start("league", 24, 802, platform=mixed)
    assert "permissions" not in calls and "edit channel" not in calls, calls
    first_link = calls.index("call links")
    first_move = calls.index("move")
    assert first_link < first_move, calls             # 3. console links before any PC move
    assert first_link < 20, (first_link, calls)       # ...and near the very start
    assert len(calls) <= 50, len(calls)               # 4. was 78 before this change
    text = "\n".join(m.content for m in x["announce"].messages if "Join your team's call" in (m.content or ""))
    for team in st["teams"].values():
        for pid in team["on_field"]:
            assert (f"<@{pid}>" in text) == (st["platforms"][pid] == "Console"), pid
    bench = g.get_channel(st["bench_channel_id"])
    assert not st["bench_hidden"] and bench.overwrites["everyone"].k == {"view_channel": True, "connect": True}
    in_round_1 = {}
    for slot in st["slots"]:
        cat = g.get_channel(slot["category_id"])
        a, b = slot["team_ids"]
        assert cat.name.endswith(f"· {st['teams'][a]['club_name']} vs {st['teams'][b]['club_name']}") and cat.renames == 0
        for order, tid in enumerate((a, b)):
            vc = g.get_channel(st["teams"][tid]["voice_channel_id"])
            assert vc.category_id == cat.id and POSITIONS[vc.id] == order
            in_round_1[tid] = slot["n"]
        assert "placed_teams" not in slot   # used up by round 1
    # round 2 (new opponents): calls are moved under their new game, as before
    await cog._post_round(g, sid, 2)
    await settle()
    for slot in st["slots"]:
        cat = g.get_channel(slot["category_id"])
        assert {k.id for k in cat.channels if k.kind == "voice"} == {st["teams"][t]["voice_channel_id"] for t in slot["team_ids"]}
        a, b = slot["team_ids"]
        assert cat.name.endswith(f"· {st['teams'][a]['club_name']} vs {st['teams'][b]['club_name']}"), cat.name

    # (3b - a start that fails after the links went out removes them - is below)
    print("SETUP SPEED OK")


async def failed_start_leaves_no_links():
    """Same as the last case above, but holding on to the guild so the
    queue channel can be checked."""
    real_post_round = S.SessionCog._post_round

    async def broken_post_round(self, *a, **k):
        raise fakes.HTTPException("Discord fell over")
    g = fakes.Guild(804)
    announce = g._mk("queue", "text"); lobby = g._mk("lobby", "voice")
    for name in ["Dhafar", "NTF", "Fram Esports", "The Fifth Pass"]:
        db.add_club(g.id, name)
    players = []
    for i in range(16):
        uid = 101 + i
        m = g.add_member(uid); m.join(lobby); db.ensure_player(g.id, uid, m.display_name)
        if i < 4:
            db.set_captain(g.id, uid, True)
        p = db.get_player(g.id, uid); s = db.get_player_mode_stats(g.id, uid, "league")
        players.append({**p, "mmr": s["mmr"], "wins": s["wins"], "losses": s["losses"], "platform": "Console"})
    cog = S.SessionCog(fakes.Bot(g))
    S.SessionCog._post_round = broken_post_round
    try:
        try:
            await cog.start_session(g, "league", players, announce.id)
            raise AssertionError("setup should have failed")
        except fakes.HTTPException:
            pass
    finally:
        S.SessionCog._post_round = real_post_round
    left = [m.content for m in announce.messages if not m.deleted]
    assert not any("Join your team's call" in (c or "") for c in left), left
    assert not any(c.kind != "text" or c.category_id for c in g.channels.values() if c.name not in ("queue", "lobby")), \
        [c.name for c in g.channels.values()]
    print("FAILED START CLEAN OK")


asyncio.run(main())
asyncio.run(failed_start_leaves_no_links())
