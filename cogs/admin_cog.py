import asyncio
import os
import time

import discord
from discord import app_commands
from discord.ext import commands
from typing import Literal

import alerts
import backup
import config
import database as db
import mmr
import mmr as mmr_module  # alias used specifically where a local variable/param would shadow the plain `mmr` name
import voice_utils
import leaderboard_utils
import season
import ui


class ConfirmSeasonResetView(discord.ui.View):
    def __init__(self, bot, guild_id: int):
        super().__init__(timeout=30)
        self.bot = bot
        self.guild_id = guild_id

    @discord.ui.button(label="Yes, reset the season", style=discord.ButtonStyle.danger, emoji="⚠️")
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button):
        # Acknowledge IMMEDIATELY, before any of the slower Discord API work
        # below (the archive post, the leaderboard refresh). Discord only
        # gives an interaction ~3 seconds before its token expires if
        # nothing responds to it first - if that work is slow (or, as
        # happened, hits a rate limit), the token dies and the final
        # confirmation silently fails even though the actual reset (a plain
        # DB call with no dependency on the token) already went through.
        # Deferring buys a much longer window - edit_original_response stays
        # valid for several minutes afterward, not just ~3 seconds.
        await interaction.response.defer(ephemeral=True)

        already_running = season.resetting(interaction.guild_id)
        result = None if already_running else await season.run_reset(self.bot, interaction.guild)
        if result is None:
            reason = (
                "A season reset is already running." if already_running else
                "A session is still running. End it first, then run the season reset again."
            )
            await interaction.edit_original_response(content=f"{reason} Nothing was changed.", view=None)
            return
        crowns = ", ".join(
            f"{mode.title()}: <@{winner['discord_id']}>" for mode, winner in result["crowns"].items() if winner
        ) or "nobody (no games were won)"
        await interaction.edit_original_response(
            content=f"✅ **Season {result['ended']} reset** — every player's MMR (both Rivals and League) is back to "
                    f"{config.STARTING_MMR} with a clean record. Season {result['ended']}'s {result['sessions_removed']} session(s) "
                    f"and {result['clubs_reset']} club result(s) are kept in its history (pick it from the Season menu on a profile). 👑 Golden Crown (1st on the leaderboard): {crowns}. "
                    f"Season {result['ended'] + 1} has started and ends in {config.SEASON_LENGTH_DAYS} days.",
            view=None,
        )

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(content="Cancelled — no changes made.", view=None)


def hidden_rebuild_preview(guild_id: int):
    """Replays every real result through the skill-based hidden MMR.
    Returns (values, embeds): values to apply, and one preview embed per mode
    listing each real player's hidden MMR now -> rebuilt. Nothing is changed."""
    values = mmr_module.replay_hidden(db.hidden_history(guild_id))
    embeds = []
    for mode in ("rivals", "league"):
        rows = []
        for (pid, m), (rating, games) in values.items():
            if m != mode or pid <= 0:
                continue
            now = db.balance_rating(guild_id, pid, mode)
            rows.append((rating, pid, now, games))
        if not rows:
            continue
        rows.sort(reverse=True)
        lines = [f"`{i:>2}.` <@{pid}> {now} → **{rating}** ({rating - now:+d}) · {games} games"
                 for i, (rating, pid, now, games) in enumerate(rows, start=1)]
        body = ""
        for ln in lines:
            if len(body) + len(ln) + 1 > 3900:
                body += f"\n…and {len(lines) - body.count(chr(10)) - 1} more"
                break
            body += ("\n" if body else "") + ln
        embed = discord.Embed(title=f"🔒 Hidden MMR rebuild preview — {mode.title()}", description=body, color=ui.accent(mode))
        embed.set_footer(text=f"{len(rows)} players · now → rebuilt (change) · ordered by rebuilt value. Nothing has changed yet.")
        embeds.append(embed)
    return values, embeds


class ConfirmHiddenRebuildView(discord.ui.View):
    def __init__(self, admin_id: int):
        super().__init__(timeout=300)
        self.admin_id = admin_id

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.admin_id:
            await interaction.response.send_message("Only the admin who ran this can confirm it.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Apply rebuilt hidden MMR", style=discord.ButtonStyle.danger, emoji="🔒")
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer(ephemeral=True)
        session_cog = interaction.client.get_cog("SessionCog")
        if session_cog and any(s["guild_id"] == interaction.guild_id for s in session_cog.active_sessions.values()):
            await interaction.edit_original_response(content="A session is running. Apply this after it ends. Nothing was changed.", view=None)
            return
        try:
            await asyncio.to_thread(backup.make_backup, "pre-hidden-rebuild")
        except Exception:
            await interaction.edit_original_response(content="⚠️ The backup failed, so nothing was changed. Check the server's disk space.", view=None)
            return
        # worked out again now, so any result reported since the preview is included
        values = mmr_module.replay_hidden(db.hidden_history(interaction.guild_id))
        count = db.apply_hidden_rebuild(interaction.guild_id, values)
        await alerts.notify_admins(interaction.guild, f"🔒 <@{interaction.user.id}> rebuilt hidden MMR from match history ({count} player rows). A backup was taken first.")
        await interaction.edit_original_response(
            content=f"✅ Hidden MMR rebuilt for {count} player rows (a backup was taken first). Teams are balanced on the new values from the next session. "
                    f"Visible MMR, wins, losses and the leaderboard are unchanged.", view=None)

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(content="Cancelled — no changes made.", view=None)


class AdminCog(commands.Cog):
    """Club name pool + captain whitelist + result overrides.
    Everything here is scoped to the server you run it in, and requires
    Manage Server permission."""

    def __init__(self, bot):
        self.bot = bot

    club_group = app_commands.Group(name="club", description="Manage this server's pool of club names used for team VCs")
    captain_group = app_commands.Group(name="captain", description="Manage this server's captain whitelist")
    na_group = app_commands.Group(name="na", description="Manage this server's NA whitelist - keeps NA players together on a team")
    ghost_group = app_commands.Group(name="ghost", description="Manage this server's ghost whitelist - lets them move between VCs freely during a session")
    girl_group = app_commands.Group(name="girl", description="Manage this server's girl whitelist - keeps them together on the same team")

    # ------------------------------------------------------------- one-time setup
    @app_commands.command(name="ntf_setup", description="[Admin] Create this server's permanent NTF channels and post the queue panel")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def ntf_setup(self, interaction: discord.Interaction):
        # creating several channels can take longer than Discord's 3 seconds
        await interaction.response.defer(ephemeral=True)
        guild = interaction.guild
        cfg = db.get_guild_config(guild.id) or {}

        queue_channel = guild.get_channel(cfg.get("queue_channel_id")) if cfg.get("queue_channel_id") else None
        queue_channel_is_new = queue_channel is None
        if queue_channel is None:
            queue_channel = await voice_utils.create_queue_channel(guild)

        leaderboard_channel = guild.get_channel(cfg.get("leaderboard_channel_id")) if cfg.get("leaderboard_channel_id") else None
        if leaderboard_channel is None:
            leaderboard_channel = await voice_utils.create_leaderboard_channel(guild)

        history_channel = guild.get_channel(cfg.get("history_channel_id")) if cfg.get("history_channel_id") else None
        if history_channel is None:
            history_channel = await voice_utils.create_history_channel(guild)

        admin_log_channel = guild.get_channel(cfg.get("admin_log_channel_id")) if cfg.get("admin_log_channel_id") else None
        if admin_log_channel is None:
            admin_log_channel = await voice_utils.create_admin_log_channel(guild)

        season_archive_channel = guild.get_channel(cfg.get("season_archive_channel_id")) if cfg.get("season_archive_channel_id") else None
        if season_archive_channel is None:
            season_archive_channel = await voice_utils.create_season_archive_channel(guild)

        tier_channel = guild.get_channel(cfg.get("tier_channel_id")) if cfg.get("tier_channel_id") else None
        if tier_channel is None:
            tier_channel = await voice_utils.create_tier_list_channel(guild)

        db.upsert_guild_config(
            guild.id,
            tier_channel_id=tier_channel.id,
            queue_channel_id=queue_channel.id,
            leaderboard_channel_id=leaderboard_channel.id,
            history_channel_id=history_channel.id,
            admin_log_channel_id=admin_log_channel.id,
            season_archive_channel_id=season_archive_channel.id,
        )

        if queue_channel_is_new:
            queue_cog = self.bot.get_cog("QueueCog")
            if queue_cog:
                await queue_cog.ensure_panel_in_channel(guild, queue_channel)

        season.ensure_started(guild.id)  # so the countdown shows straight away, not on the next clock tick
        await leaderboard_utils.refresh_leaderboard_channel(self.bot, guild)
        ea_cog = self.bot.get_cog("EACog")
        if ea_cog:
            await ea_cog.refresh_tier_channel(guild)

        await interaction.followup.send(
            f"✅ NTF is set up for this server — {queue_channel.mention}, "
            f"{leaderboard_channel.mention}, {tier_channel.mention}, {history_channel.mention}, {admin_log_channel.mention}, and "
            f"{season_archive_channel.mention} are ready. "
            f"⚠️ **One manual step needed**: {admin_log_channel.mention} is hidden from everyone by default since "
            f"Discord has no automatic way to detect who has admin permissions — go into that channel's settings "
            f"and give your staff/mod role permission to view it. These channels (and your "
            f"clubs/captains/leaderboard) are separate per server, so other servers NTF is in won't see this data.",
            ephemeral=True,
        )

    # ------------------------------------------------------------------ clubs
    @club_group.command(name="add", description="Add a club name to this server's random pool")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def club_add(self, interaction: discord.Interaction, name: str):
        db.add_club(interaction.guild_id, name.strip())
        await interaction.response.send_message(f"✅ Added club **{name}** to this server's pool.", ephemeral=True)

    @club_group.command(name="remove", description="Remove a club name from this server's pool")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def club_remove(self, interaction: discord.Interaction, name: str):
        db.remove_club(interaction.guild_id, name.strip())
        await interaction.response.send_message(f"🗑️ Removed **{name}**.", ephemeral=True)

    @club_group.command(name="list", description="List all club names stored for this server")
    async def club_list(self, interaction: discord.Interaction):
        clubs = db.list_clubs(interaction.guild_id)
        if not clubs:
            await interaction.response.send_message("No clubs stored yet for this server. Use `/club add`.", ephemeral=True)
            return
        await interaction.response.send_message("📋 **Club pool:**\n" + "\n".join(f"• {c}" for c in clubs), ephemeral=True)

    @club_group.command(name="purge_history", description="[Admin] Permanently wipe a club's match history (e.g. old test/placeholder names)")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def club_purge_history(self, interaction: discord.Interaction, name: str):
        deleted = db.purge_club_history(interaction.guild_id, name)
        if deleted == 0:
            await interaction.response.send_message(f"No history found for **{name}** — nothing to purge.", ephemeral=True)
            return
        await interaction.response.send_message(
            f"🧹 Purged **{name}**'s match history ({deleted} record(s) removed). "
            f"It'll no longer show up in `/club_stats` or its autocomplete. "
            f"If it's still in your club pool, use `/club remove` separately to take it out of rotation too.",
            ephemeral=True,
        )

    @club_purge_history.autocomplete("name")
    async def club_purge_history_autocomplete(self, interaction: discord.Interaction, current: str):
        names = db.get_all_known_club_names(interaction.guild_id)
        matches = [n for n in names if current.lower() in n.lower()]
        return [app_commands.Choice(name=n, value=n) for n in matches[:25]]

    # ---------------------------------------------------------------- captains
    @captain_group.command(name="add", description="Whitelist a player so they auto-become a captain in this server")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def captain_add(self, interaction: discord.Interaction, member: discord.Member):
        db.ensure_player(interaction.guild_id, member.id, member.display_name)
        db.set_captain(interaction.guild_id, member.id, True)
        await interaction.response.send_message(f"🎖️ {member.mention} is now a whitelisted captain in this server.", ephemeral=True)

    @captain_group.command(name="remove", description="Remove a player from this server's captain whitelist")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def captain_remove(self, interaction: discord.Interaction, member: discord.Member):
        db.set_captain(interaction.guild_id, member.id, False)
        await interaction.response.send_message(f"Removed {member.mention} from the captain whitelist.", ephemeral=True)

    @captain_group.command(name="list", description="List all whitelisted captains in this server")
    async def captain_list(self, interaction: discord.Interaction):
        caps = db.get_captains(interaction.guild_id)
        if not caps:
            await interaction.response.send_message("No captains whitelisted yet in this server.", ephemeral=True)
            return
        lines = []
        for c in caps:
            rivals_mmr = db.get_player_mode_stats(interaction.guild_id, c["discord_id"], "rivals")["mmr"]
            league_mmr = db.get_player_mode_stats(interaction.guild_id, c["discord_id"], "league")["mmr"]
            lines.append(f"• <@{c['discord_id']}> (Rivals {rivals_mmr} / League {league_mmr})")
        await interaction.response.send_message("🎖️ **Captain whitelist:**\n" + "\n".join(lines), ephemeral=True)

    # ---------------------------------------------------------------- NA whitelist
    @na_group.command(name="add", description="Mark a player as NA - the draft will try to keep NA players on the same team")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def na_add(self, interaction: discord.Interaction, member: discord.Member):
        db.ensure_player(interaction.guild_id, member.id, member.display_name)
        db.set_na(interaction.guild_id, member.id, True)
        await interaction.response.send_message(f"🌎 {member.mention} is now marked NA in this server.", ephemeral=True)

    @na_group.command(name="remove", description="Remove a player from the NA whitelist")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def na_remove(self, interaction: discord.Interaction, member: discord.Member):
        db.set_na(interaction.guild_id, member.id, False)
        await interaction.response.send_message(f"Removed {member.mention} from the NA whitelist.", ephemeral=True)

    @na_group.command(name="list", description="List all NA-whitelisted players in this server")
    async def na_list(self, interaction: discord.Interaction):
        na_players = db.get_na_players(interaction.guild_id)
        if not na_players:
            await interaction.response.send_message("No NA players whitelisted yet in this server.", ephemeral=True)
            return
        lines = [f"• <@{p['discord_id']}>" for p in na_players]
        await interaction.response.send_message("🌎 **NA whitelist:**\n" + "\n".join(lines), ephemeral=True)

    # ---------------------------------------------------------------- ghost whitelist
    @ghost_group.command(name="add", description="Mark a player as a ghost - free VC movement during sessions, no roster/session-control access")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def ghost_add(self, interaction: discord.Interaction, member: discord.Member):
        db.ensure_player(interaction.guild_id, member.id, member.display_name)
        db.set_ghost(interaction.guild_id, member.id, True)
        await interaction.response.send_message(f"👻 {member.mention} is now a ghost in this server.", ephemeral=True)

    @ghost_group.command(name="remove", description="Remove a player from the ghost whitelist")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def ghost_remove(self, interaction: discord.Interaction, member: discord.Member):
        db.set_ghost(interaction.guild_id, member.id, False)
        await interaction.response.send_message(f"Removed {member.mention} from the ghost whitelist.", ephemeral=True)

    @ghost_group.command(name="list", description="List all ghost-whitelisted players in this server")
    async def ghost_list(self, interaction: discord.Interaction):
        ghosts = db.get_ghosts(interaction.guild_id)
        if not ghosts:
            await interaction.response.send_message("No ghosts whitelisted yet in this server.", ephemeral=True)
            return
        lines = [f"• <@{p['discord_id']}>" for p in ghosts]
        await interaction.response.send_message("👻 **Ghost whitelist:**\n" + "\n".join(lines), ephemeral=True)

    # ---------------------------------------------------------------- girl whitelist
    @girl_group.command(name="add", description="Mark a player as girl-whitelisted - the draft will try to keep them on the same team")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def girl_add(self, interaction: discord.Interaction, member: discord.Member):
        db.ensure_player(interaction.guild_id, member.id, member.display_name)
        db.set_girl(interaction.guild_id, member.id, True)
        await interaction.response.send_message(f"🎀 {member.mention} is now girl-whitelisted in this server.", ephemeral=True)

    @girl_group.command(name="remove", description="Remove a player from the girl whitelist")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def girl_remove(self, interaction: discord.Interaction, member: discord.Member):
        db.set_girl(interaction.guild_id, member.id, False)
        await interaction.response.send_message(f"Removed {member.mention} from the girl whitelist.", ephemeral=True)

    @girl_group.command(name="list", description="List all girl-whitelisted players in this server")
    async def girl_list(self, interaction: discord.Interaction):
        girls = db.get_girls(interaction.guild_id)
        if not girls:
            await interaction.response.send_message("No girl-whitelisted players yet in this server.", ephemeral=True)
            return
        lines = [f"• <@{p['discord_id']}>" for p in girls]
        await interaction.response.send_message("🎀 **Girl whitelist:**\n" + "\n".join(lines), ephemeral=True)

    # ---------------------------------------------------------------- overrides
    @app_commands.command(name="admin_fix_mmr", description="Manually set a player's MMR in one mode in this server (corrections only)")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def admin_fix_mmr(self, interaction: discord.Interaction, member: discord.Member, mode: Literal["rivals", "league"], mmr: int):
        db.ensure_player(interaction.guild_id, member.id, member.display_name)
        db.set_mode_mmr(interaction.guild_id, member.id, mode, mmr)
        await interaction.response.send_message(f"Set {member.mention}'s **{mode}** MMR to {mmr}.", ephemeral=True)
        await leaderboard_utils.refresh_leaderboard_channel(self.bot, interaction.guild)

    async def _keeper_credit(self, interaction, member, match_id, add):
        number = match_id.strip().removeprefix("#")
        if not number.isascii() or not number.isdigit() or len(number) > 18 or int(number) < 1:
            return await interaction.response.send_message("Choose a match or enter its NTF number.", ephemeral=True)
        match_id = int(number)
        try:
            db.correct_keeper_credit(interaction.guild_id, match_id, member.id, interaction.user.id, add)
        except ValueError as exc:
            return await interaction.response.send_message(str(exc), ephemeral=True)
        action = "Added" if add else "Deducted"
        await interaction.response.send_message(
            f"{action} one clean sheet for {member.mention} in NTF match #{match_id}.", ephemeral=True)

    @app_commands.command(name="add_clean_sheet", description="[Admin] Add a goalkeeper clean sheet for one reported NTF match")
    @app_commands.guild_only()
    @app_commands.checks.has_permissions(manage_guild=True)
    @app_commands.describe(match_id="Select member first, then search by club, date, score or NTF match number")
    async def add_clean_sheet(self, interaction: discord.Interaction, member: discord.Member, match_id: str):
        await self._keeper_credit(interaction, member, match_id, True)

    @app_commands.command(name="deduct_clean_sheet", description="[Admin] Deduct a goalkeeper clean sheet for one reported NTF match")
    @app_commands.guild_only()
    @app_commands.checks.has_permissions(manage_guild=True)
    @app_commands.describe(match_id="Select member first, then search by club, date, score or NTF match number")
    async def deduct_clean_sheet(self, interaction: discord.Interaction, member: discord.Member, match_id: str):
        await self._keeper_credit(interaction, member, match_id, False)

    async def _keeper_choices(self, interaction, current, add):
        if not interaction.guild_id or not interaction.permissions.manage_guild:
            return []
        member = getattr(interaction.namespace, "member", None)
        if not getattr(member, "id", None):
            return []
        rows = await asyncio.to_thread(db.match_history, interaction.guild_id, member.id,
                                       add=add, search=current, limit=25)
        return [app_commands.Choice(name=db.match_label(r), value=str(r["mid"])) for r in rows]

    @add_clean_sheet.autocomplete("match_id")
    async def add_keeper_choices(self, interaction: discord.Interaction, current: str):
        return await self._keeper_choices(interaction, current, True)

    @deduct_clean_sheet.autocomplete("match_id")
    async def deduct_keeper_choices(self, interaction: discord.Interaction, current: str):
        return await self._keeper_choices(interaction, current, False)

    @app_commands.command(name="match_history", description="Show recent NTF results or a player's imported goalkeeper appearances")
    @app_commands.guild_only()
    @app_commands.checks.has_permissions(manage_guild=True)
    @app_commands.describe(member="Only show this player's linked goalkeeper appearances")
    async def match_history(self, interaction: discord.Interaction, member: discord.Member = None):
        rows = await asyncio.to_thread(db.match_history, interaction.guild_id, member.id if member else None)
        header = f"Keeper appearances for {member.mention}" if member else "Recent NTF results"
        lines = [f"**{header}** (UTC)"]
        for row in rows:
            label = discord.utils.escape_markdown(db.match_label(row))
            if member:
                label += " · Credited" if row["clean_sheet"] else " · No credit"
            lines.append(label)
        if not rows:
            lines.append("No linked goalkeeper games found. Check the EA link and import." if member
                         else "No reported matches found.")
        await interaction.response.send_message("\n".join(lines), ephemeral=True,
                                                allowed_mentions=discord.AllowedMentions.none())

    @app_commands.command(name="add_wins", description="[Admin] Add wins to a player's record in one mode, adjusting their MMR to match")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def add_wins(self, interaction: discord.Interaction, member: discord.Member, mode: Literal["rivals", "league"], amount: int):
        db.ensure_player(interaction.guild_id, member.id, member.display_name)
        stats = db.get_player_mode_stats(interaction.guild_id, member.id, mode)
        old_mmr = stats["mmr"]
        new_mmr = mmr_module.simulate_correction(old_mmr, abs(amount), "win", +1)
        db.set_mode_mmr(interaction.guild_id, member.id, mode, new_mmr)
        new_wins = db.add_mode_wins(interaction.guild_id, member.id, mode, amount)
        await leaderboard_utils.refresh_leaderboard_channel(self.bot, interaction.guild)
        await interaction.response.send_message(
            f"➕ Added {abs(amount)} **{mode}** win(s) to {member.mention}. New win count: **{new_wins}**. "
            f"MMR adjusted {old_mmr} → **{new_mmr}** to match.",
            ephemeral=True,
        )

    @app_commands.command(name="add_losses", description="[Admin] Add losses to a player's record in one mode, adjusting their MMR to match")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def add_losses(self, interaction: discord.Interaction, member: discord.Member, mode: Literal["rivals", "league"], amount: int):
        db.ensure_player(interaction.guild_id, member.id, member.display_name)
        stats = db.get_player_mode_stats(interaction.guild_id, member.id, mode)
        old_mmr = stats["mmr"]
        new_mmr = mmr_module.simulate_correction(old_mmr, abs(amount), "loss", -1)
        db.set_mode_mmr(interaction.guild_id, member.id, mode, new_mmr)
        new_losses = db.add_mode_losses(interaction.guild_id, member.id, mode, amount)
        await leaderboard_utils.refresh_leaderboard_channel(self.bot, interaction.guild)
        await interaction.response.send_message(
            f"➕ Added {abs(amount)} **{mode}** loss(es) to {member.mention}. New loss count: **{new_losses}**. "
            f"MMR adjusted {old_mmr} → **{new_mmr}** to match.",
            ephemeral=True,
        )

    @app_commands.command(name="deduct_wins", description="[Admin] Deduct wins from a player's record in one mode, adjusting their MMR to match")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def deduct_wins(self, interaction: discord.Interaction, member: discord.Member, mode: Literal["rivals", "league"], amount: int):
        db.ensure_player(interaction.guild_id, member.id, member.display_name)
        stats = db.get_player_mode_stats(interaction.guild_id, member.id, mode)
        old_mmr = stats["mmr"]
        new_mmr = mmr_module.simulate_correction(old_mmr, abs(amount), "win", -1)
        db.set_mode_mmr(interaction.guild_id, member.id, mode, new_mmr)
        new_wins = db.deduct_mode_wins(interaction.guild_id, member.id, mode, amount)
        await leaderboard_utils.refresh_leaderboard_channel(self.bot, interaction.guild)
        await interaction.response.send_message(
            f"➖ Deducted {abs(amount)} **{mode}** win(s) from {member.mention}. New win count: **{new_wins}**. "
            f"MMR adjusted {old_mmr} → **{new_mmr}** to match.",
            ephemeral=True,
        )

    @app_commands.command(name="deduct_losses", description="[Admin] Deduct losses from a player's record in one mode, adjusting their MMR to match")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def deduct_losses(self, interaction: discord.Interaction, member: discord.Member, mode: Literal["rivals", "league"], amount: int):
        db.ensure_player(interaction.guild_id, member.id, member.display_name)
        stats = db.get_player_mode_stats(interaction.guild_id, member.id, mode)
        old_mmr = stats["mmr"]
        new_mmr = mmr_module.simulate_correction(old_mmr, abs(amount), "loss", +1)
        db.set_mode_mmr(interaction.guild_id, member.id, mode, new_mmr)
        new_losses = db.deduct_mode_losses(interaction.guild_id, member.id, mode, amount)
        await leaderboard_utils.refresh_leaderboard_channel(self.bot, interaction.guild)
        await interaction.response.send_message(
            f"➖ Deducted {abs(amount)} **{mode}** loss(es) from {member.mention}. New loss count: **{new_losses}**. "
            f"MMR adjusted {old_mmr} → **{new_mmr}** to match.",
            ephemeral=True,
        )

    @app_commands.command(name="deduct_mmr", description="[Admin] Deduct a set amount of MMR from a player in one mode (e.g. for a ban)")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def deduct_mmr(self, interaction: discord.Interaction, member: discord.Member, mode: Literal["rivals", "league"], amount: int):
        db.ensure_player(interaction.guild_id, member.id, member.display_name)
        stats = db.get_player_mode_stats(interaction.guild_id, member.id, mode)
        current = stats["mmr"]
        new_mmr = max(0, current - abs(amount))
        db.set_mode_mmr(interaction.guild_id, member.id, mode, new_mmr)
        await leaderboard_utils.refresh_leaderboard_channel(self.bot, interaction.guild)
        await interaction.response.send_message(
            f"➖ Deducted {abs(amount)} **{mode}** MMR from {member.mention}. New MMR: **{new_mmr}**.",
            ephemeral=True,
        )

    @app_commands.command(name="end_vc", description="[Admin] Pick the voice channel everyone is moved into when a session ends")
    @app_commands.describe(channel="Leave empty to stop moving people at the end")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def end_vc(self, interaction: discord.Interaction, channel: discord.VoiceChannel = None):
        """When a session ends (finished or ended early), everyone still in its
        calls is moved here before the calls are deleted (Founder, 28 Nov 2026)."""
        if channel is None:
            db.upsert_guild_config(interaction.guild_id, end_vc_id=None)
            await interaction.response.send_message(
                "Done — when a session ends, its calls just close (nobody is moved).", ephemeral=True
            )
            return
        db.upsert_guild_config(interaction.guild_id, end_vc_id=channel.id)
        await interaction.response.send_message(
            f"Done — when a session ends, everyone still in its calls is moved to {channel.mention}. "
            f"Make sure the bot can see that channel and has Move Members there.",
            ephemeral=True,
        )

    @app_commands.command(name="ntf_status", description="[Admin] Privately check the bot: sessions, queues, backups and recent errors")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def ntf_status(self, interaction: discord.Interaction):
        """NTF-031: a quick health check, only visible to the admin who asks."""
        guild_id = interaction.guild_id
        embed = discord.Embed(title="🩺 NTF status", color=ui.accent("neutral"))
        up = int(time.time() - alerts.STARTED_AT)
        embed.description = f"Running for **{up // 3600}h {(up % 3600) // 60}m** · Season **{db.current_season(guild_id)}**"

        session_cog = self.bot.get_cog("SessionCog")
        sessions = [
            (sid, st) for sid, st in (session_cog.active_sessions.items() if session_cog else [])
            if st["guild_id"] == guild_id
        ]
        lines = [
            f"#{db.session_number(sid)} {st['mode'].title()} — round {st['current_round']}/{st['total_rounds']}"
            + (" · finishing" if st.get("finished") else "")
            for sid, st in sessions
        ]
        embed.add_field(name=f"Sessions running ({len(sessions)})", value="\n".join(lines) or "*none*", inline=False)

        queue_cog = self.bot.get_cog("QueueCog")
        qlines = []
        for mode in ("rivals", "league"):
            qs = queue_cog._mode_state(guild_id, mode) if queue_cog else {}
            state = (
                "paused" if qs.get("paused_by") else "starting" if qs.get("starting")
                else "counting down" if qs.get("countdown_task") else "waiting"
            )
            qlines.append(f"{mode.title()}: {len(qs.get('ready', []))}/{config.QUEUE_CAP[mode]} ready · {state}")
        embed.add_field(name="Queues", value="\n".join(qlines), inline=False)

        try:
            folder = backup.backup_dir()
            files = sorted((f for f in os.listdir(folder) if f.endswith(".db")), key=lambda f: os.path.getmtime(os.path.join(folder, f)))
            if files:
                age = int(time.time() - os.path.getmtime(os.path.join(folder, files[-1])))
                backup_text = f"Newest: `{files[-1]}` ({age // 3600}h {(age % 3600) // 60}m ago) · {len(files)} kept"
            else:
                backup_text = "⚠️ No backups yet"
        except OSError:
            backup_text = "⚠️ No backup folder yet"
        embed.add_field(name="Backups", value=backup_text, inline=False)

        recent = list(alerts.errors.recent)[-5:]
        err_lines = [f"<t:{int(t)}:R> {msg}" for t, msg in reversed(recent)]
        embed.add_field(
            name=f"Errors since start ({alerts.errors.count})",
            value=("\n".join(err_lines) or "*none*")[:1024],
            inline=False,
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(name="hidden_mmr", description="[Admin] Privately view hidden MMR - one player, or the top 25 in a mode")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def hidden_mmr(self, interaction: discord.Interaction, mode: Literal["rivals", "league"], member: discord.Member = None):
        def line(row):
            last = f"{row['last_season_mmr']}" if row.get("last_season_mmr") is not None else "—"
            return f"<@{row['discord_id']}> · hidden **{row['hidden_mmr']}** · last season {last} · this season {row['mmr']}"

        if member:
            db.ensure_player(interaction.guild_id, member.id, member.display_name)
            stats = db.get_player_mode_stats(interaction.guild_id, member.id, mode)
            stats["hidden_mmr"] = db.balance_rating(interaction.guild_id, member.id, mode)
            body = line(stats)
        else:
            rows = db.hidden_leaderboard(interaction.guild_id, mode)
            body = "\n".join(f"`{i:>2}.` {line(r)}" for i, r in enumerate(rows, start=1)) or "No players tracked yet."
        embed = discord.Embed(title=f"🔒 Hidden MMR — {mode.title()}", description=body[:4000], color=ui.accent("neutral"))
        embed.set_footer(text="Only you can see this. Hidden MMR is used to build fair teams and never resets.")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(name="hidden_mmr_set", description="[Admin] Set a player's hidden MMR in one mode (their visible MMR is not changed)")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def hidden_mmr_set(self, interaction: discord.Interaction, member: discord.Member, mode: Literal["rivals", "league"], value: int):
        db.ensure_player(interaction.guild_id, member.id, member.display_name)
        db.set_hidden_mmr(interaction.guild_id, member.id, mode, value)
        await interaction.response.send_message(
            f"🔒 {member.mention}'s hidden **{mode}** MMR is now **{max(0, value)}**. Their visible MMR and record are unchanged.",
            ephemeral=True,
        )

    @app_commands.command(name="hidden_mmr_rebuild", description="[Admin] Preview hidden MMR rebuilt from match history with the skill formula, then apply")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def hidden_mmr_rebuild(self, interaction: discord.Interaction):
        values, embeds = hidden_rebuild_preview(interaction.guild_id)
        if not embeds:
            await interaction.response.send_message("No recorded results to rebuild from yet.", ephemeral=True)
            return
        await interaction.response.send_message(
            content="🔒 **Preview only — nothing has changed.** This replays every recorded bot game (test sessions excluded) through "
                    "the skill-based hidden MMR: a team's chance of winning comes from both teams' hidden MMR, and results move "
                    "players by how surprising they were. Any hidden MMR set by hand with `/hidden_mmr_set` is replaced for "
                    "players with games. Visible MMR, records and the leaderboard are never touched. Press **Apply** to use it "
                    "(a backup is taken first).",
            embeds=embeds[:10], view=ConfirmHiddenRebuildView(interaction.user.id), ephemeral=True)

    @app_commands.command(name="register_everyone", description="[Admin] Add every current server member to the leaderboard at the starting MMR")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def register_everyone(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        guild = interaction.guild
        added = 0
        async for member in guild.fetch_members(limit=None):
            if member.bot:
                continue
            if db.get_player(guild.id, member.id) is None:
                db.ensure_player(guild.id, member.id, member.display_name)
                added += 1
            db.ensure_player_mode_stats(guild.id, member.id, "rivals")
            db.ensure_player_mode_stats(guild.id, member.id, "league")
        await leaderboard_utils.refresh_leaderboard_channel(self.bot, guild)
        await interaction.followup.send(
            f"✅ Added {added} new member(s) to both leaderboards at {config.STARTING_MMR} MMR. "
            f"Everyone else was already tracked.",
            ephemeral=True,
        )

    @app_commands.command(name="prune_left_members", description="[Admin] Remove tracked players who are no longer in this server")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def prune_left_members(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        guild = interaction.guild
        active_ids = set()
        async for member in guild.fetch_members(limit=None):
            active_ids.add(member.id)
        removed = db.prune_left_members(guild.id, active_ids)
        db.prune_left_members_mode_stats(guild.id, active_ids)
        await leaderboard_utils.refresh_leaderboard_channel(self.bot, guild)
        await interaction.followup.send(
            f"🧹 Removed {removed} player(s) who are no longer in this server. Their match/club history "
            f"stays intact for reference — only their leaderboard entries (both modes) were cleared.",
            ephemeral=True,
        )

    @app_commands.command(name="season_reset", description="[Admin] Reset every player's MMR and W-L back to the start for a new season")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def season_reset(self, interaction: discord.Interaction):
        await interaction.response.send_message(
            f"⚠️ This resets **every player's MMR in both Rivals and League** back to {config.STARTING_MMR} with a "
            f"clean win/loss record, AND wipes every **club's win/loss record** in both modes too. A snapshot of "
            f"both ladders' current top 5 will be posted to the season-archive channel first. Recent form, current "
            f"streak, best club, most-played-with, and club top-player will all start fresh from this point too. "
            f"**Every past session and its results are removed as well**, and the session-history channel is "
            f"cleared, so session numbers start again. The season winners in the season archive are kept. "
            f"This can't be undone. Continue?",
            view=ConfirmSeasonResetView(self.bot, interaction.guild_id),
            ephemeral=True,
        )

    @app_commands.command(name="debug_clear_test_data", description="[Admin] TEST ONLY: remove fake test-bot accounts from the leaderboard")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def debug_clear_test_data(self, interaction: discord.Interaction):
        removed = db.clear_test_players(interaction.guild_id)
        await leaderboard_utils.refresh_leaderboard_channel(self.bot, interaction.guild)
        await interaction.response.send_message(
            f"🧹 Removed {removed} fake test-bot account(s) from this server's leaderboard. "
            f"Real players were untouched.\n\n"
            f"Note: club win/loss records (`/club_stats`) may still include results from test "
            f"sessions, since those are tracked by club name rather than by player — worth "
            f"keeping in mind if you ran tests against your real club pool.",
            ephemeral=True,
        )

    @app_commands.command(name="debug_test_session", description="[Admin] TEST ONLY: start a session filled with fake players so you can test solo")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def debug_test_session(self, interaction: discord.Interaction, mode: Literal["rivals", "league"],
                                  second_tester: discord.Member = None, make_second_tester_captain: bool = False,
                                  start_on_bench: bool = False):
        guild = interaction.guild
        guild_id = guild.id
        cap = config.QUEUE_CAP[mode]

        if interaction.user.voice is None or interaction.user.voice.channel is None:
            await interaction.response.send_message(
                "Join any voice channel first — Discord can only drag players who are already connected, "
                "same as a real queue pop.",
                ephemeral=True,
            )
            return

        if second_tester and (second_tester.voice is None or second_tester.voice.channel is None):
            await interaction.response.send_message(
                f"{second_tester.mention} needs to join a voice channel first too, or they won't get dragged "
                f"into their team's VC.",
                ephemeral=True,
            )
            return

        # You fill one real seat; a second real account can optionally fill
        # another (useful for testing things that need two real Discord
        # users, like "captains can join any team's VC but regular players
        # can't move themselves"). Everything else is a synthetic test
        # account (negative IDs, guaranteed never to collide with a real
        # Discord snowflake) so the team-draft/round/MMR/close flow can run
        # without needing a full queue of real people.
        real_id = interaction.user.id
        db.ensure_player(guild_id, real_id, interaction.user.display_name)

        real_ids = [real_id]
        if second_tester:
            db.ensure_player(guild_id, second_tester.id, second_tester.display_name)
            real_ids.append(second_tester.id)

        fake_count = cap - len(real_ids)
        fake_ids = list(range(-1, -(fake_count + 1), -1))  # -1, -2, ... -fake_count
        for i, fid in enumerate(fake_ids, start=1):
            db.ensure_player(guild_id, fid, f"🤖 Test Bot {i}")

        players = []
        for pid in real_ids + fake_ids:
            p = db.get_player(guild_id, pid)
            if p:
                mode_stats = db.get_player_mode_stats(guild_id, pid, mode)
                players.append({**p, "mmr": mode_stats["mmr"], "wins": mode_stats["wins"], "losses": mode_stats["losses"]})

        # Testing BEING subbed in only works if you're an ordinary player: a
        # captain is tied to their team. So for start_on_bench you go to the
        # back of the list and are never picked as a captain (in memory only -
        # your real captain flag in the database is untouched).
        if start_on_bench:
            for p in players:
                if p["discord_id"] == real_id:
                    p["is_captain"] = 0
            players.sort(key=lambda p: p["discord_id"] == real_id)

        # Force the second tester to be treated as captain-eligible for the
        # draft - this is an in-memory-only override on the player dict
        # passed into team_balance, it does NOT touch their persistent
        # captain-whitelist flag in the database.
        if second_tester and make_second_tester_captain:
            for p in players:
                if p["discord_id"] == second_tester.id:
                    p["is_captain"] = 1
                    break

        session_cog = self.bot.get_cog("SessionCog")
        if not session_cog:
            await interaction.response.send_message("Session cog isn't loaded — can't start a test session.", ephemeral=True)
            return

        second_note = ""
        if second_tester:
            role_note = " (forced as a captain candidate)" if make_second_tester_captain else ""
            second_note = f" and {second_tester.mention}{role_note}"

        await interaction.response.send_message(
            f"🧪 Starting a **test {mode}** session — you{second_note} + {len(fake_ids)} fake test bots "
            f"({len(players)} total). As an admin you can report results for **either side** of every match "
            f"yourself. Fake players will show as broken mentions — that's expected.",
            ephemeral=True,
        )
        # test sessions announce in the admin log when there is one, so
        # "started"/"ended" messages don't land in whatever chat the command was typed in
        admin_log_id = (db.get_guild_config(guild.id) or {}).get("admin_log_channel_id")
        announce_id = admin_log_id if admin_log_id and guild.get_channel(admin_log_id) else interaction.channel_id
        session_id = await session_cog.start_session(guild, mode, players, announce_id, is_test=True)

        state = session_cog.active_sessions.get(session_id)
        if state and start_on_bench:
            # Only move you to the Bench if you explicitly asked to test
            # BEING pulled in as a sub. Leave this off (the default) to test
            # the OTHER side instead - clicking Add Sub as a captain/admin to
            # pull someone else in - since clicking that button doesn't
            # require you to be anywhere in particular, only having
            # permission to click it.
            assigned_team_id = None
            for team_id, info in state["teams"].items():
                if real_id in info["on_field"]:
                    assigned_team_id = team_id
                    break

            if assigned_team_id is not None:
                state["teams"][assigned_team_id]["on_field"].discard(real_id)
                db.set_member_role(assigned_team_id, real_id, "sub")
                bench_channel = guild.get_channel(state["bench_channel_id"])
                # We're intentionally un-rostering them for this test, so
                # explicitly re-open Bench access - normally a rostered
                # player is locked out of Bench once seated on a team.
                real_member = guild.get_member(real_id)
                if real_member:
                    await voice_utils.allow_member_in_channel(bench_channel, real_member, connect=True)
                await voice_utils.move_member_to_channel(guild, real_id, bench_channel)
                # same refresh every real roster change gets: Add sub button, round card, Sub Queue
                await session_cog._refresh_team_roster(session_id)
                await interaction.followup.send(
                    f"🪑 You've been moved to the Bench so you can test BEING subbed in — "
                    f"click **any team's** Add Sub button (as an admin, from any device/account) to pull "
                    f"yourself onto that team.",
                    ephemeral=True,
                )
        elif state:
            for team_id, info in state["teams"].items():
                if real_id in info["on_field"]:
                    await interaction.followup.send(
                        f"📍 You were drafted onto **{info['club_name']}**. As an admin you can click "
                        f"**any** team's Add Sub button right now to test pulling someone in — you don't "
                        f"need to be physically anywhere for that to work. If instead you want to test "
                        f"BEING pulled in as a sub, re-run this with `start_on_bench:True`.",
                        ephemeral=True,
                    )
                    break


async def setup(bot):
    await bot.add_cog(AdminCog(bot))
