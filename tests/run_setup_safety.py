"""Session setup safety (GPT audit, 30 Nov 2026):
1. a session start that fails partway cleans up everything it made, and a
   restart mid-setup can still find (and remove) the session's channels;
2. players and club names are reserved from the moment a queue pops, so a
   player can't ready up again during setup and two sessions starting at once
   never share club names;
3. a failed captain-access grant is retried, never recorded as done, and
   reported to admins;
4. a queue only ever has one ready-check message;
5. a Bench change made while the Sub Queue is mid-update still shows up."""
import sys, os, asyncio, random
sys.argv = sys.argv[:2]
src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "run_sessions.py")).read().rsplit("asyncio.run(league())", 1)[0]
exec(src)
import alerts, voice_utils, queue_cog as Q
alerts.install()


def prep(mode, n_players, gid, clubs=("Dhafar", "NTF", "Fram Esports", "The Fifth Pass")):
    """Everything make() sets up, without starting the session - so a test
    can break or slow down part of the setup first."""
    g = fakes.Guild(gid)
    adminlog = g._mk("admin-log", "text"); announce = g._mk("queue", "text"); lobby = g._mk("lobby", "voice")
    db.upsert_guild_config(g.id, admin_log_channel_id=adminlog.id)
    for name in clubs:
        db.add_club(g.id, name)
    admin = g.add_member(900, admin=True)
    bot = fakes.Bot(g); bot.guilds = [g]
    cog = S.SessionCog(bot)
    bot.cogs = {"SessionCog": cog}

    def players_for(mode, n, first_uid):
        out = []
        for i in range(n):
            uid = first_uid + i
            m = g.add_member(uid); m.join(lobby)
            db.ensure_player(g.id, uid, m.display_name)
            if i < config.MODE_TEAMS[mode]:
                db.set_captain(g.id, uid, True)
            p = db.get_player(g.id, uid); st = db.get_player_mode_stats(g.id, uid, mode)
            out.append({**p, "mmr": st["mmr"], "wins": st["wins"], "losses": st["losses"], "platform": "PC"})
        return out

    return g, bot, cog, announce, adminlog, admin, players_for


def session_categories(g):
    return [c for c in g.channels.values() if c.kind == "category" and (c.name or "").startswith(config.SESSION_CATEGORY_PREFIX)]


def status_of(session_id):
    with db.get_conn() as c:
        return c.execute("SELECT status FROM sessions WHERE id=?", (session_id,)).fetchone()["status"]


def latest_session_id(guild_id):
    with db.get_conn() as c:
        return c.execute("SELECT MAX(id) AS id FROM sessions WHERE guild_id=?", (guild_id,)).fetchone()["id"]


def text_of(message):
    parts = [message.content or ""]
    for e in message.embeds:
        if e is None:
            continue
        parts += [e.title or "", e.description or ""] + [f"{n} {v}" for n, v in e.fields]
    return "\n".join(parts)


async def main():
    real_private = voice_utils.create_private_text_channel
    real_category = voice_utils.create_named_category

    # ============================ 1a. setup fails partway -> everything it made is removed
    g, bot, cog, announce, adminlog, admin, players_for = prep("league", 24, 301)
    players = players_for("league", 24, 3001)
    before = set(g.channels)

    async def broken_private(*a, **k):
        raise fakes.HTTPException("Discord fell over")
    voice_utils.create_private_text_channel = broken_private
    try:
        raised = False
        try:
            await cog.start_session(g, "league", players, announce.id)
        except fakes.HTTPException:
            raised = True
        assert raised, "the failure must still reach the queue, so it can put everyone back"
    finally:
        voice_utils.create_private_text_channel = real_private
    await settle()
    sid = latest_session_id(g.id)
    leftover = [c.name for cid, c in g.channels.items() if cid not in before]
    assert leftover == [], f"a failed start left channels behind: {leftover}"
    assert status_of(sid) == "ended", "a failed start must not stay 'active' in the database"
    assert sid not in cog.active_sessions
    assert not any("Setting up" in (m.content or "") for m in announce.messages), "the 'setting up' message is left behind"
    print("1a ok - failed start removes its channels, closes the session and its 'setting up' message")

    # ============================ 1b. the bot restarts in the middle of setup -> recovery still cleans up
    g, bot, cog, announce, adminlog, admin, players_for = prep("league", 24, 302)
    players = players_for("league", 24, 3101)
    before = set(g.channels)
    stuck = asyncio.Event()

    async def hanging_private(*a, **k):
        stuck.set()
        await asyncio.Event().wait()  # never finishes
    voice_utils.create_private_text_channel = hanging_private
    try:
        task = asyncio.create_task(cog.start_session(g, "league", players, announce.id))
        await asyncio.wait_for(stuck.wait(), 2)
        await settle()
        sid = latest_session_id(g.id)
        made = session_categories(g)
        assert len(made) == 3, [c.name for c in made]
        saved = db.unfinished_sessions(g.id)[0]["category_ids"]
        assert set(saved) == {c.id for c in made}, f"categories made so far must already be saved: saved={saved}"
        task.cancel()                      # the process dies - nothing after this point runs
        try:
            await task
        except asyncio.CancelledError:
            pass
    finally:
        voice_utils.create_private_text_channel = real_private
    bot2 = fakes.Bot(g); bot2.guilds = [g]
    cog2 = S.SessionCog(bot2)
    closed = await cog2.recover_unfinished_sessions(g)
    assert closed == [sid]
    assert session_categories(g) == [], "restart recovery couldn't find the half-built session's categories"
    assert [cid for cid in g.channels if cid not in before] == []
    print("1b ok - a restart mid-setup: the categories were already saved, so recovery removes them")

    # ============================ 2a. a player can't ready up again while their session is being set up
    g, bot, cog, announce, adminlog, admin, players_for = prep("league", 24, 303)
    players = players_for("league", 24, 3201)
    queue = Q.QueueCog(bot); bot.cogs["QueueCog"] = queue
    await queue.ensure_panel_in_channel(g, announce)
    gate = asyncio.Event(); reached = asyncio.Event()

    async def slow_category(guild, name):
        reached.set()
        await gate.wait()
        return await real_category(guild, name)
    voice_utils.create_named_category = slow_category
    try:
        task = asyncio.create_task(cog.start_session(g, "league", players, announce.id))
        await asyncio.wait_for(reached.wait(), 2)
        drafted = g.get_member(3205)
        it = fakes.Interaction(g, drafted)
        await queue.handle_ready(it, "rivals", "PC")
        assert 3205 not in queue._mode_state(g.id, "rivals")["ready"], "a player being set up into a session readied up again"
        assert "session" in (it.last or "").lower(), it.last
        gate.set()
        sid = await task
    finally:
        voice_utils.create_named_category = real_category
    # once the session is running the normal check takes over, and once setup is over
    # nobody is left reserved
    assert not getattr(cog, "pending_setups", {}), "a reservation was left behind after setup"
    it = fakes.Interaction(g, g.get_member(3205)); await queue.handle_ready(it, "rivals", "PC")
    assert 3205 not in queue._mode_state(g.id, "rivals")["ready"]
    print("2a ok - drafted players can't ready up during setup; reservation cleared afterwards")

    # ============================ 2b. two sessions starting at the same moment never share club names
    clubs6 = ("Dhafar", "NTF", "Fram Esports", "The Fifth Pass", "Warya", "Pattern Ball FC")
    for trial in range(6):
        random.seed(trial)
        g, bot, cog, announce, adminlog, admin, players_for = prep("league", 24, 400 + trial, clubs=clubs6)
        league = players_for("league", 24, 4000 + trial * 100)
        rivals = players_for("rivals", 12, 4050 + trial * 100)
        await asyncio.gather(
            cog.start_session(g, "league", league, announce.id),
            cog.start_session(g, "rivals", rivals, announce.id),
        )
        names = [{i["club_name"] for i in st["teams"].values()} for st in cog.active_sessions.values()]
        assert len(names) == 2 and not (names[0] & names[1]), f"trial {trial}: two sessions share clubs {names}"
    print("2b ok - League and Rivals started together never share a club name (6 trials)")

    # ============================ 3. captain access: retried, never recorded when it failed, admins told
    g, cog, sid, st, x = await make("rivals", 12, 304)
    slot = st["slots"][0]
    capch = g.get_channel(slot["captains_channel_id"])
    cap_ids = sorted(slot["captain_access"])
    victim = g.get_member(cap_ids[0])
    real_set = capch.set_permissions
    # take both captains back out, as if the round were starting fresh
    for uid in cap_ids:
        await real_set(g.get_member(uid), overwrite=None)
    slot["captain_access"] = set()

    failures = {"left": 1}
    async def flaky_set(target, overwrite=..., **k):
        if target == victim and failures["left"] > 0:
            failures["left"] -= 1
            raise fakes.HTTPException("blip")
        return await real_set(target, overwrite=overwrite, **k)
    capch.set_permissions = flaky_set
    await cog._sync_captains_access(g, st, slot)
    assert victim.id in slot["captain_access"] and capch.can_see(victim), "one blip should be retried straight away"
    print("3a ok - a one-off failure is retried at once")

    for uid in cap_ids:
        await real_set(g.get_member(uid), overwrite=None)
    slot["captain_access"] = set()
    alerts_before = len(x["adminlog"].messages)
    failures["left"] = 99
    await cog._sync_captains_access(g, st, slot)
    assert victim.id not in slot["captain_access"], "access that failed was recorded as given, so it is never retried"
    assert not capch.can_see(victim)
    other = g.get_member(cap_ids[1])
    assert other.id in slot["captain_access"] and capch.can_see(other), "the other captain must still get in"
    new_alerts = [text_of(m) for m in x["adminlog"].messages[alerts_before:]]
    assert any(f"<@{victim.id}>" in t and "captains channel" in t for t in new_alerts), new_alerts
    failures["left"] = 0
    await cog._sync_captains_access(g, st, slot)
    assert victim.id in slot["captain_access"] and capch.can_see(victim), "the next sync should try again"
    capch.set_permissions = real_set
    print("3b ok - a lasting failure isn't recorded, admins are told, and the next sync fixes it")

    # ============================ 4. one ready-check message per queue
    g = fakes.Guild(305); ch = g._mk("ntf-queue", "text")
    qbot = fakes.Bot(g); qbot.cogs = {}
    queue = Q.QueueCog(qbot)
    await queue.ensure_panel_in_channel(g, ch)
    users = [g.add_member(5000 + i) for i in range(10)]

    def ready_messages():
        return [m for m in ch.messages if isinstance(m.view, Q.ReadyMessageView) and not m.deleted]

    await asyncio.gather(*(queue.handle_ready(fakes.Interaction(g, u), "league", "PC") for u in users[:5]))
    assert len(ready_messages()) == 1, f"{len(ready_messages())} ready-checks for one queue"
    print("4a ok - five people readying up at once make one ready-check")

    msg = ready_messages()[0]
    real_edit = msg.edit
    blips = {"left": 1}
    async def blip_edit(**k):
        if blips["left"]:
            blips["left"] -= 1
            raise fakes.HTTPException("503")
        return await real_edit(**k)
    msg.edit = blip_edit
    await queue.handle_ready(fakes.Interaction(g, users[5]), "league", "PC")
    assert ready_messages() == [msg], "a temporary error posted a second ready-check"
    await queue.handle_ready(fakes.Interaction(g, users[6]), "league", "PC")
    assert "7/" in msg.embeds[-1].description, "the next update should land on the same message"
    print("4b ok - a temporary Discord error doesn't post a duplicate; the next update fixes the message")

    await msg.delete()
    await queue.handle_ready(fakes.Interaction(g, users[7]), "league", "PC")
    assert len(ready_messages()) == 1 and ready_messages()[0] is not msg, "a deleted ready-check should be replaced"
    print("4c ok - a deleted ready-check is replaced")

    # ============================ 5. a Bench change during a Sub Queue update still shows up
    g, cog, sid, st, x = await make("league", 24, 306)
    await settle()
    public = st["sub_queue_messages"][0]
    slow = {"on": True}
    for message in [public] + [s["sub_queue_message"] for s in st["slots"]]:
        real = message.edit
        async def slow_edit(_real=real, **k):
            if slow["on"]:
                await asyncio.sleep(0.05)
            return await _real(**k)
        message.edit = slow_edit
    await join_bench(g, cog, st, 201)            # starts a refresh; its edits are slow
    await asyncio.sleep(0.02)                    # ... we are now in the middle of it
    m = g.get_member(202); before = vs(m.voice.channel if m.voice else None)
    bench = g.get_channel(st["bench_channel_id"]); m.join(bench)
    await cog.on_voice_state_update(m, before, vs(bench))
    for _ in range(40):
        await asyncio.sleep(0.02)
    assert "<@202>" in text_of(public), "the second Bench join, made mid-update, never reached the Sub Queue"
    for s in st["slots"]:
        assert "<@202>" in text_of(s["sub_queue_message"]), "a captains' copy of the Sub Queue is stale"
    slow["on"] = False
    print("5 ok - a Bench change during a Sub Queue update is picked up")

    print("ALL SETUP SAFETY CHECKS PASSED")

asyncio.run(main())
