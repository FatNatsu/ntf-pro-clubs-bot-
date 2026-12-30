"""
All persistence lives here. Plain sqlite3, no ORM.

Every server (guild) the bot joins gets its OWN players, clubs, captains,
MMR and leaderboard - nothing here is shared across servers. Sessions,
teams, and matches were already implicitly guild-scoped (every session
belongs to exactly one guild), but players/clubs/match-history needed an
explicit guild_id since the same Discord account or club name can appear
in more than one server.
"""

import sqlite3
import contextlib
import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS players (
    guild_id        INTEGER NOT NULL,
    discord_id      INTEGER NOT NULL,
    display_name    TEXT NOT NULL,
    mmr             INTEGER NOT NULL DEFAULT 1200,
    wins            INTEGER NOT NULL DEFAULT 0,
    losses          INTEGER NOT NULL DEFAULT 0,
    is_captain      INTEGER NOT NULL DEFAULT 0,
    is_na           INTEGER NOT NULL DEFAULT 0,
    is_ghost        INTEGER NOT NULL DEFAULT 0,
    is_girl         INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (guild_id, discord_id)
);

CREATE TABLE IF NOT EXISTS clubs (
    guild_id        INTEGER NOT NULL,
    name            TEXT NOT NULL,
    PRIMARY KEY (guild_id, name)
);

CREATE TABLE IF NOT EXISTS sessions (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id        INTEGER NOT NULL,
    mode            TEXT NOT NULL,               -- 'rivals' | 'league'
    status          TEXT NOT NULL DEFAULT 'active', -- active | ended
    category_id     INTEGER,
    bench_channel_id        INTEGER,
    control_channel_id      INTEGER,
    progress_channel_id     INTEGER,
    winning_team_id INTEGER,
    created_at      TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS teams (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id      INTEGER NOT NULL,
    club_name       TEXT NOT NULL,
    voice_channel_id INTEGER,
    captain_id      INTEGER,
    FOREIGN KEY(session_id) REFERENCES sessions(id)
);

CREATE TABLE IF NOT EXISTS team_members (
    team_id         INTEGER NOT NULL,
    player_id       INTEGER NOT NULL,
    role            TEXT NOT NULL DEFAULT 'player', -- player | sub | spectator
    PRIMARY KEY (team_id, player_id)
);

CREATE TABLE IF NOT EXISTS matches (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id      INTEGER NOT NULL,
    team_a_id       INTEGER NOT NULL,
    team_b_id       INTEGER NOT NULL,
    round_no        INTEGER NOT NULL,
    winner_team_id  INTEGER,
    score_a         INTEGER,
    score_b         INTEGER,
    status          TEXT NOT NULL DEFAULT 'pending', -- pending | reported
    reported_at     TEXT,
    FOREIGN KEY(session_id) REFERENCES sessions(id)
);

-- One row per player per reported match: powers /player_stats (recent form,
-- best club, most-played-with teammate). guild_id is denormalized here
-- (also derivable via match->session->guild) purely so these lookups don't
-- need a 3-way join.
CREATE TABLE IF NOT EXISTS match_participants (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id        INTEGER NOT NULL,
    match_id        INTEGER NOT NULL,
    session_id      INTEGER NOT NULL,
    player_id       INTEGER NOT NULL,
    team_id         INTEGER NOT NULL,
    club_name       TEXT NOT NULL,
    result          TEXT NOT NULL,   -- 'win' | 'loss'
    mmr_delta       INTEGER NOT NULL DEFAULT 0,  -- exact MMR change this match caused, so it can be precisely reversed later
    mode            TEXT,            -- 'rivals' | 'league' - lets player recent form/streak split by mode too
    created_at      TEXT DEFAULT CURRENT_TIMESTAMP
);

-- One row per side per reported match: powers /club_stats.
CREATE TABLE IF NOT EXISTS club_match_results (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id        INTEGER NOT NULL,
    match_id        INTEGER NOT NULL,
    club_name       TEXT NOT NULL,
    result          TEXT NOT NULL,   -- 'win' | 'loss'
    mode            TEXT,            -- 'rivals' | 'league' - lets club records split by mode too
    created_at      TEXT DEFAULT CURRENT_TIMESTAMP
);

-- One row per guild: where the PERMANENT in-progress / leaderboard channels
-- live, set up once via /ntf_setup and reused by every session after that.
CREATE TABLE IF NOT EXISTS guild_config (
    guild_id                INTEGER PRIMARY KEY,
    progress_channel_id     INTEGER,
    leaderboard_channel_id  INTEGER,
    leaderboard_message_id  INTEGER,
    queue_channel_id        INTEGER,
    history_channel_id      INTEGER,
    leaderboard_message_id_rivals  INTEGER,
    leaderboard_message_id_league  INTEGER,
    admin_log_channel_id    INTEGER,
    season_archive_channel_id INTEGER,
    season_started_at       TEXT
);

-- Separate MMR/wins/losses per mode (rivals vs league). Captain and NA
-- status stay on the players table above - those are shared across both
-- modes by design, only MMR/win-loss are split.
CREATE TABLE IF NOT EXISTS player_mode_stats (
    guild_id        INTEGER NOT NULL,
    discord_id      INTEGER NOT NULL,
    mode            TEXT NOT NULL,               -- 'rivals' | 'league'
    mmr             INTEGER NOT NULL DEFAULT 1200,
    wins            INTEGER NOT NULL DEFAULT 0,
    losses          INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (guild_id, discord_id, mode)
);

-- Each player's record at the end of every season, per mode (written by the
-- season reset just before visible stats go back to the start). Powers the
-- Season menu on player profiles.
CREATE TABLE IF NOT EXISTS season_records (
    guild_id        INTEGER NOT NULL,
    season_number   INTEGER NOT NULL,
    discord_id      INTEGER NOT NULL,
    mode            TEXT NOT NULL,
    mmr             INTEGER NOT NULL,
    wins            INTEGER NOT NULL,
    losses          INTEGER NOT NULL,
    PRIMARY KEY (guild_id, season_number, discord_id, mode)
);

-- Server mutes the bot applied to spectators, so they can be lifted after a
-- restart (the bot's memory of who it muted is lost when it restarts).
CREATE TABLE IF NOT EXISTS bot_mutes (
    guild_id        INTEGER NOT NULL,
    user_id         INTEGER NOT NULL,
    session_id      INTEGER NOT NULL,
    PRIMARY KEY (guild_id, user_id)
);

-- The Golden Crown winner of every season, per mode.
CREATE TABLE IF NOT EXISTS ea_own_clubs (
    guild_id        INTEGER NOT NULL,
    club_id         TEXT NOT NULL,
    name            TEXT NOT NULL,
    PRIMARY KEY (guild_id, club_id)
);

CREATE TABLE IF NOT EXISTS season_podium (
    guild_id        INTEGER NOT NULL,
    season_number   INTEGER NOT NULL,
    mode            TEXT NOT NULL,
    place           INTEGER NOT NULL,
    discord_id      INTEGER NOT NULL,
    PRIMARY KEY (guild_id, season_number, mode, place)
);

CREATE TABLE IF NOT EXISTS season_crowns (
    guild_id        INTEGER NOT NULL,
    season_number   INTEGER NOT NULL,
    mode            TEXT NOT NULL,
    discord_id      INTEGER,
    PRIMARY KEY (guild_id, season_number, mode)
);
-- EA friendly stats (18 Dec 2026). An admin opens the club's EA match page in
-- their own browser and sends it to the bot ("Send to NTF" bookmark or
-- /ea_import). Each EA game is matched to the NTF result it belongs to; only
-- matched games count toward stats and awards.
CREATE TABLE IF NOT EXISTS ea_links (
    guild_id        INTEGER NOT NULL,
    discord_id      INTEGER NOT NULL,
    ea_name         TEXT NOT NULL,              -- the EA name they linked, as typed
    persona_id      TEXT,                       -- EA's permanent player id, learned the first time that name shows up in a game
    PRIMARY KEY (guild_id, discord_id)
);

CREATE TABLE IF NOT EXISTS ea_matches (
    guild_id        INTEGER NOT NULL,
    ea_match_id     TEXT NOT NULL,
    played_at       INTEGER NOT NULL,           -- EA's unix timestamp
    club_a          TEXT, score_a INTEGER,
    club_b          TEXT, score_b INTEGER,
    ntf_match_id    INTEGER,                    -- the NTF result this game is, once matched
    received_at     TEXT DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (guild_id, ea_match_id)
);

-- Performance Score per player per NTF game (18 Dec 2026), and the MMR top-up
-- it gave (applied=1) or would have given in practice mode (applied=0).
CREATE TABLE IF NOT EXISTS ea_performance (
    guild_id        INTEGER NOT NULL,
    ntf_match_id    INTEGER NOT NULL,
    discord_id      INTEGER NOT NULL,
    ps              REAL NOT NULL,
    mmr_delta       INTEGER NOT NULL,
    mode            TEXT,
    applied         INTEGER NOT NULL DEFAULT 0,
    created_at      TEXT DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (guild_id, ntf_match_id, discord_id)
);

CREATE TABLE IF NOT EXISTS ea_player_stats (
    guild_id        INTEGER NOT NULL,
    ea_match_id     TEXT NOT NULL,
    persona_id      TEXT NOT NULL,
    ea_name         TEXT NOT NULL,
    club_name       TEXT,
    pos             TEXT,                       -- goalkeeper | defender | midfielder | forward
    rating          REAL,
    goals           INTEGER NOT NULL DEFAULT 0,
    assists         INTEGER NOT NULL DEFAULT 0,
    mom             INTEGER NOT NULL DEFAULT 0,
    saves           INTEGER NOT NULL DEFAULT 0,
    clean_sheet     INTEGER NOT NULL DEFAULT 0,
    seconds         INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (guild_id, ea_match_id, persona_id)
);
"""


@contextlib.contextmanager
def get_conn():
    conn = sqlite3.connect(config.DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db():
    with get_conn() as conn:
        conn.executescript(SCHEMA)
        # Lightweight migration: CREATE TABLE IF NOT EXISTS won't add a new
        # column to a table that already exists (which it does, on the
        # persistent volume, for anyone who set this bot up before this
        # column was added) - so add it here if it's missing.
        try:
            conn.execute("ALTER TABLE players ADD COLUMN is_na INTEGER NOT NULL DEFAULT 0")
        except sqlite3.OperationalError:
            pass  # column already exists
        try:
            conn.execute("ALTER TABLE players ADD COLUMN is_ghost INTEGER NOT NULL DEFAULT 0")
        except sqlite3.OperationalError:
            pass  # column already exists
        try:
            conn.execute("ALTER TABLE players ADD COLUMN is_girl INTEGER NOT NULL DEFAULT 0")
        except sqlite3.OperationalError:
            pass  # column already exists
        try:
            conn.execute("ALTER TABLE match_participants ADD COLUMN mmr_delta INTEGER NOT NULL DEFAULT 0")
        except sqlite3.OperationalError:
            pass  # column already exists
        try:
            # the exact hidden MMR change a result made (skill-based since
            # 18 Dec 2026), so an undo reverses it precisely; NULL on older rows
            conn.execute("ALTER TABLE match_participants ADD COLUMN hidden_delta INTEGER")
        except sqlite3.OperationalError:
            pass  # column already exists
        try:
            conn.execute("ALTER TABLE guild_config ADD COLUMN admin_log_channel_id INTEGER")
        except sqlite3.OperationalError:
            pass  # column already exists
        try:
            conn.execute("ALTER TABLE guild_config ADD COLUMN season_archive_channel_id INTEGER")
        except sqlite3.OperationalError:
            pass  # column already exists
        try:
            conn.execute("ALTER TABLE guild_config ADD COLUMN season_started_at TEXT")
        except sqlite3.OperationalError:
            pass  # column already exists
        # hidden_mmr: a second rating per mode that seasons never reset - used
        # only to build fair teams (NULL = same as mmr, nothing recorded yet).
        # last_season_mmr: where the player's visible MMR finished last season.
        # hidden_games: games counted in the hidden MMR (never reset) - new
        # players move faster until they've played HIDDEN_NEW_GAMES.
        for column in ("hidden_mmr INTEGER", "last_season_mmr INTEGER", "hidden_games INTEGER NOT NULL DEFAULT 0"):
            try:
                conn.execute(f"ALTER TABLE player_mode_stats ADD COLUMN {column}")
            except sqlite3.OperationalError:
                pass  # column already exists
        # season_days: how long the running season lasts, saved when it starts
        # (60 from Season 2 on; Season 1 started before this and keeps 30)
        for column in ("season_days INTEGER", "season_number INTEGER", "season_warned INTEGER", "crown_rivals_id INTEGER", "crown_league_id INTEGER",
                       "crown_rivals_2_id INTEGER", "crown_league_2_id INTEGER",
                       "crown_rivals_3_id INTEGER", "crown_league_3_id INTEGER"):
            try:
                conn.execute(f"ALTER TABLE guild_config ADD COLUMN {column}")
            except sqlite3.OperationalError:
                pass  # column already exists
        try:
            conn.execute("ALTER TABLE sessions ADD COLUMN winning_team_id INTEGER")
        except sqlite3.OperationalError:
            pass  # column already exists
        # went_to_pens: the match was won in a shootout (its score columns
        # then hold no goals, since shootout goals never count toward GD).
        # Old rows default to 0. Additive only - nothing existing changes.
        try:
            conn.execute("ALTER TABLE matches ADD COLUMN went_to_pens INTEGER NOT NULL DEFAULT 0")
        except sqlite3.OperationalError:
            pass  # column already exists
        # Season history (Founder decision, 27 Nov 2026): every session, match
        # result and club result is tagged with its season and kept, instead of
        # being deleted at the season reset. season_session_no is the number
        # people see ("Session #3"), which starts from 1 every season.
        for table, column in (("sessions", "season_number INTEGER"), ("sessions", "season_session_no INTEGER"),
                              ("sessions", "category_ids TEXT"),
                              ("guild_config", "end_vc_id INTEGER"),
                              ("match_participants", "season_number INTEGER"), ("club_match_results", "season_number INTEGER")):
            try:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {column}")
            except sqlite3.OperationalError:
                pass  # column already exists
        # Rows from before this change all belong to the season running now
        # (earlier seasons were deleted by the old reset). Sessions keep their
        # old number, which the old reset already restarted every season.
        conn.execute(
            "UPDATE sessions SET season_number = COALESCE((SELECT season_number FROM guild_config g "
            "WHERE g.guild_id = sessions.guild_id), 1) WHERE season_number IS NULL"
        )
        conn.execute("UPDATE sessions SET season_session_no = id WHERE season_session_no IS NULL")
        conn.execute(
            "UPDATE match_participants SET season_number = COALESCE("
            "(SELECT s.season_number FROM sessions s WHERE s.id = match_participants.session_id), "
            "(SELECT season_number FROM guild_config g WHERE g.guild_id = match_participants.guild_id), 1) "
            "WHERE season_number IS NULL"
        )
        conn.execute(
            "UPDATE club_match_results SET season_number = COALESCE("
            "(SELECT s.season_number FROM matches m JOIN sessions s ON s.id = m.session_id WHERE m.id = club_match_results.match_id), "
            "(SELECT season_number FROM guild_config g WHERE g.guild_id = club_match_results.guild_id), 1) "
            "WHERE season_number IS NULL"
        )
        # EA stats setup (18 Dec 2026): the club whose EA page is read, and the
        # hidden channel + webhook the "Send to NTF" bookmark posts into.
        for column in ("ea_club_id TEXT", "ea_platform TEXT", "ea_inbox_channel_id INTEGER", "ea_webhook_id INTEGER",
                       "perf_mmr_on INTEGER", "tier_channel_id INTEGER", "tier_message_id INTEGER",
                       "tier_message_season INTEGER", "ea_link_required INTEGER"):
            try:
                conn.execute(f"ALTER TABLE guild_config ADD COLUMN {column}")
            except sqlite3.OperationalError:
                pass  # column already exists
        # Division games (EA league/playoff, 18 Dec 2026): kind is friendly |
        # league | playoff; division games carry the NTF season they count in.
        for column in ("kind TEXT NOT NULL DEFAULT 'friendly'", "season_number INTEGER"):
            try:
                conn.execute(f"ALTER TABLE ea_matches ADD COLUMN {column}")
            except sqlite3.OperationalError:
                pass  # column already exists
        # tackles (18 Dec 2026): games received before this show 0. Passes,
        # shots, red cards and goals conceded (18 Dec 2026, later): NULL for
        # games received before, so those games are left out of them, not 0.
        for column in ("tackles INTEGER NOT NULL DEFAULT 0", "tackle_attempts INTEGER NOT NULL DEFAULT 0",
                       "passes INTEGER", "pass_attempts INTEGER", "shots INTEGER", "red_cards INTEGER", "conceded INTEGER"):
            try:
                conn.execute(f"ALTER TABLE ea_player_stats ADD COLUMN {column}")
            except sqlite3.OperationalError:
                pass  # column already exists
        try:
            conn.execute("ALTER TABLE guild_config ADD COLUMN history_channel_id INTEGER")
        except sqlite3.OperationalError:
            pass  # column already exists
        try:
            conn.execute("ALTER TABLE guild_config ADD COLUMN leaderboard_message_id_rivals INTEGER")
        except sqlite3.OperationalError:
            pass  # column already exists
        try:
            conn.execute("ALTER TABLE guild_config ADD COLUMN leaderboard_message_id_league INTEGER")
        except sqlite3.OperationalError:
            pass  # column already exists
        try:
            conn.execute("ALTER TABLE club_match_results ADD COLUMN mode TEXT")
        except sqlite3.OperationalError:
            pass  # column already exists
        try:
            conn.execute("ALTER TABLE match_participants ADD COLUMN mode TEXT")
        except sqlite3.OperationalError:
            pass  # column already exists

        if "keeper_override" not in {r[1] for r in conn.execute("PRAGMA table_info(ea_player_stats)")}:
            conn.execute("ALTER TABLE ea_player_stats ADD COLUMN keeper_override INTEGER")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS keeper_corrections (
                id INTEGER PRIMARY KEY, guild_id INTEGER, match_id INTEGER,
                ea_match_id TEXT, persona_id TEXT, member_id INTEGER, admin_id INTEGER,
                old_credit INTEGER, new_credit INTEGER, created_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
        """)

        # Older imports relied on cleansheetsany. Repair all seasons only
        # when the stored club identifies one side and the opponent scored zero.
        conn.execute("""
            UPDATE ea_player_stats AS p SET clean_sheet=1, pos='goalkeeper'
            WHERE p.keeper_override IS NULL AND p.clean_sheet=0 AND lower(trim(p.pos)) IN ('goalkeeper', 'gk')
              AND coalesce(p.conceded, 0)=0
              AND EXISTS (
                  SELECT 1 FROM ea_matches AS m
                  WHERE m.guild_id=p.guild_id AND m.ea_match_id=p.ea_match_id
                    AND trim(m.club_a)<>'' AND trim(m.club_b)<>''
                    AND trim(m.club_a)<>trim(m.club_b)
                    AND ((p.club_name=m.club_a AND m.score_b=0)
                      OR (p.club_name=m.club_b AND m.score_a=0))
              )
        """)

        # One-time backfill: existing club_match_results rows predate the
        # mode column and have NULL there - fill them in from the session
        # each match actually belonged to, via the same join path used at
        # query time, so historical club records split correctly by mode
        # too instead of just the rows recorded going forward.
        conn.execute(
            "UPDATE club_match_results SET mode = ("
            "  SELECT s.mode FROM matches m JOIN sessions s ON m.session_id = s.id "
            "  WHERE m.id = club_match_results.match_id"
            ") WHERE mode IS NULL"
        )

        # Same backfill for match_participants, so historical player recent
        # form/streak split correctly by mode too, not just new results.
        conn.execute(
            "UPDATE match_participants SET mode = ("
            "  SELECT s.mode FROM matches m JOIN sessions s ON m.session_id = s.id "
            "  WHERE m.id = match_participants.match_id"
            ") WHERE mode IS NULL"
        )

        # One-time backfill: seed player_mode_stats for every existing
        # player from their current combined mmr/wins/losses, so nobody's
        # progress vanishes the moment MMR splits into per-mode tracking.
        # INSERT OR IGNORE makes this safe to run on every startup - once a
        # player has real rivals/league rows, this never touches them again.
        existing_players = conn.execute("SELECT guild_id, discord_id, mmr, wins, losses FROM players").fetchall()
        for p in existing_players:
            for mode in ("rivals", "league"):
                conn.execute(
                    "INSERT OR IGNORE INTO player_mode_stats (guild_id, discord_id, mode, mmr, wins, losses) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (p["guild_id"], p["discord_id"], mode, p["mmr"], p["wins"], p["losses"]),
                )


# ---------------------------------------------------------------------------
# Player helpers (per-guild)
# ---------------------------------------------------------------------------

def ensure_player(guild_id: int, discord_id: int, display_name: str):
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO players (guild_id, discord_id, display_name, mmr) "
            "VALUES (?, ?, ?, ?) ON CONFLICT(guild_id, discord_id) DO UPDATE SET display_name=excluded.display_name",
            (guild_id, discord_id, display_name, config.STARTING_MMR),
        )


def get_player(guild_id: int, discord_id: int):
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM players WHERE guild_id=? AND discord_id=?", (guild_id, discord_id)
        ).fetchone()
        return dict(row) if row else None


def set_captain(guild_id: int, discord_id: int, is_captain: bool):
    with get_conn() as conn:
        conn.execute(
            "UPDATE players SET is_captain=? WHERE guild_id=? AND discord_id=?",
            (1 if is_captain else 0, guild_id, discord_id),
        )


def get_captains(guild_id: int):
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM players WHERE guild_id=? AND is_captain=1", (guild_id,)).fetchall()
        return [dict(r) for r in rows]


def set_na(guild_id: int, discord_id: int, is_na: bool):
    with get_conn() as conn:
        conn.execute(
            "UPDATE players SET is_na=? WHERE guild_id=? AND discord_id=?",
            (1 if is_na else 0, guild_id, discord_id),
        )


def get_na_players(guild_id: int):
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM players WHERE guild_id=? AND is_na=1", (guild_id,)).fetchall()
        return [dict(r) for r in rows]


def set_ghost(guild_id: int, discord_id: int, is_ghost: bool):
    with get_conn() as conn:
        conn.execute(
            "UPDATE players SET is_ghost=? WHERE guild_id=? AND discord_id=?",
            (1 if is_ghost else 0, guild_id, discord_id),
        )


def get_ghosts(guild_id: int):
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM players WHERE guild_id=? AND is_ghost=1", (guild_id,)).fetchall()
        return [dict(r) for r in rows]


def set_girl(guild_id: int, discord_id: int, is_girl: bool):
    with get_conn() as conn:
        conn.execute(
            "UPDATE players SET is_girl=? WHERE guild_id=? AND discord_id=?",
            (1 if is_girl else 0, guild_id, discord_id),
        )


def get_girls(guild_id: int):
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM players WHERE guild_id=? AND is_girl=1", (guild_id,)).fetchall()
        return [dict(r) for r in rows]


# ---------------------------------------------------------------------------
# Per-mode MMR/wins/losses - captain and NA status above stay shared across
# both modes; only these are actually split.
# ---------------------------------------------------------------------------

def ensure_player_mode_stats(guild_id: int, discord_id: int, mode: str):
    with get_conn() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO player_mode_stats (guild_id, discord_id, mode, mmr) VALUES (?, ?, ?, ?)",
            (guild_id, discord_id, mode, config.STARTING_MMR),
        )


def get_player_mode_stats(guild_id: int, discord_id: int, mode: str):
    """Auto-creates a default row (starting MMR, 0W-0L) if this player has
    never had a result recorded in this specific mode yet."""
    ensure_player_mode_stats(guild_id, discord_id, mode)
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM player_mode_stats WHERE guild_id=? AND discord_id=? AND mode=?",
            (guild_id, discord_id, mode),
        ).fetchone()
        return dict(row)


def update_mode_mmr(guild_id: int, discord_id: int, mode: str, new_mmr: int, won: bool):
    """The per-mode equivalent of update_mmr - records a full match result
    (new MMR + win/loss increment) for this specific mode only."""
    ensure_player_mode_stats(guild_id, discord_id, mode)
    with get_conn() as conn:
        # the hidden rating moves by exactly what this result moved the
        # visible one (every value on the right is read before the update)
        hidden = "hidden_mmr=MAX(0, COALESCE(hidden_mmr, mmr) + (? - mmr))"
        if won:
            conn.execute(
                f"UPDATE player_mode_stats SET {hidden}, mmr=?, wins=wins+1 WHERE guild_id=? AND discord_id=? AND mode=?",
                (new_mmr, new_mmr, guild_id, discord_id, mode),
            )
        else:
            conn.execute(
                f"UPDATE player_mode_stats SET {hidden}, mmr=?, losses=losses+1 WHERE guild_id=? AND discord_id=? AND mode=?",
                (new_mmr, new_mmr, guild_id, discord_id, mode),
            )


def _row_get(row, key):
    try:
        return row[key]
    except (IndexError, KeyError):
        return None


def _hidden_undo(p):
    """What to take back off the hidden MMR when undoing a result: the exact
    skill-based change if recorded, else (older results) the ladder change."""
    h = _row_get(p, "hidden_delta")
    return h if h is not None else p["mmr_delta"]


def hidden_history(guild_id: int) -> list:
    """Every real (non-test) result in play order, for rebuilding hidden MMR:
    [{'match_id', 'mode', 'team_a': [ids], 'team_b': [ids], 'a_won', 'extra'}].
    'extra' holds the Performance Score top-ups actually applied to that game."""
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT mp.match_id, mp.mode, mp.player_id, mp.team_id, mp.result FROM match_participants mp "
            "JOIN matches m ON m.id = mp.match_id WHERE mp.guild_id=? AND m.status='reported' AND mp.mode IS NOT NULL "
            "ORDER BY COALESCE(m.reported_at, mp.created_at), m.id, mp.id",
            (guild_id,),
        ).fetchall()
        perf = {}
        try:
            for r in conn.execute(
                "SELECT ntf_match_id, discord_id, mmr_delta FROM ea_performance WHERE guild_id=? AND applied=1", (guild_id,)
            ).fetchall():
                perf.setdefault(r[0], {})[r[1]] = r[2]
        except sqlite3.OperationalError:
            pass
    games, order = {}, []
    for r in rows:
        g = games.get(r["match_id"])
        if g is None:
            g = games[r["match_id"]] = {"match_id": r["match_id"], "mode": r["mode"], "teams": {}, "winner": None,
                                        "extra": perf.get(r["match_id"], {})}
            order.append(r["match_id"])
        g["teams"].setdefault(r["team_id"], []).append(r["player_id"])
        if r["result"] == "win":
            g["winner"] = r["team_id"]
    out = []
    for mid in order:
        g = games[mid]
        if len(g["teams"]) != 2 or g["winner"] is None:
            continue
        (ta, a_ids), (tb, b_ids) = sorted(g["teams"].items())
        out.append({"match_id": mid, "mode": g["mode"], "team_a": a_ids, "team_b": b_ids,
                    "a_won": g["winner"] == ta, "extra": g["extra"]})
    return out


def apply_hidden_rebuild(guild_id: int, values: dict) -> int:
    """Writes rebuilt hidden MMR: values {(discord_id, mode): (rating, games)},
    all in one transaction. Visible MMR, wins and losses are not touched.
    Returns how many players were updated."""
    with get_conn() as conn:
        for (pid, mode), (rating, games) in values.items():
            conn.execute(
                "INSERT OR IGNORE INTO player_mode_stats (guild_id, discord_id, mode, mmr) VALUES (?, ?, ?, ?)",
                (guild_id, pid, mode, config.STARTING_MMR),
            )
            conn.execute(
                "UPDATE player_mode_stats SET hidden_mmr=?, hidden_games=? WHERE guild_id=? AND discord_id=? AND mode=?",
                (max(0, rating), games, guild_id, pid, mode),
            )
    return len(values)


def balance_rating(guild_id: int, discord_id: int, mode: str) -> int:
    """The rating teams and sub picks are balanced on: the hidden MMR, which
    carries over between seasons. Same as the visible MMR until a result or
    a season reset has given the player a hidden one."""
    stats = get_player_mode_stats(guild_id, discord_id, mode)
    return stats["hidden_mmr"] if stats.get("hidden_mmr") is not None else stats["mmr"]


def set_hidden_mmr(guild_id: int, discord_id: int, mode: str, value: int):
    """Admin: set a player's hidden MMR directly (for example from an old
    season's leaderboard). Their visible MMR and record are not touched."""
    ensure_player_mode_stats(guild_id, discord_id, mode)
    with get_conn() as conn:
        conn.execute(
            "UPDATE player_mode_stats SET hidden_mmr=? WHERE guild_id=? AND discord_id=? AND mode=?",
            (max(0, value), guild_id, discord_id, mode),
        )


def hidden_leaderboard(guild_id: int, mode: str, limit: int = 25):
    """Real players ordered by hidden MMR, for the admin-only view."""
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT discord_id, mmr, COALESCE(hidden_mmr, mmr) AS hidden_mmr, last_season_mmr "
            "FROM player_mode_stats WHERE guild_id=? AND mode=? AND discord_id>0 "
            "ORDER BY COALESCE(hidden_mmr, mmr) DESC LIMIT ?",
            (guild_id, mode, limit),
        ).fetchall()
        return [dict(r) for r in rows]


def set_mode_mmr(guild_id: int, discord_id: int, mode: str, new_mmr: int):
    """Admin correction - sets MMR directly for one mode, without touching
    win/loss counts."""
    ensure_player_mode_stats(guild_id, discord_id, mode)
    with get_conn() as conn:
        conn.execute(
            "UPDATE player_mode_stats SET mmr=? WHERE guild_id=? AND discord_id=? AND mode=?",
            (max(0, new_mmr), guild_id, discord_id, mode),
        )


def bump_mode_mmr(guild_id: int, discord_id: int, mode: str, amount: int):
    """Adds amount to a player's MMR in one mode without touching win/loss -
    used for the session-win bonus."""
    ensure_player_mode_stats(guild_id, discord_id, mode)
    with get_conn() as conn:
        conn.execute(
            "UPDATE player_mode_stats SET mmr=MAX(0, mmr+?) WHERE guild_id=? AND discord_id=? AND mode=?",
            (amount, guild_id, discord_id, mode),
        )


def deduct_mode_mmr(guild_id: int, discord_id: int, mode: str, amount: int):
    ensure_player_mode_stats(guild_id, discord_id, mode)
    with get_conn() as conn:
        conn.execute(
            "UPDATE player_mode_stats SET mmr=MAX(0, mmr-?) WHERE guild_id=? AND discord_id=? AND mode=?",
            (abs(amount), guild_id, discord_id, mode),
        )


def add_mode_wins(guild_id: int, discord_id: int, mode: str, amount: int):
    ensure_player_mode_stats(guild_id, discord_id, mode)
    with get_conn() as conn:
        row = conn.execute(
            "SELECT wins FROM player_mode_stats WHERE guild_id=? AND discord_id=? AND mode=?",
            (guild_id, discord_id, mode),
        ).fetchone()
        new_wins = row["wins"] + abs(amount)
        conn.execute(
            "UPDATE player_mode_stats SET wins=? WHERE guild_id=? AND discord_id=? AND mode=?",
            (new_wins, guild_id, discord_id, mode),
        )
        return new_wins


def deduct_mode_wins(guild_id: int, discord_id: int, mode: str, amount: int):
    ensure_player_mode_stats(guild_id, discord_id, mode)
    with get_conn() as conn:
        row = conn.execute(
            "SELECT wins FROM player_mode_stats WHERE guild_id=? AND discord_id=? AND mode=?",
            (guild_id, discord_id, mode),
        ).fetchone()
        new_wins = max(0, row["wins"] - abs(amount))
        conn.execute(
            "UPDATE player_mode_stats SET wins=? WHERE guild_id=? AND discord_id=? AND mode=?",
            (new_wins, guild_id, discord_id, mode),
        )
        return new_wins


def add_mode_losses(guild_id: int, discord_id: int, mode: str, amount: int):
    ensure_player_mode_stats(guild_id, discord_id, mode)
    with get_conn() as conn:
        row = conn.execute(
            "SELECT losses FROM player_mode_stats WHERE guild_id=? AND discord_id=? AND mode=?",
            (guild_id, discord_id, mode),
        ).fetchone()
        new_losses = row["losses"] + abs(amount)
        conn.execute(
            "UPDATE player_mode_stats SET losses=? WHERE guild_id=? AND discord_id=? AND mode=?",
            (new_losses, guild_id, discord_id, mode),
        )
        return new_losses


def deduct_mode_losses(guild_id: int, discord_id: int, mode: str, amount: int):
    ensure_player_mode_stats(guild_id, discord_id, mode)
    with get_conn() as conn:
        row = conn.execute(
            "SELECT losses FROM player_mode_stats WHERE guild_id=? AND discord_id=? AND mode=?",
            (guild_id, discord_id, mode),
        ).fetchone()
        new_losses = max(0, row["losses"] - abs(amount))
        conn.execute(
            "UPDATE player_mode_stats SET losses=? WHERE guild_id=? AND discord_id=? AND mode=?",
            (new_losses, guild_id, discord_id, mode),
        )
        return new_losses


def mode_leaderboard(guild_id: int, mode: str, limit=20, offset=0):
    """Same shape as leaderboard() but scoped to one mode - joins in
    display_name/is_captain from players for convenience."""
    with get_conn() as conn:
        if limit is None:
            rows = conn.execute(
                "SELECT p.discord_id, p.display_name, p.is_captain, pms.mmr, pms.wins, pms.losses "
                "FROM player_mode_stats pms JOIN players p ON pms.guild_id=p.guild_id AND pms.discord_id=p.discord_id "
                "WHERE pms.guild_id=? AND pms.mode=? ORDER BY pms.mmr DESC",
                (guild_id, mode),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT p.discord_id, p.display_name, p.is_captain, pms.mmr, pms.wins, pms.losses "
                "FROM player_mode_stats pms JOIN players p ON pms.guild_id=p.guild_id AND pms.discord_id=p.discord_id "
                "WHERE pms.guild_id=? AND pms.mode=? ORDER BY pms.mmr DESC LIMIT ? OFFSET ?",
                (guild_id, mode, limit, offset),
            ).fetchall()
        return [dict(r) for r in rows]


def count_mode_players(guild_id: int, mode: str) -> int:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS c FROM player_mode_stats WHERE guild_id=? AND mode=?", (guild_id, mode)
        ).fetchone()
        return row["c"]


def mode_standing(guild_id: int, discord_id: int, mode: str) -> dict:
    """Where a player stands on a mode's leaderboard: {'position', 'of',
    'gap'} - gap is the MMR needed to draw level with the player above
    (None at #1). Same order as the leaderboard."""
    ensure_player_mode_stats(guild_id, discord_id, mode)
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT discord_id, mmr FROM player_mode_stats WHERE guild_id=? AND mode=? ORDER BY mmr DESC",
            (guild_id, mode),
        ).fetchall()
    for i, r in enumerate(rows):
        if r["discord_id"] == discord_id:
            return {"position": i + 1, "of": len(rows), "gap": (rows[i - 1]["mmr"] - r["mmr"]) if i > 0 else None}
    return {"position": None, "of": len(rows), "gap": None}


def get_mode_rank_position(guild_id: int, discord_id: int, mode: str):
    """1-based position on this guild's per-mode MMR leaderboard, or None
    if untracked in that mode."""
    ensure_player_mode_stats(guild_id, discord_id, mode)
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT discord_id FROM player_mode_stats WHERE guild_id=? AND mode=? ORDER BY mmr DESC",
            (guild_id, mode),
        ).fetchall()
        for i, r in enumerate(rows, start=1):
            if r["discord_id"] == discord_id:
                return i
        return None


def season_podium(guild_id: int, mode: str):
    """The crowns (Founder decision, 18 Dec 2026): the top 3 on this mode's
    leaderboard right now - highest MMR, among real players who played at
    least one game. Ties: more wins, then fewer losses. Up to 3 dicts of
    {discord_id, mmr, wins, losses}, 1st first."""
    with get_conn() as conn:
        return [dict(r) for r in conn.execute(
            "SELECT discord_id, mmr, wins, losses FROM player_mode_stats "
            "WHERE guild_id=? AND mode=? AND discord_id>0 AND wins + losses > 0 "
            "ORDER BY mmr DESC, wins DESC, losses ASC, discord_id ASC LIMIT 3",
            (guild_id, mode),
        ).fetchall()]


def most_wins(guild_id: int, mode: str):
    """The Golden Crown: the real player with the most wins in this mode
    right now (ties: fewer losses, then higher MMR). None if nobody has won
    a game. Returns {discord_id, wins, losses, mmr}."""
    with get_conn() as conn:
        row = conn.execute(
            "SELECT discord_id, wins, losses, mmr FROM player_mode_stats "
            "WHERE guild_id=? AND mode=? AND wins>0 AND discord_id>0 "
            "ORDER BY wins DESC, losses ASC, mmr DESC LIMIT 1",
            (guild_id, mode),
        ).fetchone()
        return dict(row) if row else None


def reset_mode_leaderboard(guild_id: int, mode: str):
    """Season reset for one mode only - the other mode's stats are
    untouched. Run once per mode if you want both reset."""
    with get_conn() as conn:
        conn.execute(
            # the visible rating starts again; the hidden one carries over,
            # and where the season finished is kept for the admin view
            "UPDATE player_mode_stats SET last_season_mmr=mmr, hidden_mmr=COALESCE(hidden_mmr, mmr), "
            "mmr=?, wins=0, losses=0 WHERE guild_id=? AND mode=?",
            (config.STARTING_MMR, guild_id, mode),
        )


def prune_left_members_mode_stats(guild_id: int, active_discord_ids: set):
    """Companion to prune_left_members - also removes per-mode stats rows
    for anyone no longer in the server, across both modes."""
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT DISTINCT discord_id FROM player_mode_stats WHERE guild_id=?", (guild_id,)
        ).fetchall()
        tracked_ids = {r["discord_id"] for r in rows}
        to_remove = tracked_ids - active_discord_ids
        for discord_id in to_remove:
            conn.execute("DELETE FROM player_mode_stats WHERE guild_id=? AND discord_id=?", (guild_id, discord_id))
        return len(to_remove)


def set_mmr(guild_id: int, discord_id: int, new_mmr: int):
    """Pure MMR correction - does not touch win/loss counters."""
    with get_conn() as conn:
        conn.execute("UPDATE players SET mmr=? WHERE guild_id=? AND discord_id=?", (new_mmr, guild_id, discord_id))


def bump_mmr(guild_id: int, discord_id: int, delta: int):
    """Adds delta to a player's current MMR without touching win/loss counts
    or requiring the caller to know their current rating first - used for
    flat bonuses like the session-win bonus, as opposed to a full match
    result (which goes through update_mmr instead)."""
    with get_conn() as conn:
        conn.execute("UPDATE players SET mmr = mmr + ? WHERE guild_id=? AND discord_id=?", (delta, guild_id, discord_id))


def reset_leaderboard(guild_id: int):
    """Season reset: every player in this guild goes back to the starting
    MMR with a clean win/loss record. Match/club history is left untouched -
    only current standing resets, not the historical record."""
    with get_conn() as conn:
        conn.execute(
            "UPDATE players SET mmr=?, wins=0, losses=0 WHERE guild_id=?",
            (config.STARTING_MMR, guild_id),
        )


def reset_sessions(guild_id: int):
    """Season reset: past sessions are KEPT, tagged with their season
    (Founder decision, 27 Nov 2026 - each season keeps its own history).
    Sessions still marked active are leftovers from a bot restart mid-session
    (the caller has already checked nothing is really running), so they're
    marked ended. Returns how many sessions the ending season had."""
    season = current_season(guild_id)
    with get_conn() as conn:
        conn.execute("UPDATE sessions SET status='ended' WHERE guild_id=? AND status='active'", (guild_id,))
        return conn.execute(
            "SELECT COUNT(*) FROM sessions WHERE guild_id=? AND season_number=?", (guild_id, season)
        ).fetchone()[0]


def reset_club_records(guild_id: int, mode: str):
    """Season reset for clubs in one mode: club results are kept with their
    season and /club_stats simply shows the new season, so nothing is
    deleted. Returns how many club results the ending season had."""
    with get_conn() as conn:
        return conn.execute(
            "SELECT COUNT(*) FROM club_match_results WHERE guild_id=? AND mode=? AND season_number=?",
            (guild_id, mode, current_season(guild_id)),
        ).fetchone()[0]


def archive_season(guild_id: int, season: int, crowns: dict, podium: dict = None):
    """Saves every player's end-of-season record (per mode, players who
    played at least one game) and the Golden Crown winners, before the
    season reset puts visible stats back to the start. Safe to run twice."""
    with get_conn() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO season_records (guild_id, season_number, discord_id, mode, mmr, wins, losses) "
            "SELECT guild_id, ?, discord_id, mode, mmr, wins, losses FROM player_mode_stats "
            "WHERE guild_id=? AND discord_id>0 AND wins + losses > 0",
            (season, guild_id),
        )
        for mode, discord_id in crowns.items():
            conn.execute(
                "INSERT OR REPLACE INTO season_crowns (guild_id, season_number, mode, discord_id) VALUES (?, ?, ?, ?)",
                (guild_id, season, mode, discord_id),
            )
        for mode, ids in (podium or {}).items():
            for place, discord_id in enumerate(ids, start=1):
                conn.execute(
                    "INSERT OR REPLACE INTO season_podium (guild_id, season_number, mode, place, discord_id) VALUES (?, ?, ?, ?, ?)",
                    (guild_id, season, mode, place, discord_id),
                )


def past_seasons(guild_id: int, discord_id: int = None) -> list:
    """Ended seasons, newest first - only ones this player played in, if given."""
    with get_conn() as conn:
        if discord_id is None:
            rows = conn.execute(
                "SELECT DISTINCT season_number FROM season_crowns WHERE guild_id=? ORDER BY season_number DESC", (guild_id,)
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT DISTINCT season_number FROM season_records WHERE guild_id=? AND discord_id=? ORDER BY season_number DESC",
                (guild_id, discord_id),
            ).fetchall()
        return [r[0] for r in rows]


def season_record(guild_id: int, season: int, discord_id: int, mode: str):
    """A player's end-of-season record in one mode, or None if they didn't play."""
    with get_conn() as conn:
        row = conn.execute(
            "SELECT mmr, wins, losses FROM season_records WHERE guild_id=? AND season_number=? AND discord_id=? AND mode=?",
            (guild_id, season, discord_id, mode),
        ).fetchone()
        return dict(row) if row else None


def season_place(guild_id: int, season: int, mode: str, discord_id: int):
    """1, 2 or 3 if this player won that season's Golden, Silver or Bronze
    Crown in this mode, else None. Seasons ended before the podium existed
    only have the Golden Crown."""
    with get_conn() as conn:
        row = conn.execute(
            "SELECT place FROM season_podium WHERE guild_id=? AND season_number=? AND mode=? AND discord_id=?",
            (guild_id, season, mode, discord_id),
        ).fetchone()
        if row:
            return row[0]
        has_podium = conn.execute(
            "SELECT 1 FROM season_podium WHERE guild_id=? AND season_number=? AND mode=?", (guild_id, season, mode)
        ).fetchone()
    if not has_podium and season_crown(guild_id, season, mode) == discord_id:
        return 1
    return None


def season_crown(guild_id: int, season: int, mode: str):
    with get_conn() as conn:
        row = conn.execute(
            "SELECT discord_id FROM season_crowns WHERE guild_id=? AND season_number=? AND mode=?", (guild_id, season, mode)
        ).fetchone()
        return row[0] if row else None

def add_wins(guild_id: int, discord_id: int, amount: int):
    """Adds to a player's win count directly, without touching MMR - for
    manually crediting a win that wasn't reported through a session
    (e.g. an undercount correction). Returns the new count."""
    with get_conn() as conn:
        row = conn.execute(
            "SELECT wins FROM players WHERE guild_id=? AND discord_id=?", (guild_id, discord_id)
        ).fetchone()
        current = row["wins"] if row else 0
        new_wins = current + abs(amount)
        conn.execute(
            "UPDATE players SET wins=? WHERE guild_id=? AND discord_id=?",
            (new_wins, guild_id, discord_id),
        )
        return new_wins


def add_losses(guild_id: int, discord_id: int, amount: int):
    """Adds to a player's loss count directly, without touching MMR - same
    reasoning as add_wins. Returns the new count."""
    with get_conn() as conn:
        row = conn.execute(
            "SELECT losses FROM players WHERE guild_id=? AND discord_id=?", (guild_id, discord_id)
        ).fetchone()
        current = row["losses"] if row else 0
        new_losses = current + abs(amount)
        conn.execute(
            "UPDATE players SET losses=? WHERE guild_id=? AND discord_id=?",
            (new_losses, guild_id, discord_id),
        )
        return new_losses


def deduct_wins(guild_id: int, discord_id: int, amount: int):
    """Reduces a player's win count by amount (never below 0), without
    touching their MMR - for correcting a mistakenly-recorded win or
    penalizing a banned player's record specifically. Returns the new count."""
    with get_conn() as conn:
        row = conn.execute(
            "SELECT wins FROM players WHERE guild_id=? AND discord_id=?", (guild_id, discord_id)
        ).fetchone()
        current = row["wins"] if row else 0
        new_wins = max(0, current - abs(amount))
        conn.execute(
            "UPDATE players SET wins=? WHERE guild_id=? AND discord_id=?",
            (new_wins, guild_id, discord_id),
        )
        return new_wins


def deduct_losses(guild_id: int, discord_id: int, amount: int):
    """Reduces a player's loss count by amount (never below 0), without
    touching their MMR - same reasoning as deduct_wins. Returns the new count."""
    with get_conn() as conn:
        row = conn.execute(
            "SELECT losses FROM players WHERE guild_id=? AND discord_id=?", (guild_id, discord_id)
        ).fetchone()
        current = row["losses"] if row else 0
        new_losses = max(0, current - abs(amount))
        conn.execute(
            "UPDATE players SET losses=? WHERE guild_id=? AND discord_id=?",
            (new_losses, guild_id, discord_id),
        )
        return new_losses


def update_mmr(guild_id: int, discord_id: int, new_mmr: int, won: bool):
    """Records a full match result: sets the new MMR AND increments the
    win or loss counter accordingly. This is the function every reported
    match goes through - set_mmr/bump_mmr are for corrections/bonuses that
    should NOT touch the win/loss record."""
    with get_conn() as conn:
        if won:
            conn.execute(
                "UPDATE players SET mmr=?, wins=wins+1 WHERE guild_id=? AND discord_id=?",
                (new_mmr, guild_id, discord_id),
            )
        else:
            conn.execute(
                "UPDATE players SET mmr=?, losses=losses+1 WHERE guild_id=? AND discord_id=?",
                (new_mmr, guild_id, discord_id),
            )


def leaderboard(guild_id: int, limit=20, offset=0):
    with get_conn() as conn:
        if limit is None:
            rows = conn.execute(
                "SELECT * FROM players WHERE guild_id=? ORDER BY mmr DESC", (guild_id,)
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM players WHERE guild_id=? ORDER BY mmr DESC LIMIT ? OFFSET ?", (guild_id, limit, offset)
            ).fetchall()
        return [dict(r) for r in rows]


def count_players(guild_id: int) -> int:
    with get_conn() as conn:
        row = conn.execute("SELECT COUNT(*) AS c FROM players WHERE guild_id=?", (guild_id,)).fetchone()
        return row["c"]


def get_player_rank_position(guild_id: int, discord_id: int):
    """1-based position on this guild's MMR leaderboard, or None if untracked."""
    with get_conn() as conn:
        p = conn.execute(
            "SELECT mmr FROM players WHERE guild_id=? AND discord_id=?", (guild_id, discord_id)
        ).fetchone()
        if not p:
            return None
        row = conn.execute(
            "SELECT COUNT(*) + 1 AS pos FROM players WHERE guild_id=? AND mmr > ?", (guild_id, p["mmr"])
        ).fetchone()
        return row["pos"]


# ---------------------------------------------------------------------------
# Club helpers (per-guild)
# ---------------------------------------------------------------------------

def add_club(guild_id: int, name: str):
    with get_conn() as conn:
        conn.execute("INSERT OR IGNORE INTO clubs (guild_id, name) VALUES (?, ?)", (guild_id, name))


def remove_club(guild_id: int, name: str):
    with get_conn() as conn:
        conn.execute("DELETE FROM clubs WHERE guild_id=? AND name=?", (guild_id, name))


def list_clubs(guild_id: int):
    with get_conn() as conn:
        rows = conn.execute("SELECT name FROM clubs WHERE guild_id=? ORDER BY name", (guild_id,)).fetchall()
        return [r["name"] for r in rows]


# ---------------------------------------------------------------------------
# Session / team / match helpers (already guild-scoped via sessions.guild_id)
# ---------------------------------------------------------------------------

def create_session(guild_id: int, mode: str) -> int:
    """Creates a session in the current season. Its season_session_no (the
    number people see) counts up from 1 within each season."""
    season = current_season(guild_id)
    with get_conn() as conn:
        number = conn.execute(
            "SELECT COALESCE(MAX(season_session_no), 0) + 1 FROM sessions WHERE guild_id=? AND season_number=?",
            (guild_id, season),
        ).fetchone()[0]
        cur = conn.execute(
            "INSERT INTO sessions (guild_id, mode, season_number, season_session_no) VALUES (?, ?, ?, ?)",
            (guild_id, mode, season, number),
        )
        return cur.lastrowid


def set_session_categories(session_id, category_ids):
    """Remembers every category a session created, so a session cut off by
    a restart can have exactly its own channels removed (NTF-008)."""
    with get_conn() as conn:
        conn.execute("UPDATE sessions SET category_ids=? WHERE id=?", (",".join(str(c) for c in category_ids), session_id))


def unfinished_sessions(guild_id: int, exclude=()):
    """Sessions still marked active in the database that aren't running in
    the bot's memory - after a restart, these were cut off."""
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT id, mode, category_id, category_ids, season_session_no FROM sessions WHERE guild_id=? AND status='active'",
            (guild_id,),
        ).fetchall()
    out = []
    for r in rows:
        if r["id"] in exclude:
            continue
        d = dict(r)
        d["category_ids"] = [int(c) for c in (r["category_ids"] or "").split(",") if c.strip().isdigit()]
        if not d["category_ids"] and r["category_id"]:
            d["category_ids"] = [r["category_id"]]
        out.append(d)
    return out


def count_reported_matches(session_id) -> int:
    with get_conn() as conn:
        return conn.execute("SELECT COUNT(*) FROM matches WHERE session_id=? AND status='reported'", (session_id,)).fetchone()[0]


def add_bot_mute(guild_id: int, user_id: int, session_id: int):
    with get_conn() as conn:
        conn.execute("INSERT OR REPLACE INTO bot_mutes (guild_id, user_id, session_id) VALUES (?, ?, ?)", (guild_id, user_id, session_id))


def remove_bot_mute(guild_id: int, user_id: int):
    with get_conn() as conn:
        conn.execute("DELETE FROM bot_mutes WHERE guild_id=? AND user_id=?", (guild_id, user_id))


def bot_mutes_for_session(session_id) -> list:
    with get_conn() as conn:
        return [r[0] for r in conn.execute("SELECT user_id FROM bot_mutes WHERE session_id=?", (session_id,)).fetchall()]


def clear_bot_mutes(session_id):
    with get_conn() as conn:
        conn.execute("DELETE FROM bot_mutes WHERE session_id=?", (session_id,))


def session_number(session_id) -> int:
    """The number people see for a session ("Session #3" of its season)."""
    with get_conn() as conn:
        row = conn.execute("SELECT season_session_no FROM sessions WHERE id=?", (session_id,)).fetchone()
        return (row[0] if row and row[0] else session_id)


def set_session_channels(session_id, category_id=None, bench_id=None, control_id=None, progress_id=None):
    with get_conn() as conn:
        if category_id is not None:
            conn.execute("UPDATE sessions SET category_id=? WHERE id=?", (category_id, session_id))
        if bench_id is not None:
            conn.execute("UPDATE sessions SET bench_channel_id=? WHERE id=?", (bench_id, session_id))
        if control_id is not None:
            conn.execute("UPDATE sessions SET control_channel_id=? WHERE id=?", (control_id, session_id))
        if progress_id is not None:
            conn.execute("UPDATE sessions SET progress_channel_id=? WHERE id=?", (progress_id, session_id))


def get_session(session_id):
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM sessions WHERE id=?", (session_id,)).fetchone()
        return dict(row) if row else None


def end_session(session_id):
    with get_conn() as conn:
        conn.execute("UPDATE sessions SET status='ended' WHERE id=?", (session_id,))


def set_session_winner(session_id, winning_team_id):
    with get_conn() as conn:
        conn.execute("UPDATE sessions SET winning_team_id=? WHERE id=?", (winning_team_id, session_id))


def get_session_history(guild_id, limit=10, mode=None):
    """Most recent completed sessions first, with the winning club's name
    and captain resolved via a join - only includes sessions that actually
    finished with a recorded winner (test sessions never set one, so they
    won't show up here). Pass mode='rivals' or 'league' to filter to just
    that mode; omit it to see both mixed together, most recent first."""
    with get_conn() as conn:
        if mode:
            rows = conn.execute(
                "SELECT s.id, s.season_session_no, s.mode, s.created_at, t.club_name AS winning_club, t.captain_id AS winning_captain "
                "FROM sessions s "
                "JOIN teams t ON s.winning_team_id = t.id "
                "WHERE s.guild_id=? AND s.status='ended' AND s.mode=? AND s.season_number=? "
                "ORDER BY s.created_at DESC LIMIT ?",
                (guild_id, mode, current_season(guild_id), limit),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT s.id, s.season_session_no, s.mode, s.created_at, t.club_name AS winning_club, t.captain_id AS winning_captain "
                "FROM sessions s "
                "JOIN teams t ON s.winning_team_id = t.id "
                "WHERE s.guild_id=? AND s.status='ended' AND s.season_number=? "
                "ORDER BY s.created_at DESC LIMIT ?",
                (guild_id, current_season(guild_id), limit),
            ).fetchall()
        return [dict(r) for r in rows]


def create_team(session_id, club_name, captain_id=None):
    with get_conn() as conn:
        cur = conn.execute(
            "INSERT INTO teams (session_id, club_name, captain_id) VALUES (?, ?, ?)",
            (session_id, club_name, captain_id),
        )
        return cur.lastrowid


def set_team_voice_channel(team_id, voice_channel_id):
    with get_conn() as conn:
        conn.execute("UPDATE teams SET voice_channel_id=? WHERE id=?", (voice_channel_id, team_id))


def get_teams_for_session(session_id):
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM teams WHERE session_id=?", (session_id,)).fetchall()
        return [dict(r) for r in rows]


def add_team_member(team_id, player_id, role="player"):
    with get_conn() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO team_members (team_id, player_id, role) VALUES (?, ?, ?)",
            (team_id, player_id, role),
        )


def set_member_role(team_id, player_id, role):
    with get_conn() as conn:
        conn.execute(
            "UPDATE team_members SET role=? WHERE team_id=? AND player_id=?",
            (role, team_id, player_id),
        )


def get_team_members(team_id, role=None):
    with get_conn() as conn:
        if role:
            rows = conn.execute(
                "SELECT * FROM team_members WHERE team_id=? AND role=?", (team_id, role)
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM team_members WHERE team_id=?", (team_id,)).fetchall()
        return [dict(r) for r in rows]


def create_matches(session_id, rounds):
    """rounds: list of rounds, each a list of (team_a_id, team_b_id) tuples."""
    with get_conn() as conn:
        for round_no, pairs in enumerate(rounds, start=1):
            for team_a_id, team_b_id in pairs:
                conn.execute(
                    "INSERT INTO matches (session_id, team_a_id, team_b_id, round_no) VALUES (?, ?, ?, ?)",
                    (session_id, team_a_id, team_b_id, round_no),
                )


def add_match(session_id, team_a_id, team_b_id, round_no):
    """Adds one more fixture to a running session (the decider). Returns its id."""
    with get_conn() as conn:
        cur = conn.execute(
            "INSERT INTO matches (session_id, team_a_id, team_b_id, round_no) VALUES (?, ?, ?, ?)",
            (session_id, team_a_id, team_b_id, round_no),
        )
        return cur.lastrowid


def session_team_players(session_id, team_id):
    """Everyone who played at least one recorded game for this team in this session."""
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT DISTINCT player_id FROM match_participants WHERE session_id=? AND team_id=?",
            (session_id, team_id),
        ).fetchall()
        return {r[0] for r in rows}


def get_matches_for_session(session_id):
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM matches WHERE session_id=? ORDER BY round_no", (session_id,)
        ).fetchall()
        return [dict(r) for r in rows]


def report_match_result(match_id, winner_team_id, score_a=None, score_b=None):
    with get_conn() as conn:
        conn.execute(
            "UPDATE matches SET winner_team_id=?, score_a=?, score_b=?, status='reported', "
            "reported_at=CURRENT_TIMESTAMP WHERE id=?",
            (winner_team_id, score_a, score_b, match_id),
        )


def record_match_result(match_id, winner_team_id, score_a, score_b, went_to_pens=False, *,
                        guild_id=None, session_id=None, mode=None, team_a_id=None, team_b_id=None,
                        team_a_player_ids=(), team_b_player_ids=(), club_a=None, club_b=None,
                        a_won=None, new_mmr=None, mmr_deltas=None, record_stats=True):
    """Records one match result in a single transaction (NTF-009): the
    match row, every player's new MMR (visible and hidden) and win/loss, the
    participant rows with their exact MMR change, and both club rows. If
    anything fails, nothing is saved. Returns False without changing
    anything if the match was already reported, so a result can never be
    counted twice. Test sessions pass record_stats=False: only the match row
    is written."""
    new_mmr = new_mmr or {}
    mmr_deltas = mmr_deltas or {}
    with get_conn() as conn:
        cur = conn.execute(
            "UPDATE matches SET winner_team_id=?, score_a=?, score_b=?, went_to_pens=?, status='reported', "
            "reported_at=CURRENT_TIMESTAMP WHERE id=? AND status='pending'",
            (winner_team_id, score_a, score_b, 1 if went_to_pens else 0, match_id),
        )
        if cur.rowcount != 1:
            return False
        if not record_stats:
            return True
        winner_ids = set(team_a_player_ids if a_won else team_b_player_ids)
        season_row = conn.execute("SELECT season_number FROM sessions WHERE id=?", (session_id,)).fetchone()
        season = season_row[0] if season_row and season_row[0] else current_season(guild_id)
        for pid in new_mmr:
            conn.execute(
                "INSERT OR IGNORE INTO player_mode_stats (guild_id, discord_id, mode, mmr) VALUES (?, ?, ?, ?)",
                (guild_id, pid, mode, config.STARTING_MMR),
            )
        # hidden MMR (the balancing rating) is skill-based: worked out from
        # both teams' hidden MMR before this game, not copied from the ladder
        def _side(ids):
            out = []
            for pid in ids:
                if pid not in new_mmr:
                    continue
                r = conn.execute(
                    "SELECT COALESCE(hidden_mmr, mmr) AS rating, COALESCE(hidden_games, 0) AS games FROM player_mode_stats "
                    "WHERE guild_id=? AND discord_id=? AND mode=?", (guild_id, pid, mode)).fetchone()
                out.append({"discord_id": pid, "rating": r["rating"], "games": r["games"]})
            return out
        import mmr as _mmr
        hidden_deltas = _mmr.hidden_changes(_side(team_a_player_ids), _side(team_b_player_ids), bool(a_won))
        for pid, value in new_mmr.items():
            counter = "wins=wins+1" if pid in winner_ids else "losses=losses+1"
            if pid in hidden_deltas:
                conn.execute(
                    f"UPDATE player_mode_stats SET hidden_mmr=MAX(0, COALESCE(hidden_mmr, mmr) + ?), "
                    f"hidden_games=COALESCE(hidden_games, 0) + 1, mmr=?, {counter} WHERE guild_id=? AND discord_id=? AND mode=?",
                    (hidden_deltas[pid], value, guild_id, pid, mode),
                )
            else:
                conn.execute(
                    f"UPDATE player_mode_stats SET hidden_mmr=COALESCE(hidden_mmr, mmr), mmr=?, {counter} "
                    f"WHERE guild_id=? AND discord_id=? AND mode=?",
                    (value, guild_id, pid, mode),
                )
        for team_id, club, ids, won in ((team_a_id, club_a, team_a_player_ids, a_won), (team_b_id, club_b, team_b_player_ids, not a_won)):
            for pid in ids:
                conn.execute(
                    "INSERT INTO match_participants (guild_id, match_id, session_id, player_id, team_id, club_name, result, mmr_delta, mode, season_number, hidden_delta) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (guild_id, match_id, session_id, pid, team_id, club, "win" if won else "loss", mmr_deltas.get(pid, 0), mode, season,
                     hidden_deltas.get(pid)),
                )
            conn.execute(
                "INSERT INTO club_match_results (guild_id, match_id, club_name, result, mode, season_number) VALUES (?, ?, ?, ?, ?, ?)",
                (guild_id, match_id, club, "win" if won else "loss", mode, season),
            )
        return True


def award_session_win(session_id, winning_team_id, guild_id=None, mode=None, player_ids=(), bonus=0):
    """Marks a session's winner and gives the bonus, once (NTF-010). The
    winner and every bonus go in one transaction, and only if no winner has
    been recorded yet - so a second call (a race, a retry) changes nothing.
    Returns True if this call awarded it. The bonus moves visible MMR only,
    as before; hidden MMR is not touched."""
    with get_conn() as conn:
        cur = conn.execute(
            "UPDATE sessions SET winning_team_id=? WHERE id=? AND winning_team_id IS NULL",
            (winning_team_id, session_id),
        )
        if cur.rowcount != 1:
            return False
        for pid in player_ids if bonus else ():
            conn.execute(
                "INSERT OR IGNORE INTO player_mode_stats (guild_id, discord_id, mode, mmr) VALUES (?, ?, ?, ?)",
                (guild_id, pid, mode, config.STARTING_MMR),
            )
            conn.execute(
                "UPDATE player_mode_stats SET mmr=MAX(0, mmr+?) WHERE guild_id=? AND discord_id=? AND mode=?",
                (bonus, guild_id, pid, mode),
            )
        return True


def undo_match_result(match_id):
    """Reverses a previously-reported match: undoes each participant's exact
    recorded MMR delta and win/loss increment, deletes their
    match_participants and club_match_results rows for this match, and
    resets the match back to pending so it can be re-reported correctly.
    Returns the list of affected discord_ids, or None if the match was
    never actually reported (nothing to undo).
    Note: matches reported before mmr_delta existed have it stored as 0, so
    their win/loss count will still be correctly reversed but their MMR
    won't move - a known limitation for pre-existing data only."""
    with get_conn() as conn:
        match = conn.execute("SELECT * FROM matches WHERE id=?", (match_id,)).fetchone()
        if not match or match["status"] != "reported":
            return None

        session_row = conn.execute("SELECT mode FROM sessions WHERE id=?", (match["session_id"],)).fetchone()
        mode = session_row["mode"] if session_row else None

        participants = conn.execute(
            "SELECT * FROM match_participants WHERE match_id=?", (match_id,)
        ).fetchall()

        affected = []
        for p in participants:
            if mode:
                if p["result"] == "win":
                    conn.execute(
                        "UPDATE player_mode_stats SET mmr=MAX(0, mmr-?), wins=MAX(0, wins-1), "
                        "hidden_mmr=CASE WHEN hidden_mmr IS NULL THEN NULL ELSE MAX(0, hidden_mmr-?) END, "
                        "hidden_games=CASE WHEN ? THEN MAX(0, COALESCE(hidden_games, 0) - 1) ELSE hidden_games END "
                        "WHERE guild_id=? AND discord_id=? AND mode=?",
                        (p["mmr_delta"], _hidden_undo(p), 1 if _row_get(p, "hidden_delta") is not None else 0,
                         p["guild_id"], p["player_id"], mode),
                    )
                else:
                    conn.execute(
                        "UPDATE player_mode_stats SET mmr=MAX(0, mmr-?), losses=MAX(0, losses-1), "
                        "hidden_mmr=CASE WHEN hidden_mmr IS NULL THEN NULL ELSE MAX(0, hidden_mmr-?) END, "
                        "hidden_games=CASE WHEN ? THEN MAX(0, COALESCE(hidden_games, 0) - 1) ELSE hidden_games END "
                        "WHERE guild_id=? AND discord_id=? AND mode=?",
                        (p["mmr_delta"], _hidden_undo(p), 1 if _row_get(p, "hidden_delta") is not None else 0,
                         p["guild_id"], p["player_id"], mode),
                    )
            affected.append(p["player_id"])

        conn.execute("DELETE FROM match_participants WHERE match_id=?", (match_id,))
        conn.execute("DELETE FROM club_match_results WHERE match_id=?", (match_id,))
        conn.execute(
            "UPDATE matches SET status='pending', winner_team_id=NULL, score_a=NULL, score_b=NULL, went_to_pens=0, "
            "reported_at=NULL WHERE id=?",
            (match_id,),
        )
        return affected


def get_match(match_id):
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM matches WHERE id=?", (match_id,)).fetchone()
        return dict(row) if row else None


# ---------------------------------------------------------------------------
# Match/club history (per-guild) - powers /player_stats and /club_stats
# ---------------------------------------------------------------------------

def record_match_participants(guild_id, match_id, session_id, team_a_id, team_b_id,
                                team_a_player_ids, team_b_player_ids,
                                club_a, club_b, a_won, mode, mmr_deltas=None):
    """Log one row per player for this match, and one row per side for the
    club. mode tags both the player rows (recent form/streak split by mode)
    and the club rows (club records split by mode too).
    mmr_deltas: optional {discord_id: delta} - the exact MMR change this
    match caused for each player, so a later /undo_match_result can reverse
    it precisely rather than guessing. Defaults to 0 if not given."""
    mmr_deltas = mmr_deltas or {}
    with get_conn() as conn:
        season_row = conn.execute("SELECT season_number FROM sessions WHERE id=?", (session_id,)).fetchone()
        season = season_row[0] if season_row and season_row[0] else current_season(guild_id)
        for pid in team_a_player_ids:
            conn.execute(
                "INSERT INTO match_participants (guild_id, match_id, session_id, player_id, team_id, club_name, result, mmr_delta, mode, season_number) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (guild_id, match_id, session_id, pid, team_a_id, club_a, "win" if a_won else "loss", mmr_deltas.get(pid, 0), mode, season),
            )
        for pid in team_b_player_ids:
            conn.execute(
                "INSERT INTO match_participants (guild_id, match_id, session_id, player_id, team_id, club_name, result, mmr_delta, mode, season_number) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (guild_id, match_id, session_id, pid, team_b_id, club_b, "loss" if a_won else "win", mmr_deltas.get(pid, 0), mode, season),
            )
        for club, won in ((club_a, a_won), (club_b, not a_won)):
            conn.execute(
                "INSERT INTO club_match_results (guild_id, match_id, club_name, result, mode, season_number) VALUES (?, ?, ?, ?, ?, ?)",
                (guild_id, match_id, club, "win" if won else "loss", mode, season),
            )


def get_player_recent_form(guild_id, player_id, mode, limit=10, season=None):
    """Most recent results first in this specific mode, e.g. ['W','W','L','W'].
    Only counts results from after this guild's last season reset, if any."""
    season_clause, season_params = _season_filter(guild_id, season)
    with get_conn() as conn:
        rows = conn.execute(
            f"SELECT result FROM match_participants WHERE guild_id=? AND player_id=? AND mode=? {season_clause} ORDER BY id DESC LIMIT ?",
            (guild_id, player_id, mode, *season_params, limit),
        ).fetchall()
        return ["W" if r["result"] == "win" else "L" for r in rows]


def get_player_streak(guild_id, player_id, mode, season=None):
    """Returns (streak_type, count) for this player in this mode specifically
    - streak_type is 'W' or 'L', count is how many consecutive results of
    that type they currently have, walking back from their most recent
    match in this mode (only counting results after the last season reset,
    if any). Returns (None, 0) if they have no match history in this mode
    yet (or none since the reset)."""
    season_clause, season_params = _season_filter(guild_id, season)
    with get_conn() as conn:
        rows = conn.execute(
            f"SELECT result FROM match_participants WHERE guild_id=? AND player_id=? AND mode=? {season_clause} ORDER BY id DESC",
            (guild_id, player_id, mode, *season_params),
        ).fetchall()
    if not rows:
        return None, 0
    current_result = rows[0]["result"]
    count = 0
    for r in rows:
        if r["result"] == current_result:
            count += 1
        else:
            break
    return ("W" if current_result == "win" else "L"), count


def set_season_boundary(guild_id: int):
    """Marks 'now' as this guild's season start - called every time
    /season_reset runs. Recent form, streak, best club, most-played-with,
    and club-top-player then only look at results from AFTER this point,
    so a freshly-reset 0W-0L display doesn't sit next to a streak or recent
    form built from games before the reset. Season reset only clears the
    player_mode_stats aggregate (not the permanent match_participants log,
    which stays intact for lifetime record-keeping) - this boundary is what
    makes the DISPLAY feel consistent with that reset too."""
    import datetime
    upsert_guild_config(guild_id, season_started_at=datetime.datetime.utcnow().isoformat(" "),
                        season_days=config.SEASON_LENGTH_DAYS)


def current_season(guild_id: int) -> int:
    """The season running now (1 before the first reset)."""
    cfg = get_guild_config(guild_id) or {}
    return cfg.get("season_number") or 1


def _season_filter(guild_id: int, season: int = None):
    """Returns (sql_clause, params_tuple) that limits a match_participants
    query to one season - the current one unless season is given. Splice
    sql_clause into a WHERE ... AND clause and extend the params."""
    return "AND season_number = ?", (season or current_season(guild_id),)


def get_teammate_pair_counts(guild_id: int, discord_ids: list):
    """For every pair within discord_ids, counts how many times they've
    been on the SAME team in a real recorded match (test sessions never
    write to match_participants at all, so they're automatically excluded
    here with no extra filtering needed). Returns {frozenset({a, b}): count}.
    Used by the draft to avoid repeatedly stacking the same pairing
    together, especially when a high-MMR player is involved."""
    if len(discord_ids) < 2:
        return {}
    placeholders = ",".join("?" * len(discord_ids))
    with get_conn() as conn:
        rows = conn.execute(
            f"SELECT match_id, team_id, player_id FROM match_participants "
            f"WHERE guild_id=? AND season_number=? AND player_id IN ({placeholders})",
            (guild_id, current_season(guild_id), *discord_ids),
        ).fetchall()

    groups = {}
    for r in rows:
        key = (r["match_id"], r["team_id"])
        groups.setdefault(key, []).append(r["player_id"])

    pair_counts = {}
    for group in groups.values():
        for i in range(len(group)):
            for j in range(i + 1, len(group)):
                pair = frozenset({group[i], group[j]})
                pair_counts[pair] = pair_counts.get(pair, 0) + 1
    return pair_counts


def get_head_to_head(guild_id, player_a_id, player_b_id, season=None):
    """Returns (a_wins, b_wins, total_meetings) counting only matches where
    these two players were on OPPOSING teams (teammate matches don't count
    as a head-to-head result for either of them)."""
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT mp_a.result AS a_result "
            "FROM match_participants mp_a "
            "JOIN match_participants mp_b "
            "  ON mp_a.match_id = mp_b.match_id AND mp_a.team_id != mp_b.team_id "
            "WHERE mp_a.guild_id=? AND mp_a.player_id=? AND mp_b.player_id=? AND mp_a.season_number=?",
            (guild_id, player_a_id, player_b_id, season or current_season(guild_id)),
        ).fetchall()
    a_wins = sum(1 for r in rows if r["a_result"] == "win")
    b_wins = sum(1 for r in rows if r["a_result"] == "loss")
    return a_wins, b_wins, len(rows)


def prune_left_members(guild_id: int, active_discord_ids: set):
    """Removes any tracked player from this guild who is no longer an
    actual member of the server (left, kicked, banned) - active_discord_ids
    is the current real member list, fetched fresh from Discord by the
    caller. Only deletes the players row itself; match/club history stays
    intact for reference (the same "keep history, only clear standings"
    principle as /season_reset). Returns how many were removed."""
    with get_conn() as conn:
        rows = conn.execute("SELECT discord_id FROM players WHERE guild_id=?", (guild_id,)).fetchall()
        tracked_ids = {r["discord_id"] for r in rows}
        to_remove = tracked_ids - active_discord_ids
        for discord_id in to_remove:
            conn.execute("DELETE FROM players WHERE guild_id=? AND discord_id=?", (guild_id, discord_id))
        return len(to_remove)


def get_player_record(guild_id, player_id):
    with get_conn() as conn:
        row = conn.execute(
            "SELECT "
            "SUM(CASE WHEN result='win' THEN 1 ELSE 0 END) AS wins, "
            "SUM(CASE WHEN result='loss' THEN 1 ELSE 0 END) AS losses "
            "FROM match_participants WHERE guild_id=? AND player_id=?",
            (guild_id, player_id),
        ).fetchone()
        return {"wins": row["wins"] or 0, "losses": row["losses"] or 0}


def get_player_best_club(guild_id, player_id, season=None):
    """Club this player has the most WINS with (min 1 win), counting only
    results since the last season reset, if any."""
    season_clause, season_params = _season_filter(guild_id, season)
    with get_conn() as conn:
        row = conn.execute(
            f"SELECT club_name, COUNT(*) AS wins FROM match_participants "
            f"WHERE guild_id=? AND player_id=? AND result='win' {season_clause} GROUP BY club_name ORDER BY wins DESC LIMIT 1",
            (guild_id, player_id, *season_params),
        ).fetchone()
        return dict(row) if row else None


def get_player_most_played_with(guild_id, player_id, season=None):
    """Teammate this player has shared a team_id/match with most often,
    counting only results since the last season reset, if any."""
    season_clause, season_params = _season_filter(guild_id, season)
    with get_conn() as conn:
        row = conn.execute(
            f"SELECT mp2.player_id AS teammate_id, COUNT(*) AS games "
            f"FROM match_participants mp1 "
            f"JOIN match_participants mp2 "
            f"  ON mp1.match_id = mp2.match_id AND mp1.team_id = mp2.team_id AND mp1.player_id != mp2.player_id "
            f"WHERE mp1.guild_id=? AND mp1.player_id=? {season_clause.replace('season_number', 'mp1.season_number')} "
            f"GROUP BY mp2.player_id ORDER BY games DESC LIMIT 1",
            (guild_id, player_id, *season_params),
        ).fetchone()
        return dict(row) if row else None


def get_player_best_teammate(guild_id, player_id, season=None):
    """Teammate this player has WON the most games alongside this season
    (ties: fewer games together, so the better win rate). None without a
    shared win. Returns {teammate_id, wins, games}."""
    season_clause, season_params = _season_filter(guild_id, season)
    with get_conn() as conn:
        row = conn.execute(
            f"SELECT mp2.player_id AS teammate_id, "
            f"SUM(CASE WHEN mp1.result='win' THEN 1 ELSE 0 END) AS wins, COUNT(*) AS games "
            f"FROM match_participants mp1 "
            f"JOIN match_participants mp2 "
            f"  ON mp1.match_id = mp2.match_id AND mp1.team_id = mp2.team_id AND mp1.player_id != mp2.player_id "
            f"WHERE mp1.guild_id=? AND mp1.player_id=? {season_clause.replace('season_number', 'mp1.season_number')} "
            f"GROUP BY mp2.player_id HAVING wins > 0 ORDER BY wins DESC, games ASC LIMIT 1",
            (guild_id, player_id, *season_params),
        ).fetchone()
        return dict(row) if row else None


def get_player_most_losses_with(guild_id, player_id, season=None):
    """Teammate this player has LOST the most games alongside this season
    (ties: fewer games together, so the worse win rate). None without a
    shared loss. Returns {teammate_id, losses, games}."""
    season_clause, season_params = _season_filter(guild_id, season)
    with get_conn() as conn:
        row = conn.execute(
            f"SELECT mp2.player_id AS teammate_id, "
            f"SUM(CASE WHEN mp1.result='loss' THEN 1 ELSE 0 END) AS losses, COUNT(*) AS games "
            f"FROM match_participants mp1 "
            f"JOIN match_participants mp2 "
            f"  ON mp1.match_id = mp2.match_id AND mp1.team_id = mp2.team_id AND mp1.player_id != mp2.player_id "
            f"WHERE mp1.guild_id=? AND mp1.player_id=? {season_clause.replace('season_number', 'mp1.season_number')} "
            f"GROUP BY mp2.player_id HAVING losses > 0 ORDER BY losses DESC, games ASC LIMIT 1",
            (guild_id, player_id, *season_params),
        ).fetchone()
        return dict(row) if row else None


def get_player_rival(guild_id, player_id, season=None):
    """Opponent this player has LOST to the most this season (ties: more
    games against them). None without a loss. Returns {opponent_id, losses, games}."""
    season_clause, season_params = _season_filter(guild_id, season)
    with get_conn() as conn:
        row = conn.execute(
            f"SELECT mp2.player_id AS opponent_id, "
            f"SUM(CASE WHEN mp1.result='loss' THEN 1 ELSE 0 END) AS losses, COUNT(*) AS games "
            f"FROM match_participants mp1 "
            f"JOIN match_participants mp2 "
            f"  ON mp1.match_id = mp2.match_id AND mp1.team_id != mp2.team_id "
            f"WHERE mp1.guild_id=? AND mp1.player_id=? {season_clause.replace('season_number', 'mp1.season_number')} "
            f"GROUP BY mp2.player_id HAVING losses > 0 ORDER BY losses DESC, games DESC LIMIT 1",
            (guild_id, player_id, *season_params),
        ).fetchone()
        return dict(row) if row else None


def get_club_record(guild_id, club_name, mode):
    with get_conn() as conn:
        row = conn.execute(
            "SELECT "
            "SUM(CASE WHEN result='win' THEN 1 ELSE 0 END) AS wins, "
            "SUM(CASE WHEN result='loss' THEN 1 ELSE 0 END) AS losses "
            "FROM club_match_results WHERE guild_id=? AND club_name=? AND mode=? AND season_number=?",
            (guild_id, club_name, mode, current_season(guild_id)),
        ).fetchone()
        return {"wins": row["wins"] or 0, "losses": row["losses"] or 0}


def get_club_recent_form(guild_id, club_name, mode, limit=10):
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT result FROM club_match_results WHERE guild_id=? AND club_name=? AND mode=? AND season_number=? ORDER BY id DESC LIMIT ?",
            (guild_id, club_name, mode, current_season(guild_id), limit),
        ).fetchall()
        return ["W" if r["result"] == "win" else "L" for r in rows]


def get_club_streak(guild_id, club_name, mode):
    """Returns (streak_type, count) for this club in this mode specifically -
    same shape as get_player_streak. Returns (None, 0) if the club has no
    recorded results in this mode yet."""
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT result FROM club_match_results WHERE guild_id=? AND club_name=? AND mode=? AND season_number=? ORDER BY id DESC",
            (guild_id, club_name, mode, current_season(guild_id)),
        ).fetchall()
    if not rows:
        return None, 0
    current_result = rows[0]["result"]
    count = 0
    for r in rows:
        if r["result"] == current_result:
            count += 1
        else:
            break
    return ("W" if current_result == "win" else "L"), count


def get_club_best_run(guild_id, club_name, mode):
    """Longest consecutive win streak in chronological order, for this mode specifically."""
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT result FROM club_match_results WHERE guild_id=? AND club_name=? AND mode=? AND season_number=? ORDER BY id ASC",
            (guild_id, club_name, mode, current_season(guild_id)),
        ).fetchall()
    best = current = 0
    for r in rows:
        if r["result"] == "win":
            current += 1
            best = max(best, current)
        else:
            current = 0
    return best


def get_club_top_player(guild_id, club_name, season=None):
    """The player with the most WINS for this club (min 1 win), counting
    only results since the last season reset, if any."""
    season_clause, season_params = _season_filter(guild_id, season)
    with get_conn() as conn:
        row = conn.execute(
            f"SELECT player_id, COUNT(*) AS wins FROM match_participants "
            f"WHERE guild_id=? AND club_name=? AND result='win' {season_clause} GROUP BY player_id ORDER BY wins DESC LIMIT 1",
            (guild_id, club_name, *season_params),
        ).fetchone()
        return dict(row) if row else None


def get_all_known_club_names(guild_id):
    """Includes clubs that have match history even if later removed from the pool."""
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT DISTINCT club_name FROM club_match_results WHERE guild_id=? ORDER BY club_name", (guild_id,)
        ).fetchall()
        return [r["club_name"] for r in rows]


def purge_club_history(guild_id: int, club_name: str):
    """Wipes ALL match/club history for a specific club name - removes it
    from /club_stats and its autocomplete entirely. Does NOT touch the
    current club pool - use /club remove separately for that if it's still
    in there. Returns how many total rows were deleted."""
    with get_conn() as conn:
        cur1 = conn.execute(
            "DELETE FROM match_participants WHERE guild_id=? AND club_name=?", (guild_id, club_name)
        )
        cur2 = conn.execute(
            "DELETE FROM club_match_results WHERE guild_id=? AND club_name=?", (guild_id, club_name)
        )
        return cur1.rowcount + cur2.rowcount


def clear_test_players(guild_id: int):
    """Removes every synthetic test-bot account (negative discord_id, from
    /debug_test_session) for this guild, along with their match history rows.
    Returns how many player rows were deleted. Never touches real players
    (positive Discord snowflakes) or real match/club history."""
    with get_conn() as conn:
        cur = conn.execute("SELECT COUNT(*) AS c FROM players WHERE guild_id=? AND discord_id < 0", (guild_id,))
        count = cur.fetchone()["c"]
        conn.execute("DELETE FROM match_participants WHERE guild_id=? AND player_id < 0", (guild_id,))
        conn.execute("DELETE FROM players WHERE guild_id=? AND discord_id < 0", (guild_id,))
        return count


# ---------------------------------------------------------------------------
# Per-guild permanent channel config (in-progress / leaderboard)
# ---------------------------------------------------------------------------

def get_guild_config(guild_id: int):
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM guild_config WHERE guild_id=?", (guild_id,)).fetchone()
        return dict(row) if row else None


def upsert_guild_config(guild_id: int, **fields):
    """fields may include progress_channel_id, leaderboard_channel_id, leaderboard_message_id, queue_channel_id, history_channel_id."""
    if not fields:
        return
    with get_conn() as conn:
        conn.execute("INSERT OR IGNORE INTO guild_config (guild_id) VALUES (?)", (guild_id,))
        cols = ", ".join(f"{k}=?" for k in fields)
        conn.execute(f"UPDATE guild_config SET {cols} WHERE guild_id=?", (*fields.values(), guild_id))


# ------------------------------------------------------------------ EA friendly stats
def ea_get_links(guild_id: int):
    with get_conn() as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM ea_links WHERE guild_id=?", (guild_id,)).fetchall()]


def ea_set_link(guild_id: int, discord_id: int, ea_name: str, force: bool = False):
    """Links a Discord member to an EA name. Returns the Discord id that
    already holds that name (case-insensitive) if it's someone else's, and
    changes nothing - unless force (an admin fixing a wrong link), which moves
    the name over. Otherwise None. A new name forgets the old EA id."""
    with get_conn() as conn:
        taken = conn.execute(
            "SELECT discord_id FROM ea_links WHERE guild_id=? AND lower(ea_name)=lower(?) AND discord_id<>?",
            (guild_id, ea_name.strip(), discord_id),
        ).fetchone()
        if taken and not force:
            return taken[0]
        if taken:
            conn.execute("DELETE FROM ea_links WHERE guild_id=? AND discord_id=?", (guild_id, taken[0]))
        conn.execute(
            "INSERT INTO ea_links (guild_id, discord_id, ea_name, persona_id) VALUES (?, ?, ?, NULL) "
            "ON CONFLICT(guild_id, discord_id) DO UPDATE SET ea_name=excluded.ea_name, persona_id=NULL",
            (guild_id, discord_id, ea_name.strip()),
        )
        return None


def ea_remove_link(guild_id: int, discord_id: int) -> bool:
    with get_conn() as conn:
        return conn.execute("DELETE FROM ea_links WHERE guild_id=? AND discord_id=?", (guild_id, discord_id)).rowcount > 0


def ea_learn_persona(guild_id: int, discord_id: int, persona_id: str, ea_name: str):
    """Remembers a linked player's permanent EA id (so a later gamertag change
    doesn't break the link) and keeps the stored name up to date."""
    with get_conn() as conn:
        conn.execute(
            "UPDATE ea_links SET persona_id=?, ea_name=? WHERE guild_id=? AND discord_id=?",
            (persona_id, ea_name, guild_id, discord_id),
        )


def ea_save_match(guild_id: int, m: dict) -> bool:
    """Stores one EA game and its players. Returns False (only repairing missing keeper clean sheets)
    if this game was already received."""
    with get_conn() as conn:
        cur = conn.execute(
            "INSERT OR IGNORE INTO ea_matches (guild_id, ea_match_id, played_at, club_a, score_a, club_b, score_b, kind, season_number) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (guild_id, m["match_id"], m["played_at"], m["club_a"], m["score_a"], m["club_b"], m["score_b"],
             m.get("kind", "friendly"), m.get("season_number")),
        )
        if cur.rowcount != 1:
            for p in m["players"]:
                if p["pos"] == "goalkeeper" and p["clean_sheet"]:
                    conn.execute(
                        "UPDATE ea_player_stats SET clean_sheet=1, pos='goalkeeper' "
                        "WHERE guild_id=? AND ea_match_id=? AND persona_id=? "
                        "AND pos IN ('goalkeeper','gk') AND keeper_override IS NULL AND clean_sheet=0 AND club_name=? "
                        "AND EXISTS (SELECT 1 FROM ea_matches WHERE guild_id=? AND ea_match_id=? "
                        "AND ((club_a=? AND score_b=0) OR (club_b=? AND score_a=0)))",
                        (guild_id, m["match_id"], p["persona_id"], p["club_name"],
                         guild_id, m["match_id"], p["club_name"], p["club_name"]),
                    )
            return False
        for p in m["players"]:
            conn.execute(
                "INSERT OR IGNORE INTO ea_player_stats (guild_id, ea_match_id, persona_id, ea_name, club_name, pos, rating, "
                "goals, assists, mom, saves, clean_sheet, seconds, tackles, tackle_attempts, "
                "passes, pass_attempts, shots, red_cards, conceded) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (guild_id, m["match_id"], p["persona_id"], p["name"], p["club_name"], p["pos"], p["rating"],
                 p["goals"], p["assists"], p["mom"], p["saves"], p["clean_sheet"], p["seconds"],
                 p.get("tackles", 0), p.get("tackle_attempts", 0),
                 p.get("passes"), p.get("pass_attempts"), p.get("shots"), p.get("red_cards"), p.get("conceded")),
            )
        return True


def ea_unmatched(guild_id: int):
    with get_conn() as conn:
        return [dict(r) for r in conn.execute(
            "SELECT * FROM ea_matches WHERE guild_id=? AND ntf_match_id IS NULL AND kind='friendly' ORDER BY played_at", (guild_id,)
        ).fetchall()]


def ea_link_match(guild_id: int, ea_match_id: str, ntf_match_id: int) -> bool:
    """Ties an EA game to an NTF result. Each NTF result takes one EA game."""
    with get_conn() as conn:
        if conn.execute(
            "SELECT 1 FROM ea_matches WHERE guild_id=? AND ntf_match_id=?", (guild_id, ntf_match_id)
        ).fetchone():
            return False
        return conn.execute(
            "UPDATE ea_matches SET ntf_match_id=? WHERE guild_id=? AND ea_match_id=? AND ntf_match_id IS NULL",
            (ntf_match_id, guild_id, ea_match_id),
        ).rowcount == 1


def ea_candidate_results(guild_id: int, start: str, end: str):
    """Real (not test) NTF results reported between two UTC times
    ('YYYY-MM-DD HH:MM:SS') that no EA game is tied to yet, with both clubs."""
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT m.id, m.score_a, m.score_b, m.went_to_pens, m.winner_team_id, m.team_a_id, m.team_b_id, "
            "m.reported_at, ta.club_name AS club_a, tb.club_name AS club_b, s.season_number "
            "FROM matches m JOIN sessions s ON s.id = m.session_id "
            "JOIN teams ta ON ta.id = m.team_a_id JOIN teams tb ON tb.id = m.team_b_id "
            "WHERE s.guild_id=? AND m.status='reported' AND m.reported_at BETWEEN ? AND ? "
            "AND EXISTS (SELECT 1 FROM match_participants mp WHERE mp.match_id = m.id) "
            "AND NOT EXISTS (SELECT 1 FROM ea_matches e WHERE e.guild_id = s.guild_id AND e.ntf_match_id = m.id)",
            (guild_id, start, end),
        ).fetchall()
        return [dict(r) for r in rows]


def ea_game_lengths(guild_id: int, ea_match_ids) -> dict:
    """{ea_match_id: longest secondsPlayed by anyone in it} - a game's length,
    for turning minutes played into full-game equivalents."""
    ids = list(set(ea_match_ids))
    out = {}
    with get_conn() as conn:
        for i in range(0, len(ids), 500):
            chunk = ids[i:i + 500]
            for r in conn.execute(
                f"SELECT ea_match_id, MAX(seconds) FROM ea_player_stats WHERE guild_id=? AND ea_match_id IN ({','.join('?' * len(chunk))}) "
                "GROUP BY ea_match_id", (guild_id, *chunk)
            ).fetchall():
                out[r[0]] = r[1] or 0
    return out


def ea_season_rows(guild_id: int, season: int):
    """Every player line from EA games tied to an NTF result in this season,
    with who actually played that NTF game (discord id -> 'win'/'loss')."""
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT p.*, e.ntf_match_id FROM ea_player_stats p JOIN ea_matches e "
            "ON e.guild_id = p.guild_id AND e.ea_match_id = p.ea_match_id "
            "JOIN matches m ON m.id = e.ntf_match_id JOIN sessions s ON s.id = m.session_id "
            "WHERE p.guild_id=? AND s.season_number=? AND m.status='reported'",
            (guild_id, season),
        ).fetchall()
        match_ids = {r["ntf_match_id"] for r in rows}
        played = {}
        for mid in match_ids:
            played[mid] = {
                r[0]: r[1] for r in conn.execute(
                    "SELECT player_id, result FROM match_participants WHERE match_id=?", (mid,)
                ).fetchall()
            }
        return [dict(r) for r in rows], played


def ea_division_rows(guild_id: int, season: int):
    """Every player line from EA league/playoff games counted in this season,
    with the game's score for working out W/D/L."""
    with get_conn() as conn:
        return [dict(r) for r in conn.execute(
            "SELECT p.*, e.kind, e.club_a, e.score_a, e.club_b, e.score_b FROM ea_player_stats p JOIN ea_matches e "
            "ON e.guild_id = p.guild_id AND e.ea_match_id = p.ea_match_id "
            "WHERE p.guild_id=? AND e.kind<>'friendly' AND e.season_number=?",
            (guild_id, season),
        ).fetchall()]


def ea_remember_own_club(guild_id: int, club_id: str, name: str):
    """Remembers the current EA name of one of this server's own clubs (one
    of the ids given to /ea_setup), as seen in the stats sent."""
    if not name:
        return
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO ea_own_clubs (guild_id, club_id, name) VALUES (?, ?, ?) "
            "ON CONFLICT(guild_id, club_id) DO UPDATE SET name=excluded.name",
            (guild_id, str(club_id), name),
        )


def ea_own_club_names(guild_id: int) -> list:
    """Names of this server's own EA clubs (the /ea_setup ids) - e.g. a club
    only used for division games that was never added to the NTF club list.
    Opponents are never included, though EA sends their players too."""
    with get_conn() as conn:
        return [r[0] for r in conn.execute(
            "SELECT name FROM ea_own_clubs WHERE guild_id=? ORDER BY name", (guild_id,)
        ).fetchall()]


def ea_club_division_games(guild_id: int, season: int):
    """This season's EA division (league/playoff) games, newest first - one row
    per game, whoever played in it."""
    with get_conn() as conn:
        return [dict(r) for r in conn.execute(
            "SELECT ea_match_id, played_at, kind, club_a, score_a, club_b, score_b FROM ea_matches "
            "WHERE guild_id=? AND kind<>'friendly' AND season_number=? ORDER BY played_at DESC, ea_match_id DESC",
            (guild_id, season),
        ).fetchall()]


def ea_matched_sessions(guild_id: int, ntf_match_ids):
    """ntf match id -> (session id, season session no, mode)."""
    if not ntf_match_ids:
        return {}
    with get_conn() as conn:
        rows = conn.execute(
            f"SELECT m.id, s.id AS sid, COALESCE(s.season_session_no, s.id) AS no, s.mode FROM matches m "
            f"JOIN sessions s ON s.id = m.session_id WHERE m.id IN ({','.join('?' * len(ntf_match_ids))})",
            list(ntf_match_ids),
        ).fetchall()
        return {r["id"]: (r["sid"], r["no"], r["mode"]) for r in rows}


def ea_record_performance(guild_id: int, ntf_match_id: int, mode: str, entries, apply: bool):
    """Saves each player's Performance Score for one NTF game, once. When
    apply, also moves their visible and hidden MMR by the top-up (never below
    0), all in one transaction. entries: [(discord_id, ps, delta)]. Returns
    the entries that were new (a game already scored is left alone)."""
    done = []
    with get_conn() as conn:
        for discord_id, ps, delta in entries:
            cur = conn.execute(
                "INSERT OR IGNORE INTO ea_performance (guild_id, ntf_match_id, discord_id, ps, mmr_delta, mode, applied) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (guild_id, ntf_match_id, discord_id, ps, delta, mode, 1 if apply else 0),
            )
            if cur.rowcount != 1:
                continue
            done.append((discord_id, ps, delta))
            if apply and delta:
                conn.execute(
                    "UPDATE player_mode_stats SET hidden_mmr=MAX(0, COALESCE(hidden_mmr, mmr) + ?), mmr=MAX(0, mmr + ?) "
                    "WHERE guild_id=? AND discord_id=? AND mode=?",
                    (delta, delta, guild_id, discord_id, mode),
                )
    return done


def ea_performance_rows(guild_id: int):
    with get_conn() as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM ea_performance WHERE guild_id=?", (guild_id,)).fetchall()]


def ea_nearby_results(guild_id: int, start: str, end: str):
    """Every reported NTF result between two UTC times (test sessions too),
    with both clubs, for explaining why an EA game didn't match."""
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT m.id, m.score_a, m.score_b, m.went_to_pens, m.winner_team_id, m.team_a_id, m.team_b_id, "
            "m.reported_at, ta.club_name AS club_a, tb.club_name AS club_b, COALESCE(s.season_session_no, s.id) AS session_no, "
            "EXISTS (SELECT 1 FROM match_participants mp WHERE mp.match_id = m.id) AS real_game, "
            "EXISTS (SELECT 1 FROM ea_matches e WHERE e.guild_id = s.guild_id AND e.ntf_match_id = m.id) AS taken "
            "FROM matches m JOIN sessions s ON s.id = m.session_id "
            "JOIN teams ta ON ta.id = m.team_a_id JOIN teams tb ON tb.id = m.team_b_id "
            "WHERE s.guild_id=? AND m.status='reported' AND m.reported_at BETWEEN ? AND ?",
            (guild_id, start, end),
        ).fetchall()
        return [dict(r) for r in rows]


def correct_keeper_credit(guild_id, match_id, member_id, admin_id, add):
    """Change one reported NTF game's linked keeper and audit it atomically."""
    with get_conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        rows = conn.execute("""
            SELECT p.*, l.persona_id AS linked_id, l.ea_name AS linked_name
            FROM ea_matches e JOIN ea_player_stats p
              ON p.guild_id=e.guild_id AND p.ea_match_id=e.ea_match_id
            JOIN matches m ON m.id=e.ntf_match_id
            JOIN sessions s ON s.id=m.session_id AND s.guild_id=e.guild_id
            JOIN ea_links l ON l.guild_id=e.guild_id AND l.discord_id=?
            WHERE e.guild_id=? AND m.id=? AND m.status='reported'
              AND lower(trim(p.pos)) IN ('goalkeeper','gk')
              AND EXISTS (SELECT 1 FROM match_participants t
                          WHERE t.guild_id=e.guild_id AND t.match_id=m.id AND t.player_id=l.discord_id)
        """, (member_id, guild_id, match_id)).fetchall()
        keepers = [r for r in rows if (
            r["persona_id"] == r["linked_id"] if r["linked_id"] else
            r["ea_name"].strip().casefold() == r["linked_name"].strip().casefold()
        )]
        if len(keepers) != 1:
            raise ValueError("Could not identify one goalkeeper. Check the NTF match ID, roster, EA link and import.")
        row = keepers[0]
        credit = int(bool(add))
        if row["clean_sheet"] == credit:
            raise ValueError("Already credited." if add else "No clean sheet to deduct.")
        key = (guild_id, row["ea_match_id"], row["persona_id"])
        conn.execute("UPDATE ea_player_stats SET clean_sheet=?, keeper_override=?, pos='goalkeeper' "
                     "WHERE guild_id=? AND ea_match_id=? AND persona_id=?", (credit, credit, *key))
        conn.execute("INSERT INTO keeper_corrections "
                     "(guild_id, ea_match_id, persona_id, match_id, member_id, admin_id, old_credit, new_credit) "
                     "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                     (*key, match_id, member_id, admin_id, row["clean_sheet"], credit))


def match_history(guild_id, member_id=None, *, add=None, search="", limit=10):
    """Reported games, optionally restricted to a linked keeper's unique appearances."""
    with get_conn() as conn:
        if member_id is None:
            return [dict(r) for r in conn.execute("""
                SELECT m.id AS mid, m.reported_at, a.club_name AS club_a,
                       b.club_name AS club_b, m.score_a, m.score_b
                FROM matches m JOIN sessions s ON s.id=m.session_id
                JOIN teams a ON a.id=m.team_a_id AND a.session_id=s.id
                JOIN teams b ON b.id=m.team_b_id AND b.session_id=s.id
                WHERE s.guild_id=? AND m.status='reported'
                ORDER BY m.reported_at DESC, m.id DESC LIMIT ?
            """, (guild_id, limit))]
        rows = conn.execute("""
            SELECT m.id AS mid, m.reported_at, e.club_a, e.club_b, e.score_a, e.score_b,
                   p.clean_sheet, p.persona_id, p.ea_name, l.ea_name AS linked_name,
                   l.persona_id AS linked_id
            FROM ea_links l JOIN ea_matches e ON e.guild_id=l.guild_id
            JOIN matches m ON m.id=e.ntf_match_id
            JOIN sessions s ON s.id=m.session_id AND s.guild_id=e.guild_id
            JOIN ea_player_stats p ON p.guild_id=e.guild_id AND p.ea_match_id=e.ea_match_id
            WHERE l.guild_id=? AND l.discord_id=? AND m.status='reported'
              AND lower(trim(p.pos)) IN ('goalkeeper','gk')
              AND (coalesce(l.persona_id,'')='' OR p.persona_id=l.persona_id)
              AND m.id IN (SELECT match_id FROM match_participants WHERE guild_id=? AND player_id=?)
            ORDER BY m.reported_at DESC, m.id DESC
        """, (guild_id, member_id, guild_id, member_id))
        games = {}
        for r in rows:
            if not r["linked_id"] and r["ea_name"].strip().casefold() != r["linked_name"].strip().casefold():
                continue
            games[r["mid"]] = None if r["mid"] in games else dict(r)
        query = search.strip().casefold().replace("–", "-")
        return [r for r in games.values() if r and
                (add is None or bool(r["clean_sheet"]) != add) and
                query in match_label(r).casefold().replace("–", "-")][:limit]


def match_label(r):
    def club(name):
        return " ".join((name or "?").split())[:28]
    date = (r["reported_at"] or "Date unknown")[:16]
    score = "vs" if None in (r["score_a"], r["score_b"]) else f"{r['score_a']}–{r['score_b']}"
    return f"#{r['mid']} · {date} · {club(r['club_a'])} {score} {club(r['club_b'])}"[:100]
