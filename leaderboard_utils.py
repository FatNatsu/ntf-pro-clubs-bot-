import discord

import database as db
import mmr
import ui


def build_leaderboard_embed(rows, highlight_id=None, title="🏆 NTF Leaderboard", start_rank=1, colour=None,
                            crown_id=None, header=None, crowns=None):
    """crowns: discord_id -> 👑 / 🥈 / 🥉 for last season's crown holders in
    this mode (crown_id alone marks just a 👑). header: a line shown above the
    table (the season countdown)."""
    crowns = dict(crowns or {})
    if crown_id and crown_id not in crowns:
        crowns[crown_id] = "👑"
    lines = []
    for i, p in enumerate(rows, start=start_rank):
        # no G-S+ rank letters since 18 Dec 2026 (Founder): the leaderboard is a
        # plain 1, 2, 3...; letters belong to the tier list (S/A/B/C/D) only
        marker = "➡️ " if highlight_id and p["discord_id"] == highlight_id else ""
        crown = f" {crowns[p['discord_id']]}" if p["discord_id"] in crowns else ""
        lines.append(
            f"{marker}`{i:>2}.` <@{p['discord_id']}>{crown} — **{p['mmr']}** MMR ({p['wins']}W-{p['losses']}L)"
        )
    body = "\n".join(lines) if lines else "No players tracked yet — get a session going!"
    embed = discord.Embed(
        title=title,
        description=f"{header}\n\n{body}" if header else body,
        color=colour if colour is not None else discord.Color.gold(),
    )
    return embed


async def _refresh_one_mode_leaderboard(guild: discord.Guild, channel: discord.TextChannel, cfg: dict, mode: str):
    """Edits (or creates) the persistent leaderboard message for one
    specific mode. Rivals and League each get their own message in the
    same #leaderboard channel, tracked independently."""
    rows = db.mode_leaderboard(guild.id, mode, 10)
    import season  # here, not at the top: season.py imports this module
    embed = build_leaderboard_embed(
        rows, title=f"🏆 NTF {mode.title()} Leaderboard", colour=ui.accent(mode),
        crowns=season.crown_marks(guild.id, mode), header=season.countdown_line(guild.id),
    )
    embed.set_footer(text=f"👑 Golden Crown · 🥈 Silver · 🥉 Bronze = last season's top 3 · /leaderboard mode:{mode} shows your own rank")

    message_id_key = f"leaderboard_message_id_{mode}"
    message = None
    message_id = cfg.get(message_id_key)
    if message_id:
        try:
            message = await channel.fetch_message(message_id)
        except (discord.NotFound, discord.HTTPException):
            message = None

    # The banner sits on the first leaderboard only (Rivals), so the channel
    # opens with one header strip instead of two identical ones. A message
    # posted before banners existed has no picture attached, so it keeps its
    # plain look rather than pointing at an image that isn't there.
    banner = "leaderboard" if mode == "rivals" else None
    if message:
        try:
            if banner and getattr(message, "attachments", None):
                await message.edit(**ui.edit_kwargs(banner, embed))
            else:
                await message.edit(embed=embed)
            return
        except discord.HTTPException:
            pass

    if banner:
        message = await channel.send(**ui.send_kwargs(banner, embed))
    else:
        message = await channel.send(embed=embed)
    db.upsert_guild_config(guild.id, **{message_id_key: message.id})


async def refresh_leaderboard_channel(bot, guild: discord.Guild):
    """Edits (or creates) TWO persistent leaderboard messages - one for
    Rivals, one for League - in the guild's permanent #leaderboard channel,
    set up via /ntf_setup. Each mode's message is tracked and updated
    independently of the other."""
    cfg = db.get_guild_config(guild.id)
    if not cfg or not cfg.get("leaderboard_channel_id"):
        return
    channel = guild.get_channel(cfg["leaderboard_channel_id"])
    if channel is None:
        return

    for mode in ("rivals", "league"):
        await _refresh_one_mode_leaderboard(guild, channel, cfg, mode)
        cfg = db.get_guild_config(guild.id)  # re-fetch so the second mode sees any message_id just written
