"""EA friendly stats in Discord (18 Dec 2026). The logic is in ea_stats.py.

/ea_setup      [admin] makes the hidden inbox channel + webhook and gives the
               admin their "Send to NTF" bookmark
(listener)     reads what that bookmark posts into the inbox channel
/ea_import     [admin] the same from a saved copy of the EA page
/link_ea       links a member to their EA name (admins can link anyone)
/unlink_ea     removes a link
/golden_boot   most goals this season
/tier_list     S-D tiers this season (5+ counted games)
"""

import io
import logging

import discord
from discord import app_commands
from discord.ext import commands

import database as db
import ea_stats
import ui

log = logging.getLogger("ntf")
MAX_IMPORT_BYTES = 5_000_000
CREDIT = "Stats from EA FC friendlies, matched to NTF results"


def summary_text(s: dict) -> str:
    lines = [
        f"📊 **EA stats received** — {s['received']} friendlies on the page, {s['new']} new.",
        f"✅ {s['matched']} matched to NTF results" + (f" · ⏳ {s['waiting']} not matched yet" if s["waiting"] else ""),
    ]
    if s["waiting"]:
        lines.append("*Not matched = no NTF result with the same clubs and score around that time (a game outside NTF, "
                     "or a result reported later — it's retried every time stats are sent).*")
    if s["unlinked"]:
        names = ", ".join(s["unlinked"][:15]) + (" …" if len(s["unlinked"]) > 15 else "")
        lines.append(f"🔗 Not linked yet: {names} — they can use `/link_ea`.")
    if s["not_on_team"]:
        lines.append("⚠️ Linked but not on that NTF team (not counted): " + ", ".join(
            f"<@{d}> as {n}" for d, n in s["not_on_team"][:10]) + " — check `/link_ea` is right.")
    return "\n".join(lines)


class EACog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    # ------------------------------------------------------------------ setup
    @app_commands.command(name="ea_setup", description="[Admin] Set up EA friendly stats and get your 'Send to NTF' bookmark")
    @app_commands.describe(club_id="Your clubs' EA ids, separated by commas (e.g. 338654, 103917, 2528269)",
                           platform="Leave empty for PS5 / Xbox Series / PC")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def ea_setup(self, interaction: discord.Interaction, club_id: str, platform: str = None):
        await interaction.response.defer(ephemeral=True)
        guild = interaction.guild
        clubs = ea_stats.club_ids(club_id)
        if not clubs or not all(c.isdigit() for c in clubs) or len(clubs) > 6:
            await interaction.followup.send(
                "Club ids are numbers, separated by commas, like `338654, 103917, 2528269` (up to 6).", ephemeral=True)
            return
        club_id = ",".join(clubs)
        cfg = db.get_guild_config(guild.id) or {}
        channel = guild.get_channel(cfg.get("ea_inbox_channel_id") or 0)
        try:
            if channel is None:
                overwrites = {
                    guild.default_role: discord.PermissionOverwrite(view_channel=False),
                    guild.me: discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True,
                                                          manage_webhooks=True, attach_files=True),
                }
                channel = await guild.create_text_channel("ea-stats-inbox", overwrites=overwrites,
                                                          topic="NTF reads EA stats sent here. Admins only.")
            webhook = None
            for existing in await channel.webhooks():
                if existing.id == cfg.get("ea_webhook_id"):
                    webhook = existing
            if webhook is None:
                webhook = await channel.create_webhook(name="Send to NTF")
        except discord.HTTPException:
            log.exception("EA setup failed in guild %s", guild.id)
            await interaction.followup.send(
                "I couldn't make the inbox channel or its webhook. Give the bot **Manage Channels** and "
                "**Manage Webhooks**, then run `/ea_setup` again.", ephemeral=True)
            return
        db.upsert_guild_config(guild.id, ea_club_id=club_id, ea_platform=platform or ea_stats.DEFAULT_PLATFORM,
                               ea_inbox_channel_id=channel.id, ea_webhook_id=webhook.id)
        code = ea_stats.bookmarklet(webhook.url, clubs, platform, self.bot.user.id)
        steps = (
            f"✅ EA stats are set up for {len(clubs)} club(s): **{', '.join(clubs)}**. Sent stats go to {channel.mention} "
            "(hidden from players).\n\n"
            "**Make your Send to NTF button (once, on your PC, in Chrome):**\n"
            "1. Open the attached file and copy everything in it.\n"
            "2. Right-click your bookmarks bar → **Add page**.\n"
            "3. Name: **Send to NTF**. URL: paste. Save.\n\n"
            "**After each game night:** click **Send to NTF** (it opens your club's EA page), then click it again "
            "on that page. It reads every club's page and NTF confirms in the inbox channel. (If EA won't let it read "
            "them all at once, it opens each club's page in turn: click it once more on each.)\n\n"
            "Changing clubs later: run `/ea_setup` again and replace the bookmark with the new file.\n\n"
            "⚠️ The file is your private link to the inbox. Don't share it. Running `/ea_setup` again keeps the same link."
        )
        if not self.bot.intents.message_content:
            steps += ("\n\nℹ️ Turn on **Message Content Intent** for the bot in the Discord Developer Portal "
                      "(Bot page) so NTF can always read what the button sends.")
        await interaction.followup.send(
            steps, file=discord.File(io.BytesIO(code.encode()), filename="send_to_ntf_bookmark.txt"), ephemeral=True)

    # ------------------------------------------------------------------ receiving stats
    async def _import(self, guild_id: int, data: bytes) -> str:
        try:
            summary = ea_stats.import_games(guild_id, data)
        except ValueError:
            return ("⚠️ That isn't EA match data. Open your club's EA page (the **Send to NTF** button does it), "
                    "wait for the text to load, then send it again.")
        return summary_text(summary)

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if message.guild is None or message.webhook_id is None:
            return
        cfg = db.get_guild_config(message.guild.id) or {}
        if message.channel.id != cfg.get("ea_inbox_channel_id") or message.webhook_id != cfg.get("ea_webhook_id"):
            return
        attachment = next((a for a in message.attachments if a.filename.endswith((".json", ".txt"))), None)
        if attachment is None or attachment.size > MAX_IMPORT_BYTES:
            return
        try:
            reply = await self._import(message.guild.id, await attachment.read())
        except Exception:
            log.exception("EA import failed in guild %s", message.guild.id)
            reply = "⚠️ Something went wrong reading those stats. Nothing was changed — try again, or use `/ea_import`."
        try:
            await message.reply(reply, mention_author=False)
        except discord.HTTPException:
            pass

    @app_commands.command(name="ea_import", description="[Admin] Send EA stats from a saved copy of your club's EA page")
    @app_commands.describe(file="Your club's EA page saved with Ctrl+S")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def ea_import(self, interaction: discord.Interaction, file: discord.Attachment):
        if file.size > MAX_IMPORT_BYTES:
            await interaction.response.send_message("That file is too big to be EA's match page.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        await interaction.followup.send(await self._import(interaction.guild_id, await file.read()), ephemeral=True)

    # ------------------------------------------------------------------ linking
    @app_commands.command(name="link_ea", description="Link your EA FC name so your goals, assists and ratings count")
    @app_commands.describe(ea_name="Your name exactly as it shows in EA FC", member="[Admin] link someone else")
    async def link_ea(self, interaction: discord.Interaction, ea_name: str, member: discord.Member = None):
        target = member or interaction.user
        if target.id != interaction.user.id and not interaction.user.guild_permissions.manage_guild:
            await interaction.response.send_message("Only admins can link someone else.", ephemeral=True)
            return
        ea_name = ea_name.strip()
        if not ea_name or len(ea_name) > 40:
            await interaction.response.send_message("Type your EA name exactly as it shows in the game.", ephemeral=True)
            return
        taken = db.ea_set_link(interaction.guild_id, target.id, ea_name)
        if taken:
            await interaction.response.send_message(
                f"**{ea_name}** is already linked to <@{taken}>. If that's wrong, ask an admin.", ephemeral=True)
            return
        who = "Your" if target.id == interaction.user.id else f"{target.mention}'s"
        await interaction.response.send_message(
            f"🔗 {who} EA name is now **{ea_name}**. Friendlies count once they're sent to NTF and matched to "
            "an NTF game you played.", ephemeral=True)

    @app_commands.command(name="unlink_ea", description="Remove an EA name link")
    @app_commands.describe(member="[Admin] unlink someone else")
    async def unlink_ea(self, interaction: discord.Interaction, member: discord.Member = None):
        target = member or interaction.user
        if target.id != interaction.user.id and not interaction.user.guild_permissions.manage_guild:
            await interaction.response.send_message("Only admins can unlink someone else.", ephemeral=True)
            return
        removed = db.ea_remove_link(interaction.guild_id, target.id)
        await interaction.response.send_message("🔗 Unlinked." if removed else "No EA name was linked.", ephemeral=True)

    # ------------------------------------------------------------------ boards
    @app_commands.command(name="golden_boot", description="Most goals this season in NTF friendlies (EA stats)")
    async def golden_boot(self, interaction: discord.Interaction):
        board = ea_stats.golden_boot(interaction.guild_id)
        season_no = db.current_season(interaction.guild_id)
        if not board:
            await interaction.response.send_message(
                "No goals counted yet this season. Stats arrive when an admin sends them after a game night, "
                "and players need `/link_ea`.", ephemeral=True)
            return
        medals = ["🥇", "🥈", "🥉"]
        lines = [
            f"{medals[i] if i < 3 else f'**{i + 1}.**'} <@{r['discord_id']}> — **{r['goals']}** goals · "
            f"{r['assists']} assists · {r['games']} games"
            for i, r in enumerate(board)
        ]
        embed = discord.Embed(title=f"👟 Golden Boot — Season {season_no}", description="\n".join(lines),
                              color=ui.accent("neutral"))
        embed.set_footer(text=CREDIT + ". Ties: assists, then goals per game.")
        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="tier_list", description="S to D tiers this season from EA match ratings (5+ games)")
    async def tier_list(self, interaction: discord.Interaction):
        tiers, short = ea_stats.tier_list(interaction.guild_id)
        season_no = db.current_season(interaction.guild_id)
        if not tiers:
            await interaction.response.send_message(
                f"Nobody has {ea_stats.TIER_MIN_GAMES} counted games yet this season, so there's no tier list yet.",
                ephemeral=True)
            return
        embed = discord.Embed(title=f"🏅 Tier List — Season {season_no}", color=ui.accent("neutral"))
        for letter, players in tiers.items():
            if not players:
                continue
            embed.add_field(name=f"{letter} tier", inline=False, value="\n".join(
                f"<@{p['discord_id']}> — ⭐ {p['avg_rating'] if p['avg_rating'] is not None else '–'} · "
                f"{p['win_rate']}% wins · {p['games']} games" for p in players)[:1024])
        if short:
            embed.add_field(name=f"Not ranked yet (under {ea_stats.TIER_MIN_GAMES} games)", inline=False,
                            value=", ".join(f"<@{d}> ({g})" for d, g in short[:20])[:1024])
        embed.set_footer(text=CREDIT + ". Ratings are compared within each position, so defenders "
                                       "and keepers are judged fairly.")
        await interaction.response.send_message(embed=embed)


async def setup(bot):
    await bot.add_cog(EACog(bot))
