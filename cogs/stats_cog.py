from typing import Literal, Optional

import discord
from discord import app_commands
from discord.ext import commands

import database as db
import ea_stats
import mmr
import season
import ui


def _form_string(form_list):
    if not form_list:
        return "*no matches played yet*"
    return " ".join("🟢" if r == "W" else "⚪" if r == "D" else "🔴" for r in form_list)


def _streak_string(streak_type, count):
    if streak_type is None or count == 0:
        return "*no matches played yet*"
    if streak_type == "W":
        return f"🔥 {count}-game win streak"
    return f"❄️ {count}-game loss streak"


def _ea_line(guild_id: int, discord_id: int, season_no: int = None):
    """Goals, assists and rating from EA, for games matched to NTF results.
    Only shown once the player has linked an EA name or has counted games."""
    try:
        s = ea_stats.player_summary(guild_id, discord_id, season_no)
    except Exception:
        return None
    if s:
        extras = []
        if s["motm"]:
            extras.append(f"🏅 {s['motm']} MOTM")
        if s["clean_sheets"]:
            extras.append(f"🧤 {s['clean_sheets']} clean sheets")
        if s.get("tackles"):
            rate = f" ({round(100 * s['tackles'] / s['tackle_attempts'])}%)" if s.get("tackle_attempts") else ""
            extras.append(f"🛡️ {s['tackles']} tackles{rate}")
        rating = f"⭐ {s['avg_rating']:.1f} avg rating · " if s["avg_rating"] is not None else ""
        perf = (f"\n📈 Performance: {s['avg_ps']:+.2f} avg ({s['ps_games']} games)"
                if s.get("avg_ps") is not None else "")
        return (f"{rating}⚽ {s['goals']} goals · 🅰️ {s['assists']} assists · {s['games']} games"
                + ("\n" + " · ".join(extras) if extras else "") + perf)
    if season_no is None and not any(l["discord_id"] == discord_id for l in db.ea_get_links(guild_id)):
        return "*Link your EA name with `/link_ea` to show your goals, assists and ratings here.*"
    return None


def _division_line(guild_id: int, discord_id: int, season_no: int = None):
    try:
        d = ea_stats.division_summary(guild_id, discord_id, season_no)
    except Exception:
        return None
    if not d:
        return None
    rating = f"⭐ {d['avg_rating']:.1f} avg rating · " if d["avg_rating"] is not None else ""
    motm = f"\n🏅 {d['motm']} MOTM" if d["motm"] else ""
    return (f"{rating}⚽ {d['goals']} goals · 🅰️ {d['assists']} assists · {d['games']} games · "
            f"{d['wins']}W {d['draws']}D {d['losses']}L{motm}")


def build_profile_embed(guild_id: int, member, season_no: int = None):
    """A player's profile for one season - the current one unless season_no
    names an ended season (Founder decision, 27 Nov 2026: every season keeps
    its own history, picked from the Season menu)."""
    current = db.current_season(guild_id)
    past = season_no is not None and season_no != current
    p = db.get_player(guild_id, member.id)
    which = season_no if past else None
    description = (
        f"**Season {season_no}** · ended — final record" if past
        else season.countdown_line(guild_id)  # which season these numbers belong to
    )
    embed = discord.Embed(title=f"👤 {member.display_name}'s Profile", description=description, color=ui.accent("neutral"))
    if member.display_avatar:
        embed.set_thumbnail(url=member.display_avatar.url)

    # Full-width blocks, one under another: reads the same on a phone
    # and a computer, with no empty spacer gaps.
    for label, key in (("⚔️ Rivals", "rivals"), ("🏆 League", "league")):
        form = db.get_player_recent_form(guild_id, member.id, key, limit=10, season=which)
        streak = db.get_player_streak(guild_id, member.id, key, season=which)
        if past:
            stats = db.season_record(guild_id, season_no, member.id, key)
            place = db.season_place(guild_id, season_no, key, member.id)
            crown = "\n" + season.crown_line(place, key, season_no) if place else ""
            if not stats:
                embed.add_field(name=label, value="*Didn't play this mode that season*" + crown, inline=False)
                continue
            top = f"**{stats['mmr']}** MMR · {stats['wins']}W - {stats['losses']}L (final)"
        else:
            stats = db.get_player_mode_stats(guild_id, member.id, key)
            place = season.crown_place(guild_id, key, member.id)
            crown = "\n" + season.crown_line(place, key) if place else ""
            st = db.mode_standing(guild_id, member.id, key)
            top = f"**#{st['position']}** of {st['of']} · {stats['mmr']} MMR · {stats['wins']}W - {stats['losses']}L"
        embed.add_field(
            name=label,
            value=top + "\n" + (f"Streak: {_streak_string(*streak)}\nForm: {_form_string(form)}" if form else "*No matches played yet*") + crown,
            inline=False,
        )

    best_club = db.get_player_best_club(guild_id, member.id, season=which)
    best_mate = db.get_player_most_played_with(guild_id, member.id, season=which)
    best_teammate = db.get_player_best_teammate(guild_id, member.id, season=which)
    rival = db.get_player_rival(guild_id, member.id, season=which)
    worst_mate = db.get_player_most_losses_with(guild_id, member.id, season=which)
    highlights = [
        f"🛡️ **Best club:** {best_club['club_name']} ({best_club['wins']} wins)" if best_club
        else "🛡️ **Best club:** *no wins yet*",
        f"🤝 **Best teammate:** <@{best_teammate['teammate_id']}> ({best_teammate['wins']} wins in {best_teammate['games']} games together)"
        if best_teammate else "🤝 **Best teammate:** *no wins together yet*",
        f"👥 **Most played with:** <@{best_mate['teammate_id']}> ({best_mate['games']} games)" if best_mate
        else "👥 **Most played with:** *not enough games yet*",
        f"💀 **Most losses with:** <@{worst_mate['teammate_id']}> ({worst_mate['losses']} losses in {worst_mate['games']} games together)"
        if worst_mate else "💀 **Most losses with:** *no losses together yet*",
        f"😈 **Rival:** <@{rival['opponent_id']}> (lost to them {rival['losses']} times in {rival['games']} games)" if rival
        else "😈 **Rival:** *no losses yet*",
    ]
    embed.add_field(name=f"Season {season_no}" if past else "This season", value="\n".join(highlights), inline=False)
    ea_line = _ea_line(guild_id, member.id, season_no if past else None)
    if ea_line:
        embed.add_field(name="📊 NTF games (EA stats)", value=ea_line, inline=False)
    division = _division_line(guild_id, member.id, season_no if past else None)
    if division:
        embed.add_field(name="🏟️ Division games (EA, vs other clubs)", value=division, inline=False)
    if ea_line or division:
        embed.add_field(name="\u200b", value="📋 Full season stats (passing, shooting, defending): `/stats`", inline=False)
    if p and p["is_captain"]:
        embed.set_footer(text="🎖️ Whitelisted captain")
    return embed


def _n(value, suffix=""):
    return "–" if value is None else f"{value:g}{suffix}" if isinstance(value, float) else f"{value}{suffix}"


def build_stats_card(guild_id: int, member, kind: str = "ntf"):
    """The Premier League style season card for one player (/stats)."""
    season_no = db.current_season(guild_id)
    division = kind == "division"
    c = ea_stats.player_card(guild_id, member.id, kind)
    title = f"📊 {member.display_name} — Season {season_no} · {'Division games' if division else 'NTF games'}"
    embed = discord.Embed(title=title, color=ui.accent("neutral"))
    if not c:
        linked = any(l["discord_id"] == member.id for l in db.ea_get_links(guild_id))
        embed.description = (
            ("No division games with stats this season yet." if division else "No NTF games with EA stats this season yet.")
            if linked else "Not linked yet — use `/link_ea` with your exact EA name so your stats count."
        )
        return embed
    head = [x for x in (c["position"] and f"{c['position']} (most games)",
                        c["avg_rating"] is not None and f"⭐ **{c['avg_rating']}** avg rating",
                        f"🏅 {c['motm']} MOTM") if x]
    embed.description = " · ".join(head)
    record = f"{c['wins']}W {c['draws']}D {c['losses']}L" if division or c["draws"] else f"{c['wins']}W {c['losses']}L"
    embed.add_field(name="🗓️ Appearances", value=f"{c['games']} games · {c['minutes']:,} mins · {record}", inline=False)
    attack = [f"{c['goals']} goals · {c['assists']} assists · **{c['ga']} G+A**",
              f"{_n(c['goals_pg'])} goals per game · {_n(c['assists_pg'])} assists per game"]
    if c["shots"] is not None:
        attack.append(f"{c['shots']} shots · {_n(c['conversion'], '%')} scored")
    embed.add_field(name="⚽ Attacking", value="\n".join(attack), inline=False)
    if c["pass_attempts"]:
        embed.add_field(name="🎯 Passing", value=f"{c['passes']:,} / {c['pass_attempts']:,} passes · **{c['pass_pct']}% completion**\n"
                                                f"{_n(c['passes_pg'])} passes per game", inline=False)
    if c["tackle_attempts"]:
        embed.add_field(name="🛡️ Defending", value=f"{c['tackles']} / {c['tackle_attempts']} tackles · **{c['tackle_pct']}% success**\n"
                                                  f"{_n(c['tackles_pg'])} tackles per game", inline=False)
    if c["gk_games"]:
        gk = f"{c['saves']} saves · {c['clean_sheets']} clean sheets · {c['gk_games']} games in goal"
        if c["conceded_pg"] is not None:
            gk += f"\n{_n(c['conceded_pg'])} goals conceded per game"
        embed.add_field(name="🧤 Goalkeeping", value=gk, inline=False)
    if c["red_cards"] is not None:
        embed.add_field(name="🟥 Discipline", value=f"{c['red_cards']} red card{'s' if c['red_cards'] != 1 else ''}", inline=False)
    note = "Season totals, not averages of each game's %. Per-game numbers count a sub's minutes as part of a game."
    if c["shots"] is None or c["shot_games"] < c["games"]:
        note += " Passing, shots and cards only from games sent after 18 Dec."
    embed.set_footer(text=note)
    return embed


class StatsCardView(discord.ui.View):
    """NTF games / Division games switch under /stats."""

    def __init__(self, guild_id: int, member, kind: str = "ntf"):
        super().__init__(timeout=600)
        self.guild_id, self.member = guild_id, member
        for value, label in (("ntf", "NTF games"), ("division", "Division games")):
            button = discord.ui.Button(label=label, style=discord.ButtonStyle.primary if value == kind else discord.ButtonStyle.secondary,
                                       disabled=value == kind)
            button.callback = self._switch(value)
            self.add_item(button)

    def _switch(self, kind):
        async def callback(interaction: discord.Interaction):
            await interaction.response.edit_message(embed=build_stats_card(self.guild_id, self.member, kind),
                                                    view=StatsCardView(self.guild_id, self.member, kind))
        return callback


class ProfileSeasonView(discord.ui.View):
    """The Season menu under a profile: the current season plus every ended
    season this player played in (newest first, up to Discord's 25)."""

    def __init__(self, guild_id: int, member, past: list, selected: int = None):
        super().__init__(timeout=600)
        self.guild_id = guild_id
        self.member = member
        self.past = past
        current = db.current_season(guild_id)
        selected = selected or current
        options = [discord.SelectOption(label=f"Season {current} (now)", value=str(current), default=selected == current)]
        options += [
            discord.SelectOption(label=f"Season {n}", value=str(n), default=selected == n)
            for n in past if n != current
        ][:24]
        select = discord.ui.Select(placeholder="Pick a season", options=options)
        select.callback = self._on_select
        self.add_item(select)

    async def _on_select(self, interaction: discord.Interaction):
        chosen = int(interaction.data["values"][0])
        await interaction.response.edit_message(
            embed=build_profile_embed(self.guild_id, self.member, chosen),
            view=ProfileSeasonView(self.guild_id, self.member, self.past, chosen),
        )


class StatsCog(commands.Cog):
    """/player_stats and /club_stats — scoped to the server you run them in.
    Point these at a dedicated #stats channel if you want, they work anywhere."""

    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(name="player_stats", description="View a player's Pro Clubs profile in this server")
    async def player_stats(self, interaction: discord.Interaction, member: discord.Member = None):
        member = member or interaction.user
        guild_id = interaction.guild_id
        db.ensure_player(guild_id, member.id, member.display_name)
        embed = build_profile_embed(guild_id, member)
        past = db.past_seasons(guild_id, member.id)
        if past:
            await interaction.response.send_message(embed=embed, view=ProfileSeasonView(guild_id, member, past))
        else:
            await interaction.response.send_message(embed=embed)

    @app_commands.command(name="stats", description="Full season stats from EA: attacking, passing, defending, goalkeeping")
    @app_commands.describe(member="Whose stats (default: you)")
    async def stats(self, interaction: discord.Interaction, member: discord.Member = None):
        member = member or interaction.user
        await interaction.response.send_message(embed=build_stats_card(interaction.guild_id, member, "ntf"),
                                                view=StatsCardView(interaction.guild_id, member, "ntf"))

    @app_commands.command(name="head_to_head", description="Compare two players' record specifically against each other")
    async def head_to_head(self, interaction: discord.Interaction, player_a: discord.Member, player_b: discord.Member = None):
        player_b = player_b or interaction.user
        if player_a.id == player_b.id:
            await interaction.response.send_message("Pick two different players.", ephemeral=True)
            return

        guild_id = interaction.guild_id
        db.ensure_player(guild_id, player_a.id, player_a.display_name)
        db.ensure_player(guild_id, player_b.id, player_b.display_name)
        a_wins, b_wins, total = db.get_head_to_head(guild_id, player_a.id, player_b.id)

        if total == 0:
            await interaction.response.send_message(
                f"{player_a.mention} and {player_b.mention} haven't been on opposing teams in a recorded match yet.",
                ephemeral=True,
            )
            return

        embed = discord.Embed(title=f"⚔️ {player_a.display_name} vs {player_b.display_name}", color=ui.accent("neutral"))
        embed.add_field(name=player_a.display_name, value=f"**{a_wins}** win(s)", inline=True)
        embed.add_field(name=player_b.display_name, value=f"**{b_wins}** win(s)", inline=True)
        embed.set_footer(text=f"{total} meeting(s) as opponents (games where they were teammates don't count here)")
        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="session_history", description="Show recent completed sessions and their winners, optionally filtered to one mode")
    async def session_history(self, interaction: discord.Interaction, mode: Optional[Literal["rivals", "league"]] = None):
        history = db.get_session_history(interaction.guild_id, limit=10, mode=mode)
        if not history:
            scope = f"{mode} " if mode else ""
            await interaction.response.send_message(f"No completed {scope}sessions recorded yet in this server.", ephemeral=True)
            return

        lines = []
        for row in history:
            mode_label = "🏆 League" if row["mode"] == "league" else "⚔️ Rivals"
            date_str = (row["created_at"] or "")[:10]  # just the date portion
            lines.append(f"**#{row.get('season_session_no') or row['id']}** — {mode_label} — **{row['winning_club']}** (captain <@{row['winning_captain']}>) — {date_str}")

        title = f"📜 {mode.title()} Session History" if mode else "📜 Session History"
        embed = discord.Embed(title=title, description="\n".join(lines), color=ui.accent("neutral"))
        embed.set_footer(text="Most recent 10 completed sessions. Test sessions never appear here.")
        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="club_stats", description="View a club's record, streak, and best run in this server, for both modes")
    async def club_stats(self, interaction: discord.Interaction, club_name: str):
        guild_id = interaction.guild_id
        rivals_record = db.get_club_record(guild_id, club_name, "rivals")
        league_record = db.get_club_record(guild_id, club_name, "league")
        division = ea_stats.club_division(guild_id, club_name)
        if sum(rivals_record.values()) == 0 and sum(league_record.values()) == 0 and division is None:
            await interaction.response.send_message(
                f"No match history found for **{club_name}** in this server yet.", ephemeral=True
            )
            return

        embed = discord.Embed(title=f"🛡️ {club_name}", color=ui.accent("neutral"))
        # NTF modes: only show a mode the club has actually played this season,
        # so an unused mode doesn't sit there as "0W - 0L".
        for mode, icon, label, record in (("rivals", "⚔️", "Rivals", rivals_record), ("league", "🏆", "NTF League", league_record)):
            if sum(record.values()) == 0:
                continue
            best = db.get_club_best_run(guild_id, club_name, mode)
            embed.add_field(
                name=f"{icon} {label} (bot games)",
                value=(f"{record['wins']}W - {record['losses']}L\n{_streak_string(*db.get_club_streak(guild_id, club_name, mode))}\n"
                       f"Best run: {best} wins in a row\n**Recent form:** {_form_string(db.get_club_recent_form(guild_id, club_name, mode, limit=10))}"),
                inline=False,
            )
        if division:
            d = division
            value = (f"{d['wins']}W - {d['draws']}D - {d['losses']}L · {d['games']} games\n"
                     f"⚽ {d['goals_for']} scored · {d['goals_against']} conceded\n"
                     f"**Recent form:** {_form_string(d['form'])}")
            embed.add_field(name="🏟️ Division (EA, vs other clubs)", value=value, inline=False)
        for kind, title in (("ntf", "📊 Player stats (EA, bot games)"), ("division", "📊 Player stats (EA, division)")):
            leaders = ea_stats.club_leaders(guild_id, club_name, kind)
            if not leaders:
                continue
            rows = []
            if leaders["avg_rating"] is not None:
                rows.append(f"⭐ Team avg rating: **{leaders['avg_rating']}** · {leaders['games']} games with stats")
            for key, icon, label in (("goals", "⚽", "goals"), ("assists", "🅰️", "assists"), ("motm", "🏅", "MOTM")):
                if leaders[key]:
                    rows.append(f"{icon} Most {label}: <@{leaders[key]['discord_id']}> ({leaders[key]['value']})")
            if leaders["rating"]:
                rows.append(f"🔥 Best rating: <@{leaders['rating']['discord_id']}> ({leaders['rating']['value']} avg)")
            style = ea_stats.club_style(guild_id, club_name, kind)
            if style:
                bits = [f"🎯 {style['pass_pct']}% passing" if style["pass_pct"] is not None else None,
                        f"🛡️ {style['tackle_pct']}% tackles won" if style["tackle_pct"] is not None else None,
                        f"👟 {style['shots_pg']} shots per game" if style["shots_pg"] is not None else None]
                if any(bits):
                    rows.append(" · ".join(b for b in bits if b))
            embed.add_field(name=title, value="\n".join(rows) or "*no stats yet*", inline=False)
        top_player = db.get_club_top_player(guild_id, club_name)
        if top_player:
            embed.add_field(
                name="⭐ Top Player (most bot-game wins)",
                value=f"<@{top_player['player_id']}> ({top_player['wins']} wins)",
                inline=False,
            )
        embed.set_footer(text="This season. Division games come from EA's stats, sent by an admin after game nights.")
        await interaction.response.send_message(embed=embed)

    @club_stats.autocomplete("club_name")
    async def club_name_autocomplete(self, interaction: discord.Interaction, current: str):
        guild_id = interaction.guild_id
        # NTF's clubs, plus its own EA clubs used only for division games
        # (e.g. Sellers V2), which never go on the session club list
        names = set(db.list_clubs(guild_id)) | set(db.get_all_known_club_names(guild_id))
        names |= {n for n in db.ea_own_club_names(guild_id) if n.casefold() not in {x.casefold() for x in names}}
        matches = [n for n in sorted(names) if current.lower() in n.lower()]
        return [app_commands.Choice(name=n, value=n) for n in matches[:25]]


async def setup(bot):
    await bot.add_cog(StatsCog(bot))
