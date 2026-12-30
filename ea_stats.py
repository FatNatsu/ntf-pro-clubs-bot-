"""EA friendly stats (Founder decision, 18 Dec 2026).

EA refuses requests from servers and from programs, even on a home connection
(tested 17 Dec 2026), and getting round that is off the table. EA does answer
a person looking at their own club's page in a real browser, so an admin sends
that page to the bot after a game night:

  * the "Send to NTF" bookmark (see bookmarklet()) posts the page into a hidden
    channel through a webhook the bot made, or
  * /ea_import takes the saved page as a file.

Each EA game is tied to the NTF result it belongs to (same two clubs, same
score, reported soon after EA says it was played). Only those games count, and
a player's line only counts for the Discord member linked to that EA name who
actually played that NTF game, so nobody can claim someone else's stats.

Nothing here talks to EA or Discord: it's plain data in, data out.
"""

import json
import time
from datetime import datetime, timedelta, timezone

import config
import database as db
import mmr

EA_URL = "https://proclubs.ea.com/api/fc/clubs/matches?matchType=friendlyMatch&platform={platform}&clubIds={club_id}"
DEFAULT_PLATFORM = "common-gen5"  # PS5, Xbox Series X|S and PC

# An NTF result is reported after the game ends; EA's time is when it was
# played. Allow a little clock difference before, and a late report after.
MATCH_WINDOW_BEFORE = timedelta(minutes=20)
MATCH_WINDOW_AFTER = timedelta(hours=3)

TIER_MIN_GAMES = 5
POSITIONS = ("goalkeeper", "defender", "midfielder", "forward")
KINDS = ("friendly", "league", "playoff")          # EA's friendlies, division league games, division playoffs
PAGE_TYPES = {"friendly": "friendlyMatch", "league": "leagueMatch", "playoff": "playoffMatch"}

# Performance Score (Founder decisions, 18 Dec 2026)
PS_MMR_PER_POINT = 4          # MMR top-up = PS x 4, rounded...
PS_CAP_SHARE = 0.25           # ...capped at a quarter of a win at the player's rank
PS_MIN_SHARE_OF_GAME = 0.5    # only players who played at least half the game get a PS
PS_POSITION_MIN_SAMPLE = 5    # fewer ratings than this for a position: use the overall average
TIER_SHRINK_GAMES = 5         # tier list: average PS as if 5 extra games at 0 were played
TIER_PS_WEIGHT, TIER_WIN_WEIGHT = 0.7, 0.3


def club_ids(value) -> list:
    """'338654, 103917 2528269' -> ['338654', '103917', '2528269'] (EA shows
    one club per page, so each club is read separately)."""
    if isinstance(value, (list, tuple)):
        parts = value
    else:
        parts = str(value or "").replace(",", " ").split()
    out = []
    for part in parts:
        part = str(part).strip()
        if part and part not in out:
            out.append(part)
    return out


def ea_url(club_id, platform=None, kind="friendly") -> str:
    """One club's EA page (the first club, if given several): friendlies by
    default, or its division league / playoff games."""
    first = (club_ids(club_id) or [""])[0]
    url = EA_URL.format(platform=platform or DEFAULT_PLATFORM, club_id=first)
    return url.replace("matchType=friendlyMatch", f"matchType={PAGE_TYPES[kind]}")


def _int(v, default=0):
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return default


def _float(v):
    try:
        return round(float(v), 2)
    except (TypeError, ValueError):
        return None


def parse(text, default_kind="friendly"):
    """EA's friendly-match page (JSON, possibly with a little page text in
    front) -> list of games:
    {match_id, played_at, club_a, score_a, club_b, score_b, players: [...]}.
    Raises ValueError if it isn't EA match data."""
    if isinstance(text, (bytes, bytearray)):
        text = text.decode("utf-8", errors="replace")
    start = min((i for i in (text.find("["), text.find("{")) if i >= 0), default=-1)
    if start < 0:
        raise ValueError("no match data found")
    try:
        data = json.loads(text[start:])
    except json.JSONDecodeError as e:
        raise ValueError("not valid match data") from e
    if isinstance(data, dict):
        data = [data]
    if not isinstance(data, list):
        raise ValueError("not a list of matches")
    games = []
    for raw in data:
        if not isinstance(raw, dict) or "matchId" not in raw or not isinstance(raw.get("clubs"), dict):
            continue
        clubs = []
        for club_id, c in raw["clubs"].items():
            if not isinstance(c, dict):
                continue
            name = ((c.get("details") or {}).get("name") or "").strip()
            clubs.append((str(club_id), name, _int(c.get("score", c.get("goals")))))
        if len(clubs) != 2:
            continue
        players = []
        for club_id, by_persona in (raw.get("players") or {}).items():
            club_name = next((n for cid, n, _ in clubs if cid == str(club_id)), "")
            for persona_id, p in (by_persona or {}).items():
                if not isinstance(p, dict):
                    continue
                pos = str(p.get("pos") or "").strip().lower()
                clean = _int(p.get("cleansheetsany")) > 0
                if pos in ("goalkeeper", "gk"):
                    pos = "goalkeeper"
                    opponents = [c for cid, c in raw["clubs"].items()
                                 if str(cid) != str(club_id) and isinstance(c, dict)]
                    if len(opponents) == 1:
                        other = opponents[0]
                        score = _int(other.get("score", other.get("goals")), -1)
                        clean = score == 0 or (score < 0 and
                                (clean or _int(p.get("cleansheetsgk")) > 0))
                players.append({
                    "persona_id": str(persona_id),
                    "name": str(p.get("playername") or "").strip(),
                    "club_name": club_name,
                    "pos": pos,
                    "rating": _float(p.get("rating")),
                    "goals": _int(p.get("goals")),
                    "assists": _int(p.get("assists")),
                    "mom": _int(p.get("mom")),
                    "saves": _int(p.get("saves")),
                    "clean_sheet": int(clean),
                    "seconds": _int(p.get("secondsPlayed")),
                    "tackles": _int(p.get("tacklesmade")),
                    "tackle_attempts": _int(p.get("tackleattempts")),
                    "passes": _int(p.get("passesmade")),
                    "pass_attempts": _int(p.get("passattempts")),
                    "shots": _int(p.get("shots")),
                    "red_cards": _int(p.get("redcards")),
                    "conceded": _int(p.get("goalsconceded")),
                })
        (id_a, club_a, score_a), (id_b, club_b, score_b) = clubs
        kind = raw.get("_ntf_kind") if raw.get("_ntf_kind") in KINDS else default_kind
        games.append({
            "kind": kind,
            "match_id": str(raw["matchId"]), "played_at": _int(raw.get("timestamp")),
            "club_a": club_a, "score_a": score_a, "club_b": club_b, "score_b": score_b,
            "club_a_id": id_a, "club_b_id": id_b, "players": players,
        })
    if not games and data:
        raise ValueError("no EA matches in that data")
    return games


def _key(name):
    return (name or "").strip().casefold()


def _utc(ts: int) -> datetime:
    return datetime.fromtimestamp(ts, tz=timezone.utc).replace(tzinfo=None)


def _sql_time(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def score_fits(game, result) -> bool:
    """EA's score for each club agrees with the NTF result. A shootout win:
    NTF keeps the level score from normal time, EA adds one goal for the
    winner (and some games show it level)."""
    ea = {_key(game["club_a"]): game["score_a"], _key(game["club_b"]): game["score_b"]}
    a, b = _key(result["club_a"]), _key(result["club_b"])
    if set(ea) != {a, b} or a == b:
        return False
    ea_a, ea_b = ea[a], ea[b]
    if not result["went_to_pens"]:
        return (ea_a, ea_b) == (result["score_a"], result["score_b"])
    level = result["score_a"]
    a_won = result["winner_team_id"] == result["team_a_id"]
    won, lost = (ea_a, ea_b) if a_won else (ea_b, ea_a)
    return lost == level and won in (level, level + 1)


def match_game(guild_id: int, game) -> int:
    """The id of the NTF result this EA game is, or None. The closest-reported
    result with the same two clubs and an agreeing score."""
    played = _utc(game["played_at"])
    candidates = db.ea_candidate_results(
        guild_id, _sql_time(played - MATCH_WINDOW_BEFORE), _sql_time(played + MATCH_WINDOW_AFTER)
    )
    fits = [r for r in candidates if score_fits(game, r)]
    if not fits:
        return None
    best = min(fits, key=lambda r: abs((datetime.strptime(r["reported_at"], "%Y-%m-%d %H:%M:%S") - played).total_seconds()))
    return best["id"]


def _division_season(guild_id: int, played_at: int):
    """The NTF season a division game counts in: the current one if it was
    played since that season started, otherwise none (not counted)."""
    cfg = db.get_guild_config(guild_id) or {}
    start = cfg.get("season_started_at")
    if start:
        try:
            if _utc(played_at) < datetime.fromisoformat(str(start)).replace(tzinfo=None):
                return None
        except ValueError:
            pass
    return db.current_season(guild_id)


def import_games(guild_id: int, text, default_kind="friendly"):
    """Saves every new game in EA's page(s). Friendlies are tied (with any
    earlier one still waiting) to their NTF result; division games are kept
    for the season they were played in. Then every newly matched NTF game is
    given its Performance Scores (and MMR top-ups when switched on).
    Returns a summary dict: received, new, matched, waiting, division_new,
    unlinked, not_on_team, performance [{session_no, mode, applied, entries}]."""
    games = parse(text, default_kind)
    own = set(club_ids((db.get_guild_config(guild_id) or {}).get("ea_club_id")))
    new = division_new = 0
    for g in games:
        for cid, name in ((g["club_a_id"], g["club_a"]), (g["club_b_id"], g["club_b"])):
            if cid in own:
                db.ea_remember_own_club(guild_id, cid, name)
        if g["kind"] != "friendly":
            g["season_number"] = _division_season(guild_id, g["played_at"])
        if db.ea_save_match(guild_id, g):
            new += 1
            division_new += g["kind"] != "friendly"
    matched_ids = []
    for g in sorted(db.ea_unmatched(guild_id), key=lambda r: r["played_at"]):
        game = {"club_a": g["club_a"], "score_a": g["score_a"], "club_b": g["club_b"], "score_b": g["score_b"],
                "played_at": g["played_at"]}
        ntf_id = match_game(guild_id, game)
        if ntf_id and db.ea_link_match(guild_id, g["ea_match_id"], ntf_id):
            matched_ids.append(ntf_id)
    waiting = len(db.ea_unmatched(guild_id))
    learn_personas(guild_id)
    season = db.current_season(guild_id)
    lines = credited_lines(guild_id, season)
    return {
        "received": len(games), "new": new, "matched": len(matched_ids), "waiting": waiting,
        "division_new": division_new,
        "unlinked": sorted({ln["ea_name"] for ln in lines["unlinked"]}, key=str.casefold),
        "not_on_team": sorted({(ln["discord_id"], ln["ea_name"]) for ln in lines["not_on_team"]}),
        "performance": score_matches(guild_id, matched_ids, lines["credited"]),
    }


def learn_personas(guild_id: int):
    """A linked name seen in a counted game: remember that player's permanent
    EA id, so the link survives a gamertag change."""
    links = db.ea_get_links(guild_id)
    unresolved = {_key(l["ea_name"]): l for l in links if not l["persona_id"]}
    known = {l["persona_id"] for l in links if l["persona_id"]}
    if not unresolved:
        return
    rows, played = db.ea_season_rows(guild_id, db.current_season(guild_id))
    for r in sorted(rows, key=lambda r: r["ea_match_id"], reverse=True):
        link = unresolved.get(_key(r["ea_name"]))
        if link and r["persona_id"] not in known and link["discord_id"] in played.get(r["ntf_match_id"], {}):
            db.ea_learn_persona(guild_id, link["discord_id"], r["persona_id"], r["ea_name"])
            known.add(r["persona_id"])
            del unresolved[_key(r["ea_name"])]


def _resolver(guild_id: int):
    links = db.ea_get_links(guild_id)
    by_persona = {l["persona_id"]: l["discord_id"] for l in links if l["persona_id"]}
    by_name = {_key(l["ea_name"]): l["discord_id"] for l in links if not l["persona_id"]}
    return lambda r: by_persona.get(r["persona_id"]) or by_name.get(_key(r["ea_name"]))


def performance_scores(rows):
    """Performance Score for each player line, {(ea_match_id, persona_id): ps}.
    Only players with a rating who played at least half the game get one.
      1. rating minus the season average for that position (keepers,
         defenders, midfielders and forwards are rated differently by EA)
      2. minus the average of the same number for their team in that game
    So 0 = played to the team's level; +1 = clearly carried; -1 = carried."""
    longest = {}
    for r in rows:
        longest[r["ea_match_id"]] = max(longest.get(r["ea_match_id"], 0), r["seconds"] or 0)
    eligible = [
        r for r in rows if r["rating"] is not None
        and (not longest[r["ea_match_id"]] or (r["seconds"] or 0) >= PS_MIN_SHARE_OF_GAME * longest[r["ea_match_id"]])
    ]
    if not eligible:
        return {}
    overall = sum(r["rating"] for r in eligible) / len(eligible)
    by_pos = {}
    for r in eligible:
        by_pos.setdefault(r["pos"], []).append(r["rating"])
    baseline = {pos: (sum(v) / len(v) if len(v) >= PS_POSITION_MIN_SAMPLE else overall) for pos, v in by_pos.items()}
    adjusted = {(r["ea_match_id"], r["persona_id"]): r["rating"] - baseline[r["pos"]] for r in eligible}
    teams = {}
    for r in eligible:
        teams.setdefault((r["ea_match_id"], _key(r["club_name"])), []).append(adjusted[(r["ea_match_id"], r["persona_id"])])
    return {
        (r["ea_match_id"], r["persona_id"]): round(
            adjusted[(r["ea_match_id"], r["persona_id"])]
            - sum(teams[(r["ea_match_id"], _key(r["club_name"]))]) / len(teams[(r["ea_match_id"], _key(r["club_name"]))]), 2)
        for r in eligible
    }


def credited_lines(guild_id: int, season: int):
    """Splits this season's counted NTF-game player lines into:
    credited  - linked to a member who played that NTF game (with 'result'
                and 'ps', the Performance Score or None)
    unlinked  - nobody has linked that EA name
    not_on_team - linked, but that member wasn't on the NTF roster for it"""
    who_is = _resolver(guild_id)
    rows, played = db.ea_season_rows(guild_id, season)
    ps = performance_scores(rows)
    out = {"credited": [], "unlinked": [], "not_on_team": []}
    for r in rows:
        who = who_is(r)
        if who is None:
            out["unlinked"].append(r)
            continue
        result = played.get(r["ntf_match_id"], {}).get(who)
        if result is None:
            out["not_on_team"].append({**r, "discord_id": who})
            continue
        out["credited"].append({**r, "discord_id": who, "result": result, "ps": ps.get((r["ea_match_id"], r["persona_id"]))})
    return out


def top_up(ps: float, mmr_now: int) -> int:
    """The MMR top-up for one game: PS x 4, rounded, capped at a quarter of a
    win at the player's rank (about 7 at D, 3 at S+)."""
    cap = int(config.K_FACTORS[mmr.rank_for_mmr(mmr_now)]["win"] * PS_CAP_SHARE + 0.5)
    raw = int(abs(ps) * PS_MMR_PER_POINT + 0.5) * (1 if ps >= 0 else -1)
    return max(-cap, min(cap, raw))


def score_matches(guild_id: int, ntf_match_ids, credited):
    """Records the Performance Score of every credited player in these newly
    matched NTF games, once each, and - when /performance_mmr is on - moves
    their MMR by the top-up. Returns one entry per session for posting."""
    if not ntf_match_ids:
        return []
    apply = bool((db.get_guild_config(guild_id) or {}).get("perf_mmr_on"))
    sessions = db.ea_matched_sessions(guild_id, ntf_match_ids)
    out = {}
    for match_id in ntf_match_ids:
        sid, number, mode = sessions[match_id]
        entries = []
        for line in credited:
            if line["ntf_match_id"] != match_id or line["ps"] is None:
                continue
            stats = db.get_player_mode_stats(guild_id, line["discord_id"], mode)
            entries.append((line["discord_id"], line["ps"], top_up(line["ps"], stats["mmr"])))
        done = db.ea_record_performance(guild_id, match_id, mode, entries, apply)
        if done:
            bucket = out.setdefault(sid, {"session_no": number, "mode": mode, "applied": apply, "entries": []})
            bucket["entries"].extend(done)
    return list(out.values())


def player_summary(guild_id: int, discord_id: int, season: int = None):
    """One member's counted NTF-game EA numbers for a season, or None."""
    season = season or db.current_season(guild_id)
    mine = [r for r in credited_lines(guild_id, season)["credited"] if r["discord_id"] == discord_id]
    if not mine:
        return None
    ratings = [r["rating"] for r in mine if r["rating"] is not None]
    scores = [r["ps"] for r in mine if r["ps"] is not None]
    return {
        "games": len(mine),
        "goals": sum(r["goals"] for r in mine),
        "assists": sum(r["assists"] for r in mine),
        "avg_rating": round(sum(ratings) / len(ratings), 2) if ratings else None,
        "motm": sum(r["mom"] for r in mine),
        "clean_sheets": sum(r["clean_sheet"] for r in mine if r["pos"] in ("goalkeeper", "defender")),
        "saves": sum(r["saves"] for r in mine),
        "avg_ps": round(sum(scores) / len(scores), 2) if scores else None,
        "ps_games": len(scores),
        "tackles": sum(r.get("tackles") or 0 for r in mine),
        "tackle_attempts": sum(r.get("tackle_attempts") or 0 for r in mine),
    }


POSITION_NAMES = {"goalkeeper": "Goalkeeper", "defender": "Defender", "midfielder": "Midfielder", "forward": "Forward"}


def _pct(made, attempts):
    return round(100 * made / attempts) if attempts else None


def player_card(guild_id: int, discord_id: int, kind: str = "ntf", season: int = None):
    """A member's full season stats, Premier League style, from NTF games
    (default) or division games. Totals over the season (82% = all passes
    completed / all attempted), per-game numbers over full-game equivalents
    (a 10-minute sub counts as a fraction of a game). Stats EA only started
    giving us later (passes, shots, red cards, goals conceded) use only the
    games that have them. None if nothing is recorded."""
    season = season or db.current_season(guild_id)
    mine = [r for r in _lines(guild_id, season, kind) if r["discord_id"] == discord_id]
    if not mine:
        return None
    lengths = db.ea_game_lengths(guild_id, [r["ea_match_id"] for r in mine])

    def share(r):
        length = lengths.get(r["ea_match_id"]) or 0
        return min(1.0, (r["seconds"] or 0) / length) if length else 1.0

    def per_game(total, lines):
        full = sum(share(r) for r in lines)
        return round(total / full, 2) if full >= 0.5 else None

    def results(r):
        res = r.get("result")
        return {"win": "W", "loss": "L"}.get(res, res)

    positions = {}
    for r in mine:
        positions[r["pos"]] = positions.get(r["pos"], 0) + 1
    main_pos = max(positions, key=lambda p: (positions[p], p)) if positions else None
    ratings = [r["rating"] for r in mine if r["rating"] is not None]
    goals = sum(r["goals"] for r in mine)
    assists = sum(r["assists"] for r in mine)
    tracked = [r for r in mine if r.get("pass_attempts") is not None]            # newer games: passes, shots, cards, conceded
    tackle_lines = [r for r in mine if r.get("pass_attempts") is not None or (r.get("tackle_attempts") or 0) > 0]
    shots = sum(r["shots"] or 0 for r in tracked)
    goals_tracked = sum(r["goals"] for r in tracked)
    passes = sum(r["passes"] or 0 for r in tracked)
    pass_attempts = sum(r["pass_attempts"] or 0 for r in tracked)
    tackles = sum(r.get("tackles") or 0 for r in tackle_lines)
    tackle_attempts = sum(r.get("tackle_attempts") or 0 for r in tackle_lines)
    gk = [r for r in mine if r["pos"] == "goalkeeper"]
    gk_tracked = [r for r in gk if r.get("conceded") is not None]
    res = [results(r) for r in mine]
    return {
        "games": len(mine), "minutes": round(sum((r["seconds"] or 0) for r in mine) / 60),
        "wins": res.count("W"), "draws": res.count("D"), "losses": res.count("L"),
        "position": POSITION_NAMES.get(main_pos, (main_pos or "").title() or None),
        "avg_rating": round(sum(ratings) / len(ratings), 1) if ratings else None,
        "motm": sum(r["mom"] for r in mine),
        "goals": goals, "assists": assists, "ga": goals + assists,
        "goals_pg": per_game(goals, mine), "assists_pg": per_game(assists, mine),
        "shots": shots if tracked else None, "shot_games": len(tracked),
        "conversion": _pct(goals_tracked, shots) if tracked else None,
        "passes": passes if tracked else None, "pass_attempts": pass_attempts if tracked else None,
        "pass_pct": _pct(passes, pass_attempts) if tracked else None,
        "passes_pg": per_game(passes, tracked) if tracked else None,
        "tackles": tackles if tackle_lines else None, "tackle_attempts": tackle_attempts if tackle_lines else None,
        "tackle_pct": _pct(tackles, tackle_attempts) if tackle_lines else None,
        "tackles_pg": per_game(tackles, tackle_lines) if tackle_lines else None,
        "gk_games": len(gk), "saves": sum(r["saves"] for r in gk), "clean_sheets": sum(r["clean_sheet"] for r in gk),
        "conceded_pg": per_game(sum(r["conceded"] for r in gk_tracked), gk_tracked) if gk_tracked else None,
        "red_cards": sum(r["red_cards"] or 0 for r in tracked) if tracked else None,
    }


def club_style(guild_id: int, club_name: str, kind: str = "ntf", season: int = None):
    """A club's season totals over its linked players' lines: pass %, tackle %
    and shots per game (games that have those stats only). None if none."""
    me = _key(club_name)
    lines = [r for r in _lines(guild_id, season, kind) if _key(r["club_name"]) == me]
    tracked = [r for r in lines if r.get("pass_attempts") is not None]
    if not tracked:
        return None
    games = len({r["ea_match_id"] for r in tracked})
    return {
        "pass_pct": _pct(sum(r["passes"] or 0 for r in tracked), sum(r["pass_attempts"] or 0 for r in tracked)),
        "tackle_pct": _pct(sum(r.get("tackles") or 0 for r in tracked), sum(r.get("tackle_attempts") or 0 for r in tracked)),
        "shots_pg": round(sum(r["shots"] or 0 for r in tracked) / games, 1) if games else None,
        "games": games,
    }


def _division_lines(guild_id: int, season: int):
    """This season's division (EA league/playoff) lines for linked players,
    each with 'discord_id' and 'result' W / D / L. Division games have no NTF
    result to check against, so they go to whoever is linked to the name."""
    who_is = _resolver(guild_id)
    out = []
    for r in db.ea_division_rows(guild_id, season):
        who = who_is(r)
        if who is None:
            continue
        mine, theirs = (r["score_a"], r["score_b"]) if _key(r["club_name"]) == _key(r["club_a"]) else (r["score_b"], r["score_a"])
        out.append({**r, "discord_id": who, "result": "W" if mine > theirs else "L" if mine < theirs else "D"})
    return out


def division_summary(guild_id: int, discord_id: int, season: int = None):
    season = season or db.current_season(guild_id)
    mine = [r for r in _division_lines(guild_id, season) if r["discord_id"] == discord_id]
    if not mine:
        return None
    ratings = [r["rating"] for r in mine if r["rating"] is not None]
    return {
        "games": len(mine),
        "wins": sum(r["result"] == "W" for r in mine), "draws": sum(r["result"] == "D" for r in mine),
        "losses": sum(r["result"] == "L" for r in mine),
        "goals": sum(r["goals"] for r in mine), "assists": sum(r["assists"] for r in mine),
        "avg_rating": round(sum(ratings) / len(ratings), 2) if ratings else None,
        "motm": sum(r["mom"] for r in mine),
    }


def club_division(guild_id: int, club_name: str, season: int = None):
    """A club's EA division record this season: W/D/L, goals for and against,
    recent form (newest first) and its top scorer among linked players.
    None if the club has no division games this season."""
    season = season or db.current_season(guild_id)
    me = _key(club_name)
    games = []
    for g in db.ea_club_division_games(guild_id, season):
        if _key(g["club_a"]) == me:
            gf, ga = g["score_a"], g["score_b"]
        elif _key(g["club_b"]) == me:
            gf, ga = g["score_b"], g["score_a"]
        else:
            continue
        games.append("W" if gf > ga else "L" if gf < ga else "D")
        games[-1] = (games[-1], gf, ga)
    if not games:
        return None
    scorers = {}
    for r in _division_lines(guild_id, season):
        if _key(r["club_name"]) == me and r["goals"]:
            scorers[r["discord_id"]] = scorers.get(r["discord_id"], 0) + r["goals"]
    top = max(scorers.items(), key=lambda kv: kv[1]) if scorers else None
    return {
        "games": len(games),
        "wins": sum(g[0] == "W" for g in games), "draws": sum(g[0] == "D" for g in games),
        "losses": sum(g[0] == "L" for g in games),
        "goals_for": sum(g[1] for g in games), "goals_against": sum(g[2] for g in games),
        "form": [g[0] for g in games[:10]],
        "top_scorer": {"discord_id": top[0], "goals": top[1]} if top else None,
    }


def club_leaders(guild_id: int, club_name: str, kind: str = "ntf", season: int = None):
    """A club's EA stat leaders this season among linked players who played
    for it: goals, assists, Man of the Match, and best average rating (at
    least 3 games). Also the club's games-with-stats count and average rating.
    None if nothing is recorded."""
    me = _key(club_name)
    lines = [r for r in _lines(guild_id, season, kind) if _key(r["club_name"]) == me]
    if not lines:
        return None
    per = {}
    for r in lines:
        t = per.setdefault(r["discord_id"], {"goals": 0, "assists": 0, "motm": 0, "ratings": []})
        t["goals"] += r["goals"]; t["assists"] += r["assists"]; t["motm"] += r["mom"]
        if r["rating"] is not None:
            t["ratings"].append(r["rating"])

    def best(stat):
        who = max(per, key=lambda d: (per[d][stat], -d))
        return {"discord_id": who, "value": per[who][stat]} if per[who][stat] > 0 else None

    rated = {d: sum(t["ratings"]) / len(t["ratings"]) for d, t in per.items() if len(t["ratings"]) >= 3}
    top_rated = max(rated, key=lambda d: (rated[d], -d)) if rated else None
    ratings = [r["rating"] for r in lines if r["rating"] is not None]
    return {
        "players": len(per), "games": len({r["ea_match_id"] for r in lines}),
        "avg_rating": round(sum(ratings) / len(ratings), 1) if ratings else None,
        "goals": best("goals"), "assists": best("assists"), "motm": best("motm"),
        "rating": {"discord_id": top_rated, "value": round(rated[top_rated], 1)} if top_rated else None,
    }


def playmaker(guild_id: int, season: int = None, limit: int = 10, kind: str = "ntf"):
    """Most assists this season - in NTF games (default) or division games.
    Ties: goals, then assists per game."""
    board = [t for t in golden_boot(guild_id, season, limit=None, kind=kind, include_scoreless=True) if t["assists"] > 0]
    board.sort(key=lambda t: (-t["assists"], -t["goals"], -(t["assists"] / t["games"])))
    return board[:limit]


def _lines(guild_id: int, season: int, kind: str):
    season = season or db.current_season(guild_id)
    return _division_lines(guild_id, season) if kind == "division" else credited_lines(guild_id, season)["credited"]


def golden_wall(guild_id: int, season: int = None, limit: int = 10, kind: str = "ntf"):
    """Most tackles won as a defender this season (games played at the back
    only), in NTF games (default) or division games. Ties: tackle success
    rate, then tackles per game."""
    totals = {}
    for r in _lines(guild_id, season, kind):
        if r["pos"] != "defender":
            continue
        t = totals.setdefault(r["discord_id"], {"discord_id": r["discord_id"], "tackles": 0, "attempts": 0, "games": 0})
        t["tackles"] += r.get("tackles") or 0; t["attempts"] += r.get("tackle_attempts") or 0; t["games"] += 1
    board = [t for t in totals.values() if t["tackles"] > 0]
    for t in board:
        t["success"] = round(100 * t["tackles"] / t["attempts"]) if t["attempts"] else None
    board.sort(key=lambda t: (-t["tackles"], -(t["success"] or 0), -(t["tackles"] / t["games"])))
    return board[:limit]


def golden_ball(guild_id: int, season: int = None, limit: int = 10, kind: str = "ntf"):
    """Most Man of the Match awards this season, in NTF games (default) or
    division games. Ties: average EA rating, then fewer games."""
    totals = {}
    for r in _lines(guild_id, season, kind):
        t = totals.setdefault(r["discord_id"], {"discord_id": r["discord_id"], "motm": 0, "ratings": [], "games": 0})
        t["motm"] += r["mom"]; t["games"] += 1
        if r["rating"] is not None:
            t["ratings"].append(r["rating"])
    board = [t for t in totals.values() if t["motm"] > 0]
    for t in board:
        t["avg_rating"] = round(sum(t["ratings"]) / len(t["ratings"]), 2) if t["ratings"] else None
        del t["ratings"]
    board.sort(key=lambda t: (-t["motm"], -(t["avg_rating"] or 0), t["games"]))
    return board[:limit]


def golden_glove(guild_id: int, season: int = None, limit: int = 10, kind: str = "ntf"):
    """Most clean sheets this season in goal (games played as goalkeeper only),
    in NTF games (default) or division games. Ties: saves, then clean sheets
    per game in goal."""
    season = season or db.current_season(guild_id)
    lines = _division_lines(guild_id, season) if kind == "division" else credited_lines(guild_id, season)["credited"]
    totals = {}
    for r in lines:
        if r["pos"] != "goalkeeper":
            continue
        t = totals.setdefault(r["discord_id"], {"discord_id": r["discord_id"], "clean_sheets": 0, "saves": 0, "games": 0})
        t["clean_sheets"] += r["clean_sheet"]; t["saves"] += r["saves"]; t["games"] += 1
    board = [t for t in totals.values() if t["clean_sheets"] > 0]
    board.sort(key=lambda t: (-t["clean_sheets"], -t["saves"], -(t["clean_sheets"] / t["games"])))
    return board[:limit]


def golden_boot(guild_id: int, season: int = None, limit: int = 10, kind: str = "ntf", include_scoreless: bool = False):
    """Most goals this season - in NTF games (default) or division games.
    Ties: assists, then goals per game."""
    season = season or db.current_season(guild_id)
    lines = _division_lines(guild_id, season) if kind == "division" else credited_lines(guild_id, season)["credited"]
    totals = {}
    for r in lines:
        t = totals.setdefault(r["discord_id"], {"discord_id": r["discord_id"], "goals": 0, "assists": 0, "games": 0})
        t["goals"] += r["goals"]; t["assists"] += r["assists"]; t["games"] += 1
    board = [t for t in totals.values() if t["goals"] > 0 or include_scoreless]
    board.sort(key=lambda t: (-t["goals"], -t["assists"], -(t["goals"] / t["games"])))
    return board[:limit] if limit else board


def _percentiles(values: dict) -> dict:
    """key -> 0..1, its share of the others it beats (ties split evenly)."""
    keys = list(values)
    if len(keys) == 1:
        return {keys[0]: 0.5}
    out = {}
    for k in keys:
        below = sum(1 for o in keys if values[o] < values[k])
        equal = sum(1 for o in keys if values[o] == values[k]) - 1
        out[k] = (below + equal / 2) / (len(keys) - 1)
    return out


TIER_CUTS = (("S", 0.10), ("A", 0.30), ("B", 0.70), ("C", 0.90), ("D", 1.01))


def tier_list(guild_id: int, season: int = None, min_games: int = TIER_MIN_GAMES):
    """Players with at least min_games counted NTF games, ranked on
    70% average Performance Score (pulled towards 0 for few games: as if 5
    extra games at 0 were played) and 30% win rate in those games.
    Tiers by rank: top 10% S, next 20% A, middle 40% B, next 20% C, bottom 10% D.
    Returns (tiers {letter: [player dicts]}, [(discord_id, games)] short of min_games)."""
    season = season or db.current_season(guild_id)
    per = {}
    for r in credited_lines(guild_id, season)["credited"]:
        p = per.setdefault(r["discord_id"], {"games": 0, "wins": 0, "ps": [], "ratings": []})
        p["games"] += 1
        p["wins"] += r["result"] == "win"
        if r["ps"] is not None:
            p["ps"].append(r["ps"])
        if r["rating"] is not None:
            p["ratings"].append(r["rating"])
    eligible = {k: v for k, v in per.items() if v["games"] >= min_games}
    short = sorted(((k, v["games"]) for k, v in per.items() if v["games"] < min_games), key=lambda x: -x[1])
    if not eligible:
        return {}, short
    shrunk = {k: sum(v["ps"]) / (len(v["ps"]) + TIER_SHRINK_GAMES) for k, v in eligible.items()}
    ps_p = _percentiles(shrunk)
    win_p = _percentiles({k: v["wins"] / v["games"] for k, v in eligible.items()})
    scored = sorted(eligible, key=lambda k: -(TIER_PS_WEIGHT * ps_p[k] + TIER_WIN_WEIGHT * win_p[k]))
    tiers = {letter: [] for letter, _ in TIER_CUTS}
    for i, k in enumerate(scored):
        letter = next(letter for letter, cut in TIER_CUTS if i / len(scored) < cut)
        v = eligible[k]
        tiers[letter].append({
            "discord_id": k, "games": v["games"],
            "avg_ps": round(sum(v["ps"]) / len(v["ps"]), 2) if v["ps"] else None,
            "avg_rating": round(sum(v["ratings"]) / len(v["ratings"]), 2) if v["ratings"] else None,
            "win_rate": round(100 * v["wins"] / v["games"]),
        })
    return tiers, short


def links_overview(guild_id: int):
    """Every link with how often this season that member's EA name turned up in
    an NTF game they weren't on (a sign the link is wrong)."""
    flagged = {}
    for r in credited_lines(guild_id, db.current_season(guild_id))["not_on_team"]:
        flagged[r["discord_id"]] = flagged.get(r["discord_id"], 0) + 1
    return [{**l, "flags": flagged.get(l["discord_id"], 0)} for l in db.ea_get_links(guild_id)]


def bookmarklet(webhook_url: str, clubs, platform, bot_id: int) -> str:
    """The "Send to NTF" bookmark, for one or more clubs (EA shows one club and
    one kind of game per page: friendlies, division league, division playoffs).
    Clicked anywhere but one of those pages, it opens the first club's
    friendlies. Clicked on one, it reads that page and all the others (the
    browser opening them, as if each were opened by hand), tags each game with
    its kind, and sends them to the hidden inbox channel as one file,
    mentioning the bot so it's always read. If EA won't let it read the other
    pages, it sends this one and opens the next for another click instead. If
    the page won't let it send to Discord at all, it saves the games as a file
    to upload with /ea_import (works on a phone too)."""
    ids = club_ids(clubs)
    pages = [(c, k, ea_url(c, platform, k)) for c in ids for k in KINDS]
    keys = [f"{c}|{PAGE_TYPES[k]}" for c, k, _ in pages]
    kinds = {PAGE_TYPES[k]: k for k in KINDS}
    js = (
        "(()=>{"
        f"const P={json.dumps(keys)},U={json.dumps([u for _, _, u in pages])},T={json.dumps(kinds)},"
        f"W={json.dumps(webhook_url)},K='ntfSent';"
        "const here=new URLSearchParams(location.search),cur=here.get('clubIds')+'|'+here.get('matchType');"
        "if(!location.href.startsWith('https://proclubs.ea.com/api/fc/clubs/matches')||!P.includes(cur)){location.href=U[0];return}"
        "const read=(t,type)=>{let i=t.search(/[\\[{]/);try{let d=JSON.parse(t.slice(i));"
        "return Array.isArray(d)?d.map(g=>Object.assign(g,{_ntf_kind:T[type]})):null}catch(e){return null}};"
        "const mine=read((document.querySelector('pre')||document.body).innerText,here.get('matchType'));"
        "if(!mine){alert('NTF: no stats on this page yet. Reload it, then click Send to NTF again.');return}"
        "const save=all=>{const a=document.createElement('a');"
        "a.href=URL.createObjectURL(new Blob([JSON.stringify(all)],{type:'application/json'}));"
        "a.download='ntf_ea_stats_'+Date.now()+'.json';document.body.appendChild(a);a.click();a.remove()};"
        "const send=(games,done)=>{const seen={},all=games.filter(g=>g&&!seen[g.matchId]&&(seen[g.matchId]=1));"
        "if(!all.length){done(false);return}"
        "const f=new FormData();"
        f"f.append('payload_json',JSON.stringify({{content:'<@{bot_id}> EA stats: '+all.length+' games',allowed_mentions:{{users:['{bot_id}']}}}}));"
        "f.append('files[0]',new Blob([JSON.stringify(all)],{type:'application/json'}),'ea_matches.json');"
        "fetch(W,{method:'POST',body:f,mode:'no-cors'}).then(()=>done(false))"
        ".catch(()=>{save(all);done(true)})};"
        "const finish=saved=>{try{sessionStorage.removeItem(K)}catch(e){}alert(saved?"
        "'NTF: this page won\\'t let the button send to Discord, so the stats were saved as a file (check Downloads). "
        "In Discord, use /ea_import and attach that file.':'NTF: sent everything. NTF will confirm in Discord.')};"
        "const others=P.map((p,i)=>[p,U[i]]).filter(x=>x[0]!==cur);"
        "Promise.all(others.map(([p,u])=>fetch(u,{credentials:'include'}).then(r=>r.ok?r.text():Promise.reject())"
        ".then(t=>read(t,p.split('|')[1])||Promise.reject())))"
        ".then(lists=>send([].concat(mine,...lists),finish))"
        ".catch(()=>{let done=[];try{done=JSON.parse(sessionStorage.getItem(K)||'[]')}catch(e){}"
        "if(!done.includes(cur))done.push(cur);const left=P.filter(p=>!done.includes(p));"
        "send(mine,saved=>{if(!left.length){finish(saved);return}try{sessionStorage.setItem(K,JSON.stringify(done))}catch(e){}"
        "alert('NTF: '+(saved?'saved (as a file, for /ea_import)':'sent')+' page '+done.length+' of '+P.length+'. Click Send to NTF again on the next page.');"
        "location.href=U[P.indexOf(left[0])]})})"
        "})()"
    )
    return "javascript:" + js


def explain_unmatched(guild_id: int, limit: int = 10):
    """For each EA friendly that hasn't matched (newest first): the nearest NTF
    result within 12 hours either side and why it isn't a match.
    Returns [{game, nearest or None, reason}]."""
    out = []
    for g in sorted(db.ea_unmatched(guild_id), key=lambda r: -r["played_at"])[:limit]:
        played = _utc(g["played_at"])
        nearby = db.ea_nearby_results(guild_id, _sql_time(played - timedelta(hours=12)), _sql_time(played + timedelta(hours=12)))
        game = {k: g[k] for k in ("club_a", "score_a", "club_b", "score_b", "played_at")}
        if not nearby:
            out.append({"game": g, "nearest": None, "reason": "no NTF result within 12 hours: probably not an NTF game"})
            continue
        gap = lambda r: (datetime.strptime(r["reported_at"], "%Y-%m-%d %H:%M:%S") - played).total_seconds() / 60
        same_clubs = [r for r in nearby if {_key(r["club_a"]), _key(r["club_b"])} == {_key(g["club_a"]), _key(g["club_b"])}]
        open_ones = [r for r in same_clubs if r["real_game"] and not r["taken"]]
        best = min(open_ones or same_clubs or nearby, key=lambda r: abs(gap(r)))
        minutes = round(gap(best))
        if not same_clubs:
            reason = (f"the NTF teams around then were named {best['club_a']} and {best['club_b']}, but in EA it was "
                      f"{g['club_a']} vs {g['club_b']}")
        elif not open_ones:
            reason = ("every NTF result between these clubs around then is already matched to another EA game, or was a "
                      "test session — probably a game outside NTF")
        elif not score_fits(game, best):
            reason = (f"different score: NTF has {best['club_a']} {best['score_a']}-{best['score_b']} {best['club_b']}"
                      + (" (penalties)" if best["went_to_pens"] else ""))
        elif minutes < -MATCH_WINDOW_BEFORE.total_seconds() / 60 or minutes > MATCH_WINDOW_AFTER.total_seconds() / 60:
            reason = (f"reported {abs(minutes)} minutes {'after' if minutes > 0 else 'before'} EA's time, outside the "
                      f"{int(MATCH_WINDOW_BEFORE.total_seconds() // 60)} min before / "
                      f"{int(MATCH_WINDOW_AFTER.total_seconds() // 3600)} hours after window")
        else:
            reason = "it should match: send the stats again"
        out.append({"game": g, "nearest": {**best, "minutes": minutes}, "reason": reason})
    return out
