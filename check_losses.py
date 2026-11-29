"""Read-only check of everyone's wins and losses (Founder request, 29 Nov 2026).

Opens the database read-only (nothing is changed, the bot can keep running)
and, for the current season in each mode, lists:
  1. players whose W-L on their profile differs from the games the bot has
     on record for them (an admin's /add_losses, /deduct_losses or win
     corrections also show up here - those are expected);
  2. players given two results in one round of a session (the bug fixed on
     29 Nov: someone moved mid-game into a game that hadn't kicked off yet);
  3. players with two result rows for the same game.

    PRO_CLUBS_DB_PATH=~/ntf-data/pro_clubs.db .venv/bin/python check_losses.py
"""

import os
import sqlite3
import sys

import config


def main() -> int:
    path = config.DB_PATH
    if not os.path.exists(path):
        print(f"No database at {path} - set PRO_CLUBS_DB_PATH (see the command at the top of this file).")
        return 1
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    names = {(r["guild_id"], r["discord_id"]): r["display_name"] for r in conn.execute(
        "SELECT guild_id, discord_id, display_name FROM players")}
    problems = 0
    for g in conn.execute("SELECT guild_id, season_number FROM guild_config").fetchall():
        gid, season = g["guild_id"], g["season_number"] or 1
        print(f"Server {gid} - Season {season}")
        for mode in ("league", "rivals"):
            hist = {}
            for r in conn.execute(
                "SELECT player_id, result, COUNT(*) c FROM match_participants "
                "WHERE guild_id=? AND mode=? AND season_number=? AND player_id>0 GROUP BY player_id, result",
                (gid, mode, season),
            ):
                w, l = hist.get(r["player_id"], (0, 0))
                hist[r["player_id"]] = (w + r["c"], l) if r["result"] == "win" else (w, l + r["c"])
            stats = {r["discord_id"]: (r["wins"], r["losses"]) for r in conn.execute(
                "SELECT discord_id, wins, losses FROM player_mode_stats "
                "WHERE guild_id=? AND mode=? AND discord_id>0 AND wins + losses > 0", (gid, mode))}
            gaps = []
            for pid in sorted(set(hist) | set(stats)):
                s, h = stats.get(pid, (0, 0)), hist.get(pid, (0, 0))
                if s != h:
                    gaps.append(f"   {names.get((gid, pid), pid)}: profile {s[0]}W-{s[1]}L, games {h[0]}W-{h[1]}L "
                                f"({s[1] - h[1]:+d} losses)")
            doubles = conn.execute(
                "SELECT mp.player_id, m.session_id, m.round_no, COUNT(*) c, "
                "SUM(mp.result='loss') losses FROM match_participants mp JOIN matches m ON m.id = mp.match_id "
                "WHERE mp.guild_id=? AND mp.mode=? AND mp.season_number=? AND mp.player_id>0 "
                "GROUP BY mp.player_id, m.session_id, m.round_no HAVING c > 1",
                (gid, mode, season),
            ).fetchall()
            dupes = conn.execute(
                "SELECT player_id, match_id, COUNT(*) c FROM match_participants "
                "WHERE guild_id=? AND mode=? AND season_number=? GROUP BY player_id, match_id HAVING c > 1",
                (gid, mode, season),
            ).fetchall()
            print(f" {mode.title()}: {len(stats)} players checked")
            if gaps:
                print("  Profile W-L doesn't match games on record:")
                print("\n".join(gaps))
            for d in doubles:
                print(f"  {names.get((gid, d['player_id']), d['player_id'])}: {d['c']} results in round {d['round_no']} "
                      f"of session {d['session_id']} ({d['losses']} of them losses)")
            for d in dupes:
                print(f"  {names.get((gid, d['player_id']), d['player_id'])}: game {d['match_id']} recorded {d['c']} times")
            if not (gaps or doubles or dupes):
                print("  All correct.")
            problems += len(gaps) + len(doubles) + len(dupes)
    conn.close()
    print("Done - nothing was changed." if problems else "Done - no problems found, nothing was changed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
