import asyncio
import logging
from discord import app_commands

import discord
from discord.ext import commands, tasks

import config
import database as db
import leaderboard_utils
import season
from season import golden_fields as build_golden_fields

log = logging.getLogger("ntf")


class SeasonCog(commands.Cog):
    """Keeps every server's season clock: starts it, warns a day before the
    season ends, and resets the season by itself when the countdown runs out
    (waiting for any live session to finish first)."""

    def __init__(self, bot):
        self.bot = bot
        self.tick.start()

    def cog_unload(self):
        self.tick.cancel()

    @app_commands.command(name="golden_awards", description="Preview a completed season's Golden Awards or post them to the season archive")
    @app_commands.guild_only()
    @app_commands.checks.has_permissions(manage_guild=True)
    @app_commands.describe(season="Completed season number", publish="Post to the archive instead of a private preview")
    async def golden_awards(self, interaction: discord.Interaction, season: int, publish: bool = False):
        await interaction.response.defer(ephemeral=True)
        guild = interaction.guild
        reply = interaction.followup.send
        if not 1 <= season < db.current_season(guild.id):
            await reply("Choose a season that has already ended.", ephemeral=True)
            return
        try:
            fields, has_winners = await asyncio.to_thread(build_golden_fields, guild.id, season)
        except Exception:
            log.exception("Golden Awards recovery failed in guild %s", guild.id)
            await reply("Could not load saved EA stats. Check the bot logs.", ephemeral=True)
            return
        embed = discord.Embed(title=f"🏅 Season {season} — Golden Awards")
        for name, value in fields:
            embed.add_field(name=name, value=value, inline=False)
        if not publish:
            await reply("Private preview using saved EA stats and current player links. Check the archive before posting.", embed=embed, ephemeral=True)
            return
        if not has_winners:
            await reply("No qualifying winners. Check EA imports and player links.", ephemeral=True)
            return
        cfg = db.get_guild_config(guild.id) or {}
        channel = guild.get_channel(cfg.get("season_archive_channel_id") or 0)
        if not channel:
            await reply("Season archive channel missing. Check /ntf_setup.", ephemeral=True)
            return
        try:
            post = await channel.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException:
            await reply("Could not post. Check the archive channel permissions and bot logs.", ephemeral=True)
            log.exception("Golden Awards post failed in guild %s", guild.id)
            return
        await reply(f"Posted to the archive: {post.jump_url}", ephemeral=True)

    @tasks.loop(minutes=10)
    async def tick(self):
        for guild in list(self.bot.guilds):
            try:
                await self._check(guild)
            except Exception:  # one server's problem must never stop the clock for the others
                log.exception("season check failed for guild %s", guild.id)

    @tick.before_loop
    async def _wait_ready(self):
        await self.bot.wait_until_ready()

    async def _check(self, guild: discord.Guild):
        cfg = db.get_guild_config(guild.id)
        if not cfg or not cfg.get("leaderboard_channel_id"):
            return  # /ntf_setup hasn't been run here
        if season.info(guild.id) is None or not cfg.get("season_number"):
            season.ensure_started(guild.id)
            await leaderboard_utils.refresh_leaderboard_channel(self.bot, guild)  # shows the countdown
            return

        # once after every start: redraw the leaderboard so a new look (or a
        # new season length) shows straight away, not after the next result
        refreshed = self.__dict__.setdefault("_redrawn", set())
        if guild.id not in refreshed:
            refreshed.add(guild.id)
            try:
                await leaderboard_utils.refresh_leaderboard_channel(self.bot, guild)
            except Exception:
                log.warning("start-up leaderboard redraw failed in guild %s", guild.id, exc_info=True)

        current = season.info(guild.id)
        if current["seconds_left"] <= 0:
            result = await season.run_reset(self.bot, guild, expected_number=current["number"])
            if result:
                log.info("Season %s ended automatically in guild %s", result["ended"], guild.id)
            return  # None = a session is live; try again on the next tick

        if current["seconds_left"] <= config.SEASON_WARNING_HOURS * 3600 and not cfg.get("season_warned"):
            channel = guild.get_channel(cfg.get("season_archive_channel_id") or 0)
            if not channel:
                db.upsert_guild_config(guild.id, season_warned=1)  # nowhere to post it
                return
            try:
                await channel.send(
                    f"⏳ **Season {current['number']} ends in less than {config.SEASON_WARNING_HOURS} hours.** "
                    f"MMR, records and sessions reset when it does, and the Golden Crown goes to the player "
                    f"with the most wins in each mode. Get your last games in."
                )
            except discord.HTTPException:
                # NTF-028: not marked as sent, so the next check tries again
                log.warning("season warning failed to post in guild %s; will retry", guild.id)
                return
            db.upsert_guild_config(guild.id, season_warned=1)


async def setup(bot):
    await bot.add_cog(SeasonCog(bot))
