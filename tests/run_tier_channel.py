"""The live tier list channel (18 Dec 2026): /ntf_setup's 📊 ntf-tier-list
channel holds one tier list message per season, edited in place after every
stats send; a new season gets a new message and the old one stays."""
import sys, os, asyncio
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "cogs"))
src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "run_sessions.py")).read().rsplit("asyncio.run(league())", 1)[0]
exec(src)
import cogs.ea_cog as E
import ea_stats
import voice_utils


async def main():
    g = fakes.Guild(7300)
    tier = await voice_utils.create_tier_list_channel(g)
    assert tier.name == config.TIER_LIST_CHANNEL_NAME and tier.category_id is None          # top level, like the others
    assert tier.overwrites["everyone"].k == {"view_channel": True, "send_messages": False}  # read-only
    db.upsert_guild_config(g.id, tier_channel_id=tier.id)
    cog = E.EACog(fakes.Bot(g))

    # nobody ranked yet: a placeholder telling players to link
    assert await cog.refresh_tier_channel(g)
    assert len(tier.messages) == 1 and "/link_ea" in tier.messages[0].embeds[0].description
    first = tier.messages[0]

    # ranked players: the same message is edited, not a new one
    fake = {"S": [{"discord_id": 5, "games": 6, "avg_ps": 0.9, "avg_rating": 8.1, "win_rate": 67}],
            "A": [], "B": [], "C": [], "D": []}
    real = ea_stats.tier_list
    ea_stats.tier_list = lambda gid, *a, **k: (fake, [(9, 2)])
    try:
        assert await cog.refresh_tier_channel(g)
        assert tier.messages == [first] and first.embeds[0].fields[0][0] == "S tier"
        assert "<@5>" in first.embeds[0].fields[0][1] and "+0.90" in first.embeds[0].fields[0][1]
        assert "<@9> (2)" in first.embeds[0].fields[1][1]

        # a new season: a new message; last season's stays as its final tier list
        db.upsert_guild_config(g.id, season_number=db.current_season(g.id) + 1)
        assert await cog.refresh_tier_channel(g)
        assert len(tier.messages) == 2 and tier.messages[0] is first
        assert f"Season {db.current_season(g.id)}" in tier.messages[1].embeds[0].title

        # the message was deleted by hand: a new one is posted
        await tier.messages[1].delete()
        assert await cog.refresh_tier_channel(g) and len(tier.messages) == 2
    finally:
        ea_stats.tier_list = real
    print("TIER CHANNEL OK")


asyncio.run(main())
