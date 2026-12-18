"""EA friendly stats in Discord (18 Dec 2026). The logic is in ea_stats.py.

/ea_setup      [admin] makes the hidden inbox channel + webhook and gives the
               admin their "Send to NTF" bookmark
(listener)     reads what that bookmark posts into the inbox channel
/ea_import     [admin] the same from a saved copy of the EA page
/link_ea       links a member to their EA name (admins can link anyone, and
               move a name someone else claimed)
/unlink_ea     removes a link
/ea_links      [admin] who's linked to what, with a warning on suspect links
/golden_boot   most goals this season, in NTF games or division games
/golden_playmaker most assists this season, in NTF games or division games
/golden_glove  most clean sheets in goal this season, in NTF games or division games
/golden_wall   most tackles won as a defender this season, in NTF games or division games
/golden_ball   most Man of the Match awards this season, in NTF games or division games
/tier_list     S-D tiers this season (5+ counted games), from Performance Score
(live tier list: kept in the 📊 ntf-tier-list channel /ntf_setup makes, one message per season)
/performance_mmr [admin] Performance Score MMR top-ups on (or practice mode)
"""
import leaderboard_utils

import io
import logging
from typing import Literal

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
        f"📊 **EA stats received** — {s['received']} games, {s['new']} new"
        + (f" ({s['new'] - s.get('division_new', 0)} friendlies, {s['division_new']} division)." if s.get("division_new") else "."),
        f"✅ {s['matched']} matched to NTF results" + (f" · ⏳ {s['waiting']} not matched yet" if s["waiting"] else "")
        + (f" · 🏟️ {s['division_new']} new division games" if s.get("division_new") else ""),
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


def _ps(value):
    return "–" if value is None else f"{value:+.2f}"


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
            "on that page. It reads every club's friendlies, division league and playoff pages. If it can send them to "
            "Discord, NTF confirms in the inbox channel. EA's page usually blocks that, so instead it saves one file "
            "(check Downloads): run `/ea_import` and attach it. On a phone, run the bookmark by typing **Send to NTF** "
            "in Chrome's address bar and tapping the ⭐ suggestion.\n\n"
            "Changing clubs later: run `/ea_setup` again and replace the bookmark with the new file.\n\n"
            "⚠️ The file is your private link to the inbox. Don't share it. Running `/ea_setup` again keeps the same link."
        )
        if not self.bot.intents.message_content:
            steps += ("\n\nℹ️ Turn on **Message Content Intent** for the bot in the Discord Developer Portal "
                      "(Bot page) so NTF can always read what the button sends.")
        await interaction.followup.send(
            steps, file=discord.File(io.BytesIO(code.encode()), filename="send_to_ntf_bookmark.txt"), ephemeral=True)

    # ------------------------------------------------------------------ receiving stats
    async def _import(self, guild, data: bytes, kind: str = "friendly") -> str:
        try:
            summary = ea_stats.import_games(guild.id, data, kind)
        except ValueError:
            return ("⚠️ That isn't EA match data. Open your club's EA page (the **Send to NTF** button does it), "
                    "wait for the text to load, then send it again.")
        await self._post_performance(guild, summary["performance"])
        if summary["matched"]:
            await self.refresh_tier_channel(guild)
        return summary_text(summary)

    async def _post_performance(self, guild, sessions):
        """Each game's Performance Score top-ups: in the session history
        channel when they're applied, or in the admin log as practice mode
        ("would have") while /performance_mmr is off."""
        if not sessions:
            return
        cfg = db.get_guild_config(guild.id) or {}
        applied = any(s["applied"] for s in sessions)
        channel = guild.get_channel((cfg.get("history_channel_id") if applied else cfg.get("admin_log_channel_id")) or 0)
        for s in sessions:
            totals = {}
            for discord_id, ps, delta in s["entries"]:
                t = totals.setdefault(discord_id, [0, 0.0, 0])
                t[0] += delta; t[1] += ps; t[2] += 1
            ranked = sorted(totals.items(), key=lambda kv: -kv[1][1] / kv[1][2])
            lines = ", ".join(
                f"<@{d}> {'+' if t[0] >= 0 else ''}{t[0]}" for d, t in ranked)
            head = (f"📈 **Performance — Session #{s['session_no']}** ({s['mode'].title()}): "
                    if s["applied"] else
                    f"🧪 **Practice mode — Session #{s['session_no']}** ({s['mode'].title()}), not applied. MMR would have moved: ")
            if channel:
                try:
                    await channel.send((head + lines)[:1900])
                except discord.HTTPException:
                    pass
        if applied:
            try:
                await leaderboard_utils.refresh_leaderboard_channel(self.bot, guild)
            except Exception:
                log.exception("leaderboard refresh after performance top-ups failed")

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
            reply = await self._import(message.guild, await attachment.read())
        except Exception:
            log.exception("EA import failed in guild %s", message.guild.id)
            reply = "⚠️ Something went wrong reading those stats. Nothing was changed — try again, or use `/ea_import`."
        try:
            await message.reply(reply, mention_author=False)
        except discord.HTTPException:
            pass

    @app_commands.command(name="ea_import", description="[Admin] Send EA stats from a saved copy of your club's EA page")
    @app_commands.describe(file="Your club's EA page saved with Ctrl+S",
                           kind="Which EA page it is (friendlies unless you saved a league or playoff page)")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def ea_import(self, interaction: discord.Interaction, file: discord.Attachment,
                        kind: Literal["friendly", "league", "playoff"] = "friendly"):
        if file.size > MAX_IMPORT_BYTES:
            await interaction.response.send_message("That file is too big to be EA's match page.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        await interaction.followup.send(await self._import(interaction.guild, await file.read(), kind), ephemeral=True)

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
        is_admin = interaction.user.guild_permissions.manage_guild
        taken = db.ea_set_link(interaction.guild_id, target.id, ea_name)
        if taken and not is_admin:
            await interaction.response.send_message(
                f"**{ea_name}** is already linked to <@{taken}>. If that's wrong, an admin has been told and can fix it.",
                ephemeral=True)
            await self._admin_note(interaction.guild, (
                f"🔗 <@{target.id}> tried to link EA name **{ea_name}**, but it's linked to <@{taken}>. If it's theirs, "
                f"fix it with `/link_ea ea_name:{ea_name} member:@them`."))
            return
        moved = ""
        if taken:  # an admin fixing a wrong link: move the name over
            db.ea_set_link(interaction.guild_id, target.id, ea_name, force=True)
            moved = f" (moved from <@{taken}>)"
        who = "Your" if target.id == interaction.user.id else f"{target.mention}'s"
        await interaction.response.send_message(
            f"🔗 {who} EA name is now **{ea_name}**{moved}. Games already sent this season count straight away; "
            "new ones count once they're sent to NTF.", ephemeral=True)
        await self.refresh_tier_channel(interaction.guild)  # their games already sent count now

    async def _admin_note(self, guild, text):
        cfg = db.get_guild_config(guild.id) or {}
        channel = guild.get_channel(cfg.get("admin_log_channel_id") or 0)
        if channel:
            try:
                await channel.send(text)
            except discord.HTTPException:
                pass

    @app_commands.command(name="ea_links", description="[Admin] See who's linked to which EA name")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def ea_links(self, interaction: discord.Interaction):
        rows = sorted(ea_stats.links_overview(interaction.guild_id), key=lambda r: (-r["flags"], r["ea_name"].casefold()))
        if not rows:
            await interaction.response.send_message("Nobody has linked an EA name yet.", ephemeral=True)
            return
        lines = [
            f"{'⚠️ ' if r['flags'] else ''}<@{r['discord_id']}> → **{r['ea_name']}**"
            + (" ✓" if r["persona_id"] else "")
            + (f" — turned up in {r['flags']} NTF game(s) they didn't play" if r["flags"] else "")
            for r in rows
        ]
        text = (f"🔗 **{len(rows)} EA links** (✓ = confirmed in a game; ⚠️ = probably wrong, fix with "
                "`/link_ea ea_name member`)\n" + "\n".join(lines))
        await interaction.response.send_message(text[:1990], ephemeral=True)

    @app_commands.command(name="ea_unmatched", description="[Admin] See which EA friendlies didn't match an NTF result, and why")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def ea_unmatched(self, interaction: discord.Interaction):
        rows = ea_stats.explain_unmatched(interaction.guild_id)
        if not rows:
            await interaction.response.send_message("✅ Every EA friendly received so far is matched to an NTF result.", ephemeral=True)
            return
        lines = []
        for r in rows:
            g = r["game"]
            lines.append(f"• <t:{g['played_at']}:f> **{g['club_a']} {g['score_a']}-{g['score_b']} {g['club_b']}** — {r['reason']}")
        await interaction.response.send_message(
            ("⏳ **EA friendlies not matched yet** (newest first, times in your time zone):\n" + "\n".join(lines))[:1990],
            ephemeral=True)

    @app_commands.command(name="require_ea_link", description="[Admin] Only players who've linked their EA name can join the queue")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def require_ea_link(self, interaction: discord.Interaction, setting: Literal["on", "off"]):
        db.upsert_guild_config(interaction.guild_id, ea_link_required=1 if setting == "on" else 0)
        unlinked_note = ""
        if setting == "on":
            linked = {l["discord_id"] for l in db.ea_get_links(interaction.guild_id)}
            unlinked_note = f" {len(linked)} player(s) are linked so far."
        await interaction.response.send_message(
            ("🔗 **On:** only players who've linked their EA name (`/link_ea`) can join the queue. Anyone already "
             "queued stays queued; anyone else is told how to link." + unlinked_note) if setting == "on" else
            "🔓 **Off:** anyone can join the queue, linked or not.", ephemeral=True)

    @app_commands.command(name="performance_mmr", description="[Admin] Turn Performance Score MMR top-ups on, or back to practice mode")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def performance_mmr(self, interaction: discord.Interaction, setting: Literal["on", "off"]):
        db.upsert_guild_config(interaction.guild_id, perf_mmr_on=1 if setting == "on" else 0)
        if setting == "on":
            msg = ("📈 Performance Score MMR is **on**. From the next stats sent, each game's top-up (PS × 4, capped at a "
                   "quarter of a win) moves visible and hidden MMR, posted in session history. Games already scored aren't redone.")
        else:
            msg = ("🧪 Performance Score MMR is **off** (practice mode). Scores are still worked out and shown in the admin "
                   "log as what MMR *would* have done; MMR is wins and losses only.")
        await interaction.response.send_message(msg, ephemeral=True)

    @app_commands.command(name="unlink_ea", description="Remove an EA name link")
    @app_commands.describe(member="[Admin] unlink someone else")
    async def unlink_ea(self, interaction: discord.Interaction, member: discord.Member = None):
        target = member or interaction.user
        if target.id != interaction.user.id and not interaction.user.guild_permissions.manage_guild:
            await interaction.response.send_message("Only admins can unlink someone else.", ephemeral=True)
            return
        removed = db.ea_remove_link(interaction.guild_id, target.id)
        await interaction.response.send_message("🔗 Unlinked." if removed else "No EA name was linked.", ephemeral=True)
        if removed:
            await self.refresh_tier_channel(interaction.guild)

    # ------------------------------------------------------------------ boards
    @app_commands.command(name="golden_boot", description="Most goals this season: NTF games, or division games vs other clubs")
    @app_commands.describe(games="NTF games (default) or EA division games")
    async def golden_boot(self, interaction: discord.Interaction, games: Literal["NTF games", "Division games"] = "NTF games"):
        division = games == "Division games"
        board = ea_stats.golden_boot(interaction.guild_id, kind="division" if division else "ntf")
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
        title = f"👟 {'Division ' if division else ''}Golden Boot — Season {season_no}"
        embed = discord.Embed(title=title, description="\n".join(lines), color=ui.accent("neutral"))
        embed.set_footer(text=("Stats from EA FC division games vs other clubs" if division else CREDIT)
                         + ". Ties: assists, then goals per game.")
        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="golden_playmaker", description="Most assists this season: NTF games, or division games vs other clubs")
    @app_commands.describe(games="NTF games (default) or EA division games")
    async def golden_playmaker(self, interaction: discord.Interaction, games: Literal["NTF games", "Division games"] = "NTF games"):
        division = games == "Division games"
        board = ea_stats.playmaker(interaction.guild_id, kind="division" if division else "ntf")
        season_no = db.current_season(interaction.guild_id)
        if not board:
            await interaction.response.send_message(
                "No assists counted yet this season. Stats arrive when an admin sends them after a game night, "
                "and players need `/link_ea`.", ephemeral=True)
            return
        medals = ["🥇", "🥈", "🥉"]
        lines = [
            f"{medals[i] if i < 3 else f'**{i + 1}.**'} <@{r['discord_id']}> — **{r['assists']}** assists · "
            f"{r['goals']} goals · {r['games']} games"
            for i, r in enumerate(board)
        ]
        title = f"🅰️ {'Division ' if division else ''}Golden Playmaker — Season {season_no}"
        embed = discord.Embed(title=title, description="\n".join(lines), color=ui.accent("neutral"))
        embed.set_footer(text=("Stats from EA FC division games vs other clubs" if division else CREDIT)
                         + ". Ties: goals, then assists per game.")
        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="golden_glove", description="Most clean sheets in goal this season: NTF games, or division games")
    @app_commands.describe(games="NTF games (default) or EA division games")
    async def golden_glove(self, interaction: discord.Interaction, games: Literal["NTF games", "Division games"] = "NTF games"):
        division = games == "Division games"
        board = ea_stats.golden_glove(interaction.guild_id, kind="division" if division else "ntf")
        season_no = db.current_season(interaction.guild_id)
        if not board:
            await interaction.response.send_message(
                "No clean sheets in goal counted yet this season. Stats arrive when an admin sends them after a game "
                "night, and keepers need `/link_ea`.", ephemeral=True)
            return
        medals = ["🥇", "🥈", "🥉"]
        lines = [
            f"{medals[i] if i < 3 else f'**{i + 1}.**'} <@{r['discord_id']}> — **{r['clean_sheets']}** clean sheets · "
            f"{r['saves']} saves · {r['games']} games in goal"
            for i, r in enumerate(board)
        ]
        title = f"🧤 {'Division ' if division else ''}Golden Glove — Season {season_no}"
        embed = discord.Embed(title=title, description="\n".join(lines), color=ui.accent("neutral"))
        embed.set_footer(text=("Stats from EA FC division games vs other clubs" if division else CREDIT)
                         + ". Goalkeepers only. Ties: saves, then clean sheets per game.")
        await interaction.response.send_message(embed=embed)

    async def _award(self, interaction, board, title_icon, title, line, empty, footer, division):
        season_no = db.current_season(interaction.guild_id)
        if not board:
            await interaction.response.send_message(empty, ephemeral=True)
            return
        medals = ["🥇", "🥈", "🥉"]
        lines = [f"{medals[i] if i < 3 else f'**{i + 1}.**'} <@{r['discord_id']}> — {line(r)}" for i, r in enumerate(board)]
        embed = discord.Embed(title=f"{title_icon} {'Division ' if division else ''}{title} — Season {season_no}",
                              description="\n".join(lines), color=ui.accent("neutral"))
        embed.set_footer(text=("Stats from EA FC division games vs other clubs" if division else CREDIT) + ". " + footer)
        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="golden_wall", description="Most tackles won as a defender this season: NTF games, or division games")
    @app_commands.describe(games="NTF games (default) or EA division games")
    async def golden_wall(self, interaction: discord.Interaction, games: Literal["NTF games", "Division games"] = "NTF games"):
        division = games == "Division games"
        await self._award(
            interaction, ea_stats.golden_wall(interaction.guild_id, kind="division" if division else "ntf"),
            "🛡️", "Golden Wall",
            lambda r: f"**{r['tackles']}** tackles won" + (f" ({r['success']}% success)" if r["success"] is not None else "")
                      + f" · {r['games']} games at the back",
            "No tackles by defenders counted yet this season. Stats arrive when an admin sends them after a game "
            "night, and players need `/link_ea`.",
            "Defenders only. Ties: tackle success, then tackles per game.", division)

    @app_commands.command(name="golden_ball", description="Most Man of the Match awards this season: NTF games, or division games")
    @app_commands.describe(games="NTF games (default) or EA division games")
    async def golden_ball(self, interaction: discord.Interaction, games: Literal["NTF games", "Division games"] = "NTF games"):
        division = games == "Division games"
        await self._award(
            interaction, ea_stats.golden_ball(interaction.guild_id, kind="division" if division else "ntf"),
            "🌟", "Golden Ball",
            lambda r: f"**{r['motm']}** Man of the Match · "
                      + (f"⭐ {r['avg_rating']:.1f} avg · " if r["avg_rating"] is not None else "") + f"{r['games']} games",
            "No Man of the Match awards counted yet this season. Stats arrive when an admin sends them after a game "
            "night, and players need `/link_ea`.",
            "Man of the Match is EA's own pick each game. Ties: average rating, then fewer games.", division)

    @app_commands.command(name="tier_list", description="S to D tiers this season from Performance Score (5+ NTF games)")
    async def tier_list(self, interaction: discord.Interaction):
        embed = build_tier_embed(interaction.guild_id)
        if embed is None:
            await interaction.response.send_message(
                f"Nobody has {ea_stats.TIER_MIN_GAMES} counted games yet this season, so there's no tier list yet.",
                ephemeral=True)
            return
        await interaction.response.send_message(embed=embed)

    async def refresh_tier_channel(self, guild) -> bool:
        """Keeps one tier list message per season in the chosen channel: edits
        it in place, or posts a new one for a new season (or if it was
        deleted). Best-effort: returns False if it couldn't post."""
        cfg = db.get_guild_config(guild.id) or {}
        channel = guild.get_channel(cfg.get("tier_channel_id") or 0)
        if channel is None:
            return False
        season_no = db.current_season(guild.id)
        embed = build_tier_embed(guild.id) or discord.Embed(
            title=f"🏅 NTF Tier List — Season {season_no}", color=ui.accent("neutral"),
            description=(f"No tier list yet. Players appear once they have {ea_stats.TIER_MIN_GAMES} NTF games counted "
                         "with EA stats. Link your EA name with `/link_ea` so yours count."))
        message = None
        if cfg.get("tier_message_id") and cfg.get("tier_message_season") == season_no:
            try:
                message = await channel.fetch_message(cfg["tier_message_id"])
                await message.edit(embed=embed)
                return True
            except discord.HTTPException:
                message = None
        try:
            message = await channel.send(embed=embed)
        except discord.HTTPException:
            log.warning("couldn't post the tier list in guild %s", guild.id)
            return False
        db.upsert_guild_config(guild.id, tier_message_id=message.id, tier_message_season=season_no)
        return True


def build_tier_embed(guild_id: int):
    """This season's tier list as an embed, or None if nobody is ranked yet."""
    tiers, short = ea_stats.tier_list(guild_id)
    if not tiers:
        return None
    season_no = db.current_season(guild_id)
    embed = discord.Embed(title=f"🏅 NTF Tier List — Season {season_no}", color=ui.accent("neutral"))
    for letter, players in tiers.items():
        if not players:
            continue
        embed.add_field(name=f"{letter} tier", inline=False, value="\n".join(
            f"<@{p['discord_id']}> — 📈 {_ps(p['avg_ps'])} · ⭐ {p['avg_rating'] if p['avg_rating'] is not None else '–'} · "
            f"{p['win_rate']}% wins · {p['games']} games" for p in players)[:1024])
    if short:
        embed.add_field(name=f"Not ranked yet (under {ea_stats.TIER_MIN_GAMES} games)", inline=False,
                        value=", ".join(f"<@{d}> ({g})" for d, g in short[:20])[:1024])
    embed.set_footer(text=CREDIT + ". 📈 = average Performance Score: your EA rating compared with what's normal "
                                   "for your position, then with your teammates. 70% score, 30% wins.")
    return embed


async def setup(bot):
    await bot.add_cog(EACog(bot))
