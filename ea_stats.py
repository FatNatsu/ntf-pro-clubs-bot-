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

import database as db

EA_URL = "https://proclubs.ea.com/api/fc/clubs/matches?matchType=friendlyMatch&platform={platform}&clubIds={club_id}"
DEFAULT_PLATFORM = "common-gen5"  # PS5, Xbox Series X|S and PC

# An NTF result is reported after the game ends; EA's time is when it was
# played. Allow a little clock difference before, and a late report after.
MATCH_WINDOW_BEFORE = timedelta(minutes=20)
MATCH_WINDOW_AFTER = timedelta(hours=3)

TIER_MIN_GAMES = 5
POSITIONS = ("goalkeeper", "defender", "midfielder", "forward")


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


def ea_url(club_id, platform=None) -> str:
    """The friendlies page for one club (the first, if given several)."""
    first = (club_ids(club_id) or [""])[0]
    return EA_URL.format(platform=platform or DEFAULT_PLATFORM, club_id=first)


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


def parse(text):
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
                players.append({
                    "persona_id": str(persona_id),
                    "name": str(p.get("playername") or "").strip(),
                    "club_name": club_name,
                    "pos": str(p.get("pos") or "").lower(),
                    "rating": _float(p.get("rating")),
                    "goals": _int(p.get("goals")),
                    "assists": _int(p.get("assists")),
                    "mom": _int(p.get("mom")),
                    "saves": _int(p.get("saves")),
                    "clean_sheet": 1 if _int(p.get("cleansheetsany")) > 0 else 0,
                    "seconds": _int(p.get("secondsPlayed")),
                })
        (_, club_a, score_a), (_, club_b, score_b) = clubs
        games.append({
            "match_id": str(raw["matchId"]), "played_at": _int(raw.get("timestamp")),
            "club_a": club_a, "score_a": score_a, "club_b": club_b, "score_b": score_b,
            "players": players,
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


def import_games(guild_id: int, text):
    """Saves every new game in EA's page and ties each one (and any earlier
    one still waiting) to its NTF result. Returns a summary dict:
    received, new, matched, waiting, unlinked (EA names in matched games that
    nobody has linked), not_on_team (linked players whose line was in a game
    they weren't on the NTF roster for)."""
    games = parse(text)
    new = sum(1 for g in games if db.ea_save_match(guild_id, g))
    matched = 0
    for g in sorted(db.ea_unmatched(guild_id), key=lambda r: r["played_at"]):
        game = {"club_a": g["club_a"], "score_a": g["score_a"], "club_b": g["club_b"], "score_b": g["score_b"],
                "played_at": g["played_at"]}
        ntf_id = match_game(guild_id, game)
        if ntf_id and db.ea_link_match(guild_id, g["ea_match_id"], ntf_id):
            matched += 1
    waiting = len(db.ea_unmatched(guild_id))
    learn_personas(guild_id)
    lines = credited_lines(guild_id, db.current_season(guild_id))
    return {
        "received": len(games), "new": new, "matched": matched, "waiting": waiting,
        "unlinked": sorted({ln["ea_name"] for ln in lines["unlinked"]}, key=str.casefold),
        "not_on_team": sorted({(ln["discord_id"], ln["ea_name"]) for ln in lines["not_on_team"]}),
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


def credited_lines(guild_id: int, season: int):
    """Splits this season's counted EA player lines into:
    credited  - linked to a member who played that NTF game (with 'result')
    unlinked  - nobody has linked that EA name
    not_on_team - linked, but that member wasn't on the NTF roster for it"""
    links = db.ea_get_links(guild_id)
    by_persona = {l["persona_id"]: l["discord_id"] for l in links if l["persona_id"]}
    by_name = {_key(l["ea_name"]): l["discord_id"] for l in links if not l["persona_id"]}
    rows, played = db.ea_season_rows(guild_id, season)
    out = {"credited": [], "unlinked": [], "not_on_team": []}
    for r in rows:
        who = by_persona.get(r["persona_id"]) or by_name.get(_key(r["ea_name"]))
        if who is None:
            out["unlinked"].append(r)
            continue
        result = played.get(r["ntf_match_id"], {}).get(who)
        if result is None:
            out["not_on_team"].append({**r, "discord_id": who})
            continue
        out["credited"].append({**r, "discord_id": who, "result": result})
    return out


def player_summary(guild_id: int, discord_id: int, season: int = None):
    """One member's counted EA numbers for a season, or None if none yet."""
    season = season or db.current_season(guild_id)
    mine = [r for r in credited_lines(guild_id, season)["credited"] if r["discord_id"] == discord_id]
    if not mine:
        return None
    ratings = [r["rating"] for r in mine if r["rating"] is not None]
    return {
        "games": len(mine),
        "goals": sum(r["goals"] for r in mine),
        "assists": sum(r["assists"] for r in mine),
        "avg_rating": round(sum(ratings) / len(ratings), 2) if ratings else None,
        "motm": sum(r["mom"] for r in mine),
        "clean_sheets": sum(r["clean_sheet"] for r in mine if r["pos"] in ("goalkeeper", "defender")),
        "saves": sum(r["saves"] for r in mine),
    }


def golden_boot(guild_id: int, season: int = None, limit: int = 10):
    """Most goals in counted games this season. Ties: assists, then goals per game."""
    season = season or db.current_season(guild_id)
    totals = {}
    for r in credited_lines(guild_id, season)["credited"]:
        t = totals.setdefault(r["discord_id"], {"discord_id": r["discord_id"], "goals": 0, "assists": 0, "games": 0})
        t["goals"] += r["goals"]; t["assists"] += r["assists"]; t["games"] += 1
    board = [t for t in totals.values() if t["goals"] > 0]
    board.sort(key=lambda t: (-t["goals"], -t["assists"], -(t["goals"] / t["games"])))
    return board[:limit]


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
    """Players with at least min_games counted games, ranked fairly across
    positions: each game's rating and goals+assists are compared with the
    average for that position this season (a defender is judged against
    defenders). Score = 60% rating vs position, 25% win rate in those games,
    15% goals+assists vs position. Tiers by rank: top 10% S, next 20% A,
    next 40% B, next 20% C, bottom 10% D.
    Returns (tiers {letter: [player dicts]}, players short of min_games)."""
    season = season or db.current_season(guild_id)
    lines = credited_lines(guild_id, season)["credited"]
    pos_rating, pos_ga = {}, {}
    for r in lines:
        if r["rating"] is not None:
            pos_rating.setdefault(r["pos"], []).append(r["rating"])
        pos_ga.setdefault(r["pos"], []).append(r["goals"] + r["assists"])
    avg = lambda xs: sum(xs) / len(xs) if xs else 0
    pos_rating = {k: avg(v) for k, v in pos_rating.items()}
    pos_ga = {k: avg(v) for k, v in pos_ga.items()}

    per = {}
    for r in lines:
        p = per.setdefault(r["discord_id"], {"games": 0, "wins": 0, "rating_diff": [], "ga_diff": [], "ratings": []})
        p["games"] += 1
        p["wins"] += r["result"] == "win"
        if r["rating"] is not None:
            p["rating_diff"].append(r["rating"] - pos_rating.get(r["pos"], r["rating"]))
            p["ratings"].append(r["rating"])
        p["ga_diff"].append(r["goals"] + r["assists"] - pos_ga.get(r["pos"], 0))
    eligible = {k: v for k, v in per.items() if v["games"] >= min_games}
    short = sorted(((k, v["games"]) for k, v in per.items() if v["games"] < min_games), key=lambda x: -x[1])
    if not eligible:
        return {}, short
    rating_p = _percentiles({k: avg(v["rating_diff"]) for k, v in eligible.items()})
    win_p = _percentiles({k: v["wins"] / v["games"] for k, v in eligible.items()})
    ga_p = _percentiles({k: avg(v["ga_diff"]) for k, v in eligible.items()})
    scored = sorted(eligible, key=lambda k: -(0.6 * rating_p[k] + 0.25 * win_p[k] + 0.15 * ga_p[k]))
    tiers = {letter: [] for letter, _ in TIER_CUTS}
    n = len(scored)
    for i, k in enumerate(scored):
        letter = next(letter for letter, cut in TIER_CUTS if i / n < cut)
        v = eligible[k]
        tiers[letter].append({
            "discord_id": k, "games": v["games"],
            "avg_rating": round(avg(v["ratings"]), 2) if v["ratings"] else None,
            "win_rate": round(100 * v["wins"] / v["games"]),
        })
    return tiers, short


def bookmarklet(webhook_url: str, clubs, platform, bot_id: int) -> str:
    """The "Send to NTF" bookmark, for one or more clubs (EA shows one club per
    page). Clicked anywhere but a club's EA friendlies page, it opens the first
    club's. Clicked there, it reads that page and the other clubs' pages (the
    browser opening them, as if each were opened by hand), joins the games and
    sends them to the hidden inbox channel as one file, mentioning the bot so
    it's always read. If EA won't let it read the other pages, it sends what it
    has and opens the next club's page for another click instead."""
    ids = club_ids(clubs)
    urls = [ea_url(c, platform) for c in ids]
    js = (
        "(()=>{"
        f"const C={json.dumps(ids)},U={json.dumps(urls)},W={json.dumps(webhook_url)},K='ntfSent';"
        "const here=new URLSearchParams(location.search);"
        "if(!location.href.startsWith('https://proclubs.ea.com/api/fc/clubs/matches')||here.get('matchType')!=='friendlyMatch'"
        "||!C.includes(here.get('clubIds'))){location.href=U[0];return}"
        "const read=t=>{let i=t.search(/[\\[{]/);try{let d=JSON.parse(t.slice(i));return Array.isArray(d)?d:null}catch(e){return null}};"
        "const mine=read((document.querySelector('pre')||document.body).innerText);"
        "if(!mine){alert('NTF: no stats on this page yet. Reload it, then click Send to NTF again.');return}"
        "const send=(games,done,next)=>{const seen={},all=games.filter(g=>g&&!seen[g.matchId]&&(seen[g.matchId]=1));"
        "if(!all.length){done();return}"
        "const f=new FormData();"
        f"f.append('payload_json',JSON.stringify({{content:'<@{bot_id}> EA stats: '+all.length+' games',allowed_mentions:{{users:['{bot_id}']}}}}));"
        "f.append('files[0]',new Blob([JSON.stringify(all)],{type:'application/json'}),'ea_matches.json');"
        "fetch(W,{method:'POST',body:f,mode:'no-cors'}).then(done)"
        ".catch(()=>alert('NTF: could not send. Press Ctrl+S to save this page, then use /ea_import in Discord.'))};"
        "const cur=here.get('clubIds'),others=U.filter((u,i)=>C[i]!==cur);"
        "Promise.all(others.map(u=>fetch(u,{credentials:'include'}).then(r=>r.ok?r.text():Promise.reject()).then(t=>read(t)||Promise.reject())))"
        ".then(lists=>send([].concat(mine,...lists),()=>{try{sessionStorage.removeItem(K)}catch(e){}"
        "alert('NTF: sent all '+C.length+' clubs. NTF will confirm in Discord.')}))"
        ".catch(()=>{let done=[];try{done=JSON.parse(sessionStorage.getItem(K)||'[]')}catch(e){}"
        "if(!done.includes(cur))done.push(cur);const left=C.filter(c=>!done.includes(c));"
        "send(mine,()=>{if(left.length){try{sessionStorage.setItem(K,JSON.stringify(done))}catch(e){}"
        "alert('NTF: sent this club ('+done.length+' of '+C.length+'). Click Send to NTF again on the next page.');"
        "location.href=U[C.indexOf(left[0])]}else{try{sessionStorage.removeItem(K)}catch(e){}"
        "alert('NTF: sent all '+C.length+' clubs. NTF will confirm in Discord.')}})})"
        "})()"
    )
    return "javascript:" + js
