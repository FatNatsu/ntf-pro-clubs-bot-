"""A captain transferred to another team never keeps the old team's captaincy,
admins included (Founder report, 18 Dec 2026: an admin ended up captaining two
teams while two listed captains were playing). A listed captain still on the
old team takes over; otherwise the team is flagged as needing a captain."""
import sys, os, asyncio
src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "run_sessions.py")).read().rsplit("asyncio.run(league())", 1)[0]
exec(src)


def changes(slot):
    f = [v for n, v in slot["public_message"].embeds[-1].fields if n == "Recent changes"]
    return f[0] if f else ""


def captains_of(st, pid):
    return [t for t, info in st["teams"].items() if info["captain_id"] == pid]


async def main():
    # 1. admin captain moved to the other team: listed captain on the old team takes over
    g, cog, sid, st, x = await make("rivals", 12, 7101)
    a, b = list(st["teams"])
    listed_a = st["teams"][a]["captain_id"]           # make() lists the first two players as captains
    admin = next(i for i in st["teams"][a]["on_field"] if i != listed_a)
    g.get_member(admin).guild_permissions.manage_guild = True
    await cog.reassign_captain(g, sid, a, admin); await settle()
    assert captains_of(st, admin) == [a]
    await cog.transfer_player(g, sid, st, admin, b); await settle()
    assert captains_of(st, admin) == [], "admin still captains a team he left"
    assert st["teams"][a]["captain_id"] == listed_a, st["teams"][a]["captain_id"]
    slot = next(s for s in st["slots"] if a in s["team_ids"])
    assert "needs a new captain" not in changes(slot)
    assert f"<@{listed_a}> is now captaining" in changes(slot), changes(slot)
    # nobody captains two teams
    assert len({info["captain_id"] for info in st["teams"].values()}) == len(st["teams"])

    # 2. no listed captain left on the old team: it's flagged, never kept by the mover
    g, cog, sid, st, x = await make("rivals", 12, 7102)
    a, b = list(st["teams"])
    listed_a = st["teams"][a]["captain_id"]
    db.set_captain(g.id, listed_a, False)             # nobody on team A is on the list any more
    admin = next(i for i in st["teams"][a]["on_field"] if i != listed_a)
    g.get_member(admin).guild_permissions.manage_guild = True
    await cog.reassign_captain(g, sid, a, admin); await settle()
    await cog.transfer_player(g, sid, st, admin, b); await settle()
    assert st["teams"][a]["captain_id"] is None
    slot = next(s for s in st["slots"] if a in s["team_ids"])
    assert "needs a new captain" in changes(slot), changes(slot)

    # 3. same for a normal (non-admin) captain
    g, cog, sid, st, x = await make("rivals", 12, 7103)
    a, b = list(st["teams"])
    cap = st["teams"][a]["captain_id"]
    await cog.transfer_player(g, sid, st, cap, b); await settle()
    assert captains_of(st, cap) == []
    # 4. the admin log says who captains and why, and who was on the list
    note = next(m.content for m in x["adminlog"].messages if m.content and m.content.startswith("🎖️ Captains"))
    assert note.count("(captain list)") == 2 and "On the captain list and in this queue: <@101>, <@102>" in note, note
    print("ADMIN CAPTAIN OK")


asyncio.run(main())
