#!/usr/bin/env bash
# One-line update for the NTF bot on the server (Founder request, 30 Nov 2026).
#
#   bash ~/ntf-pro-clubs-bot-/deploy/update.sh
#
# Does the whole routine: checks no session is running, pulls the latest code,
# backs up the database and checks the backup, restarts the bot and shows the
# log. It stops at the first step that fails, before the restart, so a failed
# update never takes the bot down.
#
#   --force   update even if a session is running (the restart ENDS it)
#
# Everything is inside main() so the whole file is read before anything runs:
# the "git pull" below may replace this very file.

main() {
    set -euo pipefail
    local repo="$HOME/ntf-pro-clubs-bot-"
    local py="$repo/.venv/bin/python"
    export PRO_CLUBS_DB_PATH="${PRO_CLUBS_DB_PATH:-$HOME/ntf-data/pro_clubs.db}"
    local force=0
    [ "${1:-}" = "--force" ] && force=1

    cd "$repo"

    echo "== 1/5 Checking for running sessions"
    local active
    active=$("$py" - <<'PY'
import os, sqlite3, sys
path = os.environ["PRO_CLUBS_DB_PATH"]
if not os.path.exists(path):
    print("nodb"); sys.exit(0)
conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
try:
    print(conn.execute("SELECT COUNT(*) FROM sessions WHERE status='active'").fetchone()[0])
except sqlite3.Error:
    print(0)
PY
)
    if [ "$active" = "nodb" ]; then
        echo "STOPPED: no database at $PRO_CLUBS_DB_PATH. Nothing was changed."
        exit 1
    fi
    if [ "$active" != "0" ] && [ "$force" = "0" ]; then
        echo "STOPPED: $active session(s) running. Restarting would end them."
        echo "Wait until they finish, or run again with --force. Nothing was changed."
        exit 1
    fi
    echo "   none running (or --force given)"

    echo "== 2/5 Getting the latest code"
    local before after
    before=$(git rev-parse HEAD)
    git pull --ff-only
    after=$(git rev-parse HEAD)
    if [ "$before" = "$after" ]; then
        echo "   already up to date"
    else
        git --no-pager log --oneline "$before..$after"
        if ! git diff --quiet "$before" "$after" -- requirements.txt; then
            echo "   requirements changed: installing"
            "$repo/.venv/bin/pip" install -q -r requirements.txt
        fi
    fi

    echo "== 3/5 Backing up the database"
    "$py" backup.py --verify

    echo "== 4/5 Restarting the bot"
    sudo systemctl daemon-reload
    sudo systemctl restart ntf-bot
    sleep 8

    echo "== 5/5 Bot status and log"
    if [ "$(systemctl is-active ntf-bot)" = "active" ]; then
        echo "   BOT IS RUNNING"
    else
        echo "   BOT IS NOT RUNNING - send this screen to Claude"
    fi
    sudo journalctl -u ntf-bot -n 15 --no-pager
}

main "$@"
exit
