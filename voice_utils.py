"""
All the guild-channel plumbing: creating the session category, the locked
team voice channels, the bench, each game's public and captains-only channels - plus moving members around.

Split out from the cogs so the Discord-API-shaped code is in one place.
"""

import asyncio
import discord
import config


async def create_named_category(guild: discord.Guild, name: str):
    """A session uses several categories (one for the Bench, one per game) -
    see the layout note in config.py."""
    return await guild.create_category(name=name[:100])


def _ghost_overwrites(guild, ghost_ids, overwrites):
    """Ghosts get the same free-roaming Move Members access every captain has
    on the team calls and the Bench (voice mobility only - no say over rosters
    or results). Added last, so a ghost who is also playing keeps it."""
    for uid in ghost_ids:
        member = guild.get_member(uid)
        if member:
            overwrites[member] = discord.PermissionOverwrite(view_channel=True, connect=True, move_members=True)


def _admin_roles(guild):
    """Every server role with Manage Server - the same permission the bot's
    admin commands and the captains' panel accept. Roles with the full
    Administrator permission already pass every channel lock, and bot-managed
    roles are left alone."""
    return [
        role for role in getattr(guild, "roles", ())
        if role.permissions.manage_guild and not role.permissions.administrator and not role.managed
    ]


def _admin_voice_overwrites(guild, overwrites):
    """Manage Server admins get the same voice mobility as captains on every
    session call and the Bench: see it, join it (even when full), move people
    (Founder, 12 Dec 2026: admins should be able to do what captains can)."""
    for role in _admin_roles(guild):
        overwrites[role] = discord.PermissionOverwrite(view_channel=True, connect=True, move_members=True)


async def create_team_voice_channel(guild, category, club_name, member_ids, captain_ids, user_limit, channel_name=None,
                                    ghost_ids=(), position=None):
    """Locked to user_limit (the mode's team cap). Regular members can connect but are still subject
    to that cap like anyone else. Captains get Move Members too, not just
    Connect - Discord's own voice channel user-limit specifically exempts
    anyone with Move Members on that channel, so this is what actually lets
    a captain join a "full" VC (their own team's or any other team's).
    Everything is set in the one create call (no follow-up permission edits),
    and `position` puts it in place inside its game's category straight away."""
    overwrites = {
        guild.default_role: discord.PermissionOverwrite(view_channel=True, connect=False),
        guild.me: discord.PermissionOverwrite(view_channel=True, connect=True, move_members=True, mute_members=True),
    }
    for uid in member_ids:
        member = guild.get_member(uid)
        if member:
            overwrites[member] = discord.PermissionOverwrite(view_channel=True, connect=True)
    for uid in captain_ids:
        member = guild.get_member(uid)
        if member:
            overwrites[member] = discord.PermissionOverwrite(view_channel=True, connect=True, move_members=True)
    _admin_voice_overwrites(guild, overwrites)
    _ghost_overwrites(guild, ghost_ids, overwrites)

    extra = {} if position is None else {"position": position}
    channel = await guild.create_voice_channel(
        name=channel_name or club_name,
        category=category,
        user_limit=user_limit,
        overwrites=overwrites,
        **extra,
    )
    return channel


async def create_bench_channel(guild, category, captain_ids, ghost_ids=(), locked_ids=(), hidden=False):
    """Bench: visible + joinable by everyone, with NO player cap at all
    (user_limit=0 is Discord's "unlimited"). Captains, ghosts and Manage
    Server admins additionally get Move Members so they can drag people.
    Since 12 Dec 2026 nobody is locked out of it, players already on a team
    included: console Discord shows neither hidden nor locked channels, and
    a seated player sitting in the Bench can never be pulled as a sub anyway
    (SessionCog._bench_waiting leaves anyone on a team in any session out).
    locked_ids and hidden are kept for older callers only and should be left empty/False."""
    overwrites = {
        guild.default_role: discord.PermissionOverwrite(view_channel=True, connect=not hidden),
        guild.me: discord.PermissionOverwrite(view_channel=True, connect=True, move_members=True, mute_members=True),
    }
    for uid in captain_ids:
        member = guild.get_member(uid)
        if member:
            overwrites[member] = discord.PermissionOverwrite(view_channel=True, connect=True, move_members=True)
    _admin_voice_overwrites(guild, overwrites)
    _ghost_overwrites(guild, ghost_ids, overwrites)
    for uid in locked_ids:
        member = guild.get_member(uid)
        if member:
            overwrites[member] = discord.PermissionOverwrite(view_channel=True, connect=False)
    channel = await guild.create_voice_channel(
        name=config.BENCH_CHANNEL_NAME,
        category=category,
        user_limit=0,
        overwrites=overwrites,
    )
    return channel


async def create_read_only_text_channel(guild, category, name):
    """Everyone can see it, only the bot can post - used for a game's public
    match channel (rosters + Watch buttons) and the public sub queue."""
    overwrites = {
        guild.default_role: discord.PermissionOverwrite(view_channel=True, send_messages=False),
        guild.me: discord.PermissionOverwrite(view_channel=True, send_messages=True),
    }
    return await guild.create_text_channel(name=name, category=category, overwrites=overwrites)


async def create_private_text_channel(guild, category, name, member_ids=()):
    """Hidden from everyone but the bot and the server's admins.
    Used for a game's captains channel - the two captains playing that game
    are let in round by round (see SessionCog._sync_captains_access); the
    first round's two can be let in by the create call itself (member_ids).
    Admins: every role with Manage Server is let in, because that's the same
    permission the captains' panel buttons accept (is_captain_or_admin).
    Before 12 Dec 2026 only roles with the full Administrator permission
    could see the channel, so Manage Server admins could press the buttons
    but couldn't reach them (Founder: admins should be able to use the
    captains' panel too)."""
    overwrites = {
        guild.default_role: discord.PermissionOverwrite(view_channel=False, send_messages=False),
        guild.me: discord.PermissionOverwrite(view_channel=True, send_messages=True),
    }
    for role in _admin_roles(guild):
        overwrites[role] = discord.PermissionOverwrite(view_channel=True, send_messages=True)
    for uid in member_ids:
        member = guild.get_member(uid)
        if member:
            overwrites[member] = discord.PermissionOverwrite(view_channel=True, send_messages=True)
    return await guild.create_text_channel(name=name, category=category, overwrites=overwrites)


async def create_leaderboard_channel(guild):
    """Permanent, read-only, top-level - holds the one live-updated leaderboard message."""
    overwrites = {
        guild.default_role: discord.PermissionOverwrite(view_channel=True, send_messages=False),
        guild.me: discord.PermissionOverwrite(view_channel=True, send_messages=True),
    }
    channel = await guild.create_text_channel(
        name=config.LEADERBOARD_CHANNEL_NAME,
        overwrites=overwrites,
    )
    return channel


async def create_history_channel(guild):
    """Permanent, read-only, top-level - a running feed where each completed
    session's winner gets posted as its own message, building up a
    permanent log over time (unlike the leaderboard channel, which edits
    one message in place)."""
    overwrites = {
        guild.default_role: discord.PermissionOverwrite(view_channel=True, send_messages=False),
        guild.me: discord.PermissionOverwrite(view_channel=True, send_messages=True),
    }
    channel = await guild.create_text_channel(
        name=config.HISTORY_CHANNEL_NAME,
        overwrites=overwrites,
    )
    return channel


async def create_admin_log_channel(guild):
    """Permanent, top-level, hidden from @everyone by default - a running
    audit trail of every button click during a session (who reported what
    score, who used a sub/transfer/removal/reassignment, who marked a match
    live). Discord has no built-in "anyone with Manage Server" channel
    overwrite, so this only denies @everyone and grants the bot - the
    server owner needs to separately give their own staff/admin role
    permission to view it, the same one-time manual step as setting up any
    other private channel."""
    overwrites = {
        guild.default_role: discord.PermissionOverwrite(view_channel=False),
        guild.me: discord.PermissionOverwrite(view_channel=True, send_messages=True),
    }
    channel = await guild.create_text_channel(
        name=config.ADMIN_LOG_CHANNEL_NAME,
        overwrites=overwrites,
    )
    return channel


async def create_season_archive_channel(guild):
    """Permanent, read-only, top-level - a running feed of season-end
    snapshots. Every time /season_reset is confirmed (for either mode),
    the top 5 of BOTH ladders gets posted here as a permanent record
    before the reset wipes the live leaderboard."""
    overwrites = {
        guild.default_role: discord.PermissionOverwrite(view_channel=True, send_messages=False),
        guild.me: discord.PermissionOverwrite(view_channel=True, send_messages=True),
    }
    channel = await guild.create_text_channel(
        name=config.SEASON_ARCHIVE_CHANNEL_NAME,
        overwrites=overwrites,
    )
    return channel


async def create_tier_list_channel(guild):
    """Permanent, read-only, top-level - holds the live NTF tier list: one
    message per season, edited every time EA stats are sent."""
    overwrites = {
        guild.default_role: discord.PermissionOverwrite(view_channel=True, send_messages=False),
        guild.me: discord.PermissionOverwrite(view_channel=True, send_messages=True, embed_links=True),
    }
    return await guild.create_text_channel(name=config.TIER_LIST_CHANNEL_NAME, overwrites=overwrites)


async def create_queue_channel(guild):
    """Permanent, top-level - holds the NTF queue panel. Read-only aside from
    the bot so it stays a clean, clutter-free entry point (all interaction
    happens through buttons, nobody needs to type here)."""
    overwrites = {
        guild.default_role: discord.PermissionOverwrite(view_channel=True, send_messages=False),
        guild.me: discord.PermissionOverwrite(view_channel=True, send_messages=True),
    }
    channel = await guild.create_text_channel(
        name=config.QUEUE_CHANNEL_NAME,
        overwrites=overwrites,
    )
    return channel


async def move_member_to_channel(guild: discord.Guild, user_id: int, channel: discord.VoiceChannel):
    """
    Discord only lets a bot move members who are ALREADY connected to a
    voice channel somewhere in the guild - it cannot force someone who is
    not in voice at all to join one. Make sure players hop into any voice
    channel before the queue pops.

    Returns (success: bool, reason: str | None) - the reason is only set on
    failure, so callers can surface exactly why a drag didn't happen instead
    of a generic silent failure.
    """
    member = guild.get_member(user_id)
    if member is None:
        return False, "that user isn't in the bot's member cache for this server"
    if member.voice is None or member.voice.channel is None:
        return False, "the bot doesn't see them connected to any voice channel right now"
    try:
        await member.move_to(channel)
        return True, None
    except discord.Forbidden:
        return False, "the bot is missing Move Members permission for that channel"
    except discord.HTTPException as e:
        return False, f"Discord API error ({e.status}): {e.text}"


async def set_spectator_mute(guild: discord.Guild, user_id: int, muted: bool = True):
    member = guild.get_member(user_id)
    if member is None:
        return False
    try:
        await member.edit(mute=muted)
        return True
    except discord.HTTPException:
        return False


async def allow_member_in_channel(channel: discord.VoiceChannel, member: discord.Member, connect=True):
    """Best-effort - never raises. If the bot lacks Manage Roles (or any
    other permission issue), this returns False instead of crashing the
    caller partway through a sub/spectate flow. The bot's own Move Members
    permission on the channel is often enough to drag someone in regardless,
    so a failure here shouldn't block the rest of the operation."""
    try:
        await channel.set_permissions(member, view_channel=True, connect=connect)
        return True
    except discord.HTTPException:
        return False


async def teardown_session_category(guild, category: discord.CategoryChannel):
    """Deletes a session category and everything in it. The channels are
    deleted together rather than one after another (each delete is its own
    Discord call, and a League session has ten of them), then the emptied
    category. Never raises."""
    async def _delete(ch):
        try:
            await ch.delete(reason="Pro Clubs session ended")
        except discord.HTTPException:
            pass

    await asyncio.gather(*(_delete(ch) for ch in list(category.channels)))
    try:
        await category.delete(reason="Pro Clubs session ended")
    except discord.HTTPException:
        pass
