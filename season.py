"""Seasons: how long one lasts, when the current one ends, the Golden Crown
(most wins in a season, one per mode) and the season reset itself - shared by
the /season_reset command and the automatic reset at the end of the countdown."""
import asyncio
import datetime
import logging

import discord

import alerts
import backup
import config
import database as db
import ea_stats
import leaderboard_utils
import mmr
import ui

MODES = (("rivals", "⚔️"), ("league", "🏆"))

log = logging.getLogger("ntf")

# One season reset per server at a time (NTF-028): the automatic reset and an
# admin's Reset Season button can't both run, and the second one finds the
# season number already moved on and does nothing.
_reset_locks: dict = {}


def resetting(guild_id: int) -> bool:
    """True while a season reset is running for this server."""
    lock = _reset_locks.get(guild_id)
    return bool(lock and lock.locked())


def _now():
    return datetime.datetime.utcnow()


def _parse(text):
    try:
        return datetime.datetime.fromisoformat(text)
    except (TypeError, ValueError):
        return None


def ensure_started(guild_id: int):
    """A server that has never had a season clock gets one starting now, as
    Season 1. Only the clock is set - nobody's stats are touched."""
    cfg = db.get_guild_config(guild_id) or {}
    if not _parse(cfg.get("season_started_at")):
        db.set_season_boundary(guild_id)
    if not cfg.get("season_number"):
        db.upsert_guild_config(guild_id, season_number=1)


def info(guild_id: int):
    """{"number", "start", "end", "seconds_left"} for this server's current
    season, or None if its clock hasn't been started yet."""
    cfg = db.get_guild_config(guild_id) or {}
    start = _parse(cfg.get("season_started_at"))
    if not start:
        return None
    days = cfg.get("season_days") or config.LEGACY_SEASON_LENGTH_DAYS   # saved when the season started
    end = start + datetime.timedelta(days=days)
    return {
        "number": cfg.get("season_number") or 1,
        "start": start,
        "end": end,
        "seconds_left": (end - _now()).total_seconds(),
    }


def countdown_line(guild_id: int):
    """"Season 2 · ends 24 February 2027 (in 60 days)" using Discord's own
    date stamps, which every member sees in their own time zone and which
    count down by themselves without the message being edited."""
    season = info(guild_id)
    if not season:
        return None
    stamp = int(season["end"].replace(tzinfo=datetime.timezone.utc).timestamp())
    return f"**Season {season['number']}** · ends <t:{stamp}:D> (<t:{stamp}:R>)"


# Last season's top 3 on each leaderboard (Founder, 18 Dec 2026): the crown is
# for 1st only; 2nd and 3rd get medals.
CROWNS = {1: ("👑", "Golden Crown"), 2: ("🥈", "Silver Medal"), 3: ("🥉", "Bronze Medal")}
PLACE_WORDS = {1: "1st", 2: "2nd", 3: "3rd"}


def _crown_key(mode: str, place: int) -> str:
    return f"crown_{mode}_id" if place == 1 else f"crown_{mode}_{place}_id"


def crown_holder(guild_id: int, mode: str, place: int = 1):
    """discord_id of last season's Golden (1), Silver (2) or Bronze (3)
    Crown winner in this mode, or None."""
    cfg = db.get_guild_config(guild_id) or {}
    return cfg.get(_crown_key(mode, place))


def crown_place(guild_id: int, mode: str, discord_id: int):
    """1, 2 or 3 if this player holds a crown from last season in this mode."""
    cfg = db.get_guild_config(guild_id) or {}
    for place in CROWNS:
        if discord_id and cfg.get(_crown_key(mode, place)) == discord_id:
            return place
    return None


def crown_marks(guild_id: int, mode: str) -> dict:
    """discord_id -> 👑 / 🥈 / 🥉 for last season's crown holders in this mode."""
    cfg = db.get_guild_config(guild_id) or {}
    return {cfg[_crown_key(mode, p)]: CROWNS[p][0] for p in CROWNS if cfg.get(_crown_key(mode, p))}


def crown_line(place: int, mode: str, season_no=None) -> str:
    """"👑 Golden Crown — 1st on the Rivals leaderboard last season"."""
    emoji, name = CROWNS[place]
    when = f"in Season {season_no}" if season_no else "last season"
    return f"{emoji} {name} — {PLACE_WORDS[place]} on the {mode.title()} leaderboard {when}"


def golden_fields(guild_id: int, number: int):
    """Use the same eligibility and tie-breakers as the live boards."""
    awards = (
        ("👟 Golden Boot", ea_stats.golden_boot, "goals", "goals"),
        ("🅰️ Golden Playmaker", ea_stats.playmaker, "assists", "assists"),
        ("🧤 Golden Glove", ea_stats.golden_glove, "clean_sheets", "clean sheets"),
        ("🛡️ Golden Wall", ea_stats.golden_wall, "tackles", "tackles won"),
        ("🌟 Golden Ball", ea_stats.golden_ball, "motm", "MOTM"),
    )
    fields = []
    has_winners = False
    for kind, label in (("ntf", "NTF"), ("division", "Division")):
        lines = []
        for name, rank, stat, unit in awards:
            board = rank(guild_id, season=number, limit=1, kind=kind)
            if board:
                has_winners = True
                winner = board[0]
                result = f"<@{winner['discord_id']}> · {winner[stat]} {unit}"
            else:
                result = "No qualifier"
            lines.append(f"**{name}** — {result}")
        fields.append((f"Golden Awards · {label}", "\n".join(lines)))
    return fields, has_winners


async def run_reset(bot, guild: discord.Guild, expected_number: int = None):
    """Ends the season: archives both ladders' top 5 and the Golden Crown
    winners, resets everyone's MMR and records, removes past sessions, clears
    session-history and starts the next season's clock. Returns a short
    summary dict, or None if nothing changed (a session is still running, a
    reset is already happening, or the season it was asked to end has
    already ended). Takes a database backup first."""
    lock = _reset_locks.setdefault(guild.id, asyncio.Lock())
    if lock.locked():
        return None
    async with lock:
        return await _run_reset_locked(bot, guild, expected_number)


async def _run_reset_locked(bot, guild: discord.Guild, expected_number):
    guild_id = guild.id
    session_cog = bot.get_cog("SessionCog")
    if session_cog and any(s["guild_id"] == guild_id for s in session_cog.active_sessions.values()):
        return None
    queue_cog = bot.get_cog("QueueCog")
    if queue_cog and any(m.get("starting") for m in getattr(queue_cog, "state", {}).get(guild_id, {}).values()):
        return None  # a queue is turning into a session right now; try again next time

    ensure_started(guild_id)
    cfg = db.get_guild_config(guild_id) or {}
    number = cfg.get("season_number") or 1
    if expected_number is not None and number != expected_number:
        return None  # that season was already ended by another reset

    # a copy of everything as it was, before anything is reset
    try:
        await asyncio.to_thread(backup.make_backup, "pre-season-reset")
    except Exception:
        log.exception("backup before the season %s reset failed in guild %s - resetting anyway", number, guild_id)
        await alerts.notify_admins(guild, f"⚠️ The backup before the Season {number} reset failed. The reset went ahead; check the server's disk space.")

    # this season's top 3 on each leaderboard: Golden Crown, Silver and Bronze Medal
    podium = {mode: db.season_podium(guild_id, mode) for mode, _emoji in MODES}
    crowns = {mode: (podium[mode][0] if podium[mode] else None) for mode, _emoji in MODES}

    archive_id = cfg.get("season_archive_channel_id")
    archive_channel = guild.get_channel(archive_id) if archive_id else None
    if archive_channel:
        embed = discord.Embed(title=f"🏅 Season {number} Ended — Rivals & League Reset", color=ui.accent("neutral"))
        for mode, emoji in MODES:
            crown_lines = [
                f"{CROWNS[place][0]} **{CROWNS[place][1]}** — <@{p['discord_id']}> — {p['mmr']} MMR ({p['wins']}W-{p['losses']}L)"
                for place, p in enumerate(podium[mode], start=1)
            ] or ["*nobody played a game*"]
            embed.add_field(name=f"{emoji} {mode.title()} — top 3 on the leaderboard", value="\n".join(crown_lines), inline=False)
            top5 = db.mode_leaderboard(guild_id, mode, limit=5)
            lines = [
                f"`{i}.` <@{p['discord_id']}> — {p['mmr']} MMR ({p['wins']}W-{p['losses']}L)"
                for i, p in enumerate(top5, start=1)
            ] or ["*no players tracked yet*"]
            embed.add_field(name=f"{emoji} {mode.title()} Top 5", value="\n".join(lines), inline=False)
        try:
            fields, _ = await asyncio.to_thread(golden_fields, guild_id, number)
            for name, value in fields:
                embed.add_field(name=name, value=value, inline=False)
        except Exception:
            log.exception("Golden Awards failed for season %s in guild %s", number, guild_id)
            await alerts.notify_admins(guild, f"Golden Awards unavailable. After reset, try /golden_awards season:{number}.")
        try:
            await archive_channel.send(**ui.send_kwargs("season_archive", embed))
        except discord.HTTPException:
            # the backup and the saved season records still hold the final standings
            log.exception("season %s archive post failed in guild %s", number, guild_id)
            await alerts.notify_admins(guild, f"⚠️ Season {number} ended but its archive post failed. Its final records are saved (Season menu on profiles).")

    else:
        await alerts.notify_admins(guild, f"Season {number} archive channel missing. Check /ntf_setup and use /golden_awards after reset.")

    # this season's final records and crowns are kept for the profile Season menu
    db.archive_season(guild_id, number, {mode: (crowns[mode]["discord_id"] if crowns[mode] else None) for mode, _e in MODES},
                      {mode: [p["discord_id"] for p in podium[mode]] for mode, _e in MODES})

    clubs_reset = 0
    for mode, _emoji in MODES:
        db.reset_mode_leaderboard(guild_id, mode)
        clubs_reset += db.reset_club_records(guild_id, mode)
    db.set_season_boundary(guild_id)
    sessions_removed = db.reset_sessions(guild_id)
    db.upsert_guild_config(
        guild_id,
        season_number=number + 1,
        season_warned=0,
        **{_crown_key(mode, place): (podium[mode][place - 1]["discord_id"] if len(podium[mode]) >= place else None)
           for mode, _e in MODES for place in CROWNS},
    )

    # session-history starts empty for the new season too; the season
    # archive (the season winners) is never touched. In the background -
    # clearing a long channel can take a while.
    history_id = cfg.get("history_channel_id")
    history_channel = guild.get_channel(history_id) if history_id else None
    if history_channel:
        bot_id = bot.user.id

        async def _clear_history():
            try:
                await history_channel.purge(limit=None, check=lambda m: m.author.id == bot_id)
            except discord.HTTPException:
                pass

        asyncio.create_task(_clear_history())

    await leaderboard_utils.refresh_leaderboard_channel(bot, guild)
    return {"ended": number, "clubs_reset": clubs_reset, "sessions_removed": sessions_removed, "crowns": crowns, "podium": podium}
