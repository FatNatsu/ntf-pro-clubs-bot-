# NTF — Pro Clubs Discord Bot

Auto-balanced Pro Clubs sessions: ready-check → team draft → auto voice
channels → captain-run match reporting → live MMR/ranks → post-match stats.
Built for console players — almost everything is button-driven.

## 1. Create the bot application

1. https://discord.com/developers/applications → **New Application** → name it `NTF`.
2. **Bot** tab → Add Bot → copy the **Token** (`DISCORD_BOT_TOKEN`).
3. **Privileged Gateway Intents**: enable **Server Members Intent**. (Message
   Content is NOT required — everything runs on slash commands/buttons.)
4. **OAuth2 → URL Generator**: scopes `bot` + `applications.commands`.
   Bot permissions: Manage Channels, Move Members, Mute Members,
   View Channels / Connect / Speak, Send Messages / Embed Links.
5. Invite NTF using the generated URL.

## 2. Run it

```bash
pip install -r requirements.txt
export DISCORD_BOT_TOKEN="your-token-here"
export DISCORD_GUILD_ID="your-server-id"   # optional, makes slash commands sync instantly
python bot.py
```

`pro_clubs.db` (SQLite) is created in the working directory on first run —
that's your whole database.

## 3. One-time server setup (admins)

```
/ntf_setup
```
Creates (or locates, if you rename/move them) the **permanent** channels:
- the NTF queue channel, where players ready up
- 🏆 **#leaderboard** — live-updated leaderboards, top 10 by MMR for each mode
- 📜 **#session-history**, 🔒 **#admin-log** and 🏅 **#season-archive**

There is no permanent "in-progress" channel any more: while a session runs,
each game's public match channel shows everything (see step 8).

Then:
```
/club add name:Real Madrid          (repeat for every club you want in the pool)
/captain add member:@SomePlayer     (repeat for everyone who should auto-captain)
```
Wherever you want the queue itself:
```
/queue_panel
```
Posts the **NTF Pro Clubs Queue** entry point. Only admins (Manage Server)
can post this panel; any player can then ready up from it.

## 4. How a session flows

1. Player taps **Join Rivals** or **Join League**, picks their platform
   (**PS5**/**PC**) — that's their ready-up in one step. This creates/updates
   a dedicated **ready-check message** for that mode with a live list, so
   from then on players can ready up directly from that message too instead
   of going back to the main panel.
   The panel shows each mode's count, a progress bar, its status and its
   rules. Admins can **⏸️ Pause Queue** on a mode's ready check: nobody new
   can ready up and a running start countdown stops, but everyone already
   readied stays in (and can still leave). **▶️ Resume Queue** puts it back;
   if the queue is still full, the countdown carries on from where it was
   paused (at least 5 seconds). If anyone left while it was paused, the
   countdown starts from the top once the queue is full again. League and
   Rivals pause separately. If a session ever fails to start, everyone is
   put back in the queue and it pauses itself; an admin presses Resume to
   try again.
2. **League** needs 24 ready (4 teams of 6), **Rivals** needs 22 (2 teams
   of 11). The two modes have separate sizes throughout. Once a mode hits its
   number, a **15-second countdown** starts (last chance to back out) before
   the bot locks it in. If someone leaves during the countdown it stops, and
   it starts again when the queue is full. A queue never starts short by
   itself; only Force Start can do that. Someone who is on a team in a
   session that's still running can't ready up for another one.
3. **Force start**: if a queue stalls, an admin can hit **⚡ Force Start**
   on the ready-check message once there are 3 per team — **12+** ready in
   League, **6+** in Rivals. It skips the countdown and starts immediately
   with however many are ready, split evenly (16 in League seats 4 per
   team).
4. **Closing a queue**: admins can close either queue on demand with
   **`/close_queue mode:<rivals|league>`**. (There is no automatic
   time-out: a queue stays open until it fills, is force started or is
   closed.) When a session ends, the queue channel is tidied: the bot
   removes its own old messages, but never the panel, a live ready check,
   another running session's posts, pinned messages or anything people wrote.
5. At pop time, the bot lays the session out as one small category for the
   Bench and then **one category per game** being played at the same time
   (League has two games a round, Rivals one):

   ```
   PRO CLUBS SESSION #12 · BENCH (LEAGUE)
       📋 sub-queue            everyone: whose turn it is, who's waiting
       🪑 Bench                voice, no player cap
   PRO CLUBS SESSION #12 · MATCH 1 · Dhafar vs NTF
       📋 match-1              everyone, read-only: both rosters + Watch buttons
       🎛️ match-1-captains     only that game's two captains (and admins)
       Dhafar                  voice, limited to the mode's team cap
       NTF                     voice
   PRO CLUBS SESSION #12 · MATCH 2 · ...
   ```

   Each game's two captains get their own channel and panel, separate from
   the other game. In League the opponents change every round, so at the
   start of each round the bot moves every team's voice channel under the
   game it's now playing in and lets the right two captains into each
   captains channel. (Discord always lists a category's text channels above
   its voice channels, which is why each game has its own category.)
6. Captains are auto-picked from your whitelist (fills in with the
   highest-MMR remaining players if you don't have enough whitelisted
   captains queued). Everyone else is placed strongest first, each onto
   whichever team currently has the lowest total (hidden) MMR, so total team
   strength is as even as possible. **Players who readied up as 🖥️ PC are
   dragged into their team's call** (Discord can only move people already in
   some voice channel). **🎮 Console players are never dragged** (it knocks
   them about): the bot posts each team's call link tagging everyone who
   wasn't moved - console players, and PC players who weren't in voice - and
   they tap it and join. Subs and transferred players are handled the same
   way. Only rostered players can get into a team's call. (Which platforms
   are dragged: `DRAG_PLATFORMS` in `config.py`.)
7. In each game's **captains channel**, a round starts with a
   **`━━━ ROUND N ━━━`** divider, then that fixture's panel: **▶️ Match
   Live** at kick-off, then two big red buttons to report the winner.
   **Match Live has to be pressed before a result can be reported**: it
   tells everyone the game is on and locks both rosters for MMR. A paused
   match has to be resumed first.
   Tapping a side pops up a scoreline prompt, then locks the result in —
   winner turns 👑 green, both buttons disable. If players lag out and the
   game has to be restarted, either captain (or an admin) presses
   **⏸️ Pause Match**: the match shows as paused everywhere and the rosters
   unlock, so a sub brought on during the pause counts. **Resume Match**
   puts it live again and re-locks the rosters. Underneath sits the
   **captain panel** for roster changes, and a copy of the live Sub Queue.
8. Each game's **public match channel** shows both teams, their captains
   and players, whether the game is waiting, live or finished, and
   **👀 Watch \<Club\>** buttons that let anyone already in a voice channel
   spectate (auto-muted). Under the rosters a **Recent changes** list shows
   the latest subs, transfers, removals and captain changes for **those two
   teams only** (a transfer between the two games shows in both), and a
   **Results so far** list shows every score reported this session, from
   both games. It is all one message the bot keeps up to date, so nothing
   scrolls away. The final standings are posted here too.
9. The **captain panel** acts on the team of whoever presses it:
   - **🔁 Add sub** pulls a player from Bench straight onto your team
     (longest-waiting players first, best MMR fit among them). The turn
     order runs across the whole session: the team with the fewest players
     goes next, whichever game it's in.
   - **🔄 Transfer Player** moves one of **your own** players onto any other
     team with room, including a team in the other game.
   - **❌ Remove Player** takes one of **your own** players off the roster.
   - **🪑 Close / Open Bench** (also `/bench close|open`, captains and
     admins): closing hides the Bench from everyone and switches its chat
     off, for when people troll or keep asking to be subbed in. Captains,
     ghosts and admins keep full access; anyone already sitting in it stays
     (and can still be pulled as a sub) but can't type. A notice goes in the
     Bench chat and the admin log. Opening puts it back to normal. The state
     is kept on the channel, so it survives a bot restart.
   - A captain can never transfer or remove another team's player; admins
     can, from the admin panel (below).
   - In League a transfer only fills a team to 6 — the 7th seat only ever
     comes through **➕ Request 7th player**.
   - **League:** Add sub only fills a team up to **6**. A team at 6 can take
     one more, to a hard maximum of **7**, only if its captain (or an admin)
     presses **➕ Request 7th player** — and only once no other team is
     still under 6.
   - **Rivals:** Add sub fills a team all the way to its cap of **11**.
   - When a team reaches its cap, its voice channel is renamed
     "<club> - MAX Players"; the name goes back when a seat opens. Discord
     only lets a channel be renamed about twice every ten minutes, so the
     name can lag behind.
   - The Bench is always open to everyone, even while **every** team is at
     its hard cap (7 in League, 11 in Rivals): late arrivals wait there and
     keep their place in the sub queue until a spot opens. (It used to be
     hidden, then locked, while every team was full; console Discord shows
     neither hidden nor locked channels, so since 12 Dec 2026 it's always
     open.) Players already on a team can sit in it too (console hides locked
     channels), but anyone on a team in any running session is never listed
     in the Sub Queue and never offered as a sub. Team calls stay locked to
     their team, captains, spectators and admins (Founder's choice, 12 Dec 2026).
   - A team channel's user limit is the cap **plus** one for every spectator
     watching it and every admin sitting in it who isn't on the team (11
     becomes 13 with two extra), and drops back when they leave.
10. **MMR updates the moment each result is reported** — a fixed amount per
    win or loss that depends on the player's own rank (from +32/0 at G to
    +10/-24 at S+; the table is `K_FACTORS` in `config.py`), so wins and
    losses matter less individually near the top and the ladder stays
    stable. A result is saved in one go (MMR, record, history) and can never
    be counted twice. Scores are checked: whole numbers from 0 to 99, the
    winner must be ahead, and a level score has to go through Went to
    Penalties. By the time the last match is in, every player's MMR for
    the session is already settled. S rank starts at 1,100 MMR and S+ at 1,500.
11. **Admins** run the session from the **admin log** channel. When a
    session starts the bot posts there: a pinned **live status** message
    (each game in the current round: waiting / LIVE / finished with the
    score) and an **admin panel** — Pull Sub For Team, Transfer Player,
    Remove Player, Reassign Captain, **🪑 Close / Open Bench** and **🛑 End Session**. Every action
    during the session (subs, transfers, removals, captain changes, matches
    going live, results, undos) is logged underneath, as before. Ending the
    session is admin-only; captains no longer have that button. If a server
    has no admin log set up, admins still have `/force_end_session` and
    `/admin_end_all_sessions`.
12. When the final round completes, each game's public match channel and
    captains channel post the session summary — every team's win/loss
    record, ranked 🥇🥈🥉 down to last place. That stays up for **60
    seconds**, then every session category (Bench, each game's channels and
    team VCs) is torn down automatically. **#session-history** keeps the
    record for the season: the winner, the full final table and every score
    (the channel is cleared at each season reset; the season's sessions and
    results stay saved in the database, and its final records show in the
    profile Season menu). The
    final standings and the +15 session bonus happen once, even when both
    League games finish at the same moment, and a result can't be undone
    after the final standings are in.
    - **Ranking:** wins, then fewest losses, then goal difference (League only; Rivals ignores goals: 1 win each always means a Decider).
    - **Decider:** if two teams are still level for 1st, they play one more
      game, the Decider. It counts for MMR like any other game, and the
      winner takes 1st. If an admin ends the session before it's played,
      the two teams share 1st.
    - **Three or more level for 1st** (League only): most goals scored
      wins; if they're still level, they share 1st.
    - **Who gets the +15:** everyone who played at least one game for the
      winning team, plus everyone on it when the session ends, once each.
    The admin panel is removed and the final status stays in the admin log
    as part of the record.

### Look: banners and colours

Panels carry a banner strip on top and an accent colour down the left edge:
cyan for League, purple for Rivals, grey-blue for admin and shared panels.
The banner pictures live in `assets/banners/` (`queue`, `ready_check_league`,
`ready_check_rivals`, `match`, `captains`, `sub_queue`, `admin`,
`leaderboard`, `session_history`, `season_archive`). A banner file that is
missing is simply skipped, so
adding one is just dropping a `.jpg` with the right name into that folder.
The shared helpers are in `ui.py`.

## 5. Stats & leaderboard, anywhere, anytime

```
/rank [member]                    → leaderboard position (#4 of 23), MMR, W/L, MMR to the spot above
/leaderboard                      → top 10 by MMR for a mode, with the season countdown
/player_stats [member]            → rank, record, last-10 form, best club, most-played-with teammate
/stats [member]                    → Premier League style season card from EA (buttons: NTF games / Division games): appearances, minutes, W-D-L, goals, assists, G+A, per-game rates (a sub counts as part of a game), shots and conversion, pass completion, tackles and success, goalkeeping, red cards. Percentages are season totals; passes, shots, cards and goals conceded count from games sent after 18 Dec 2026
/club_stats club_name:<name>      → club card (the picker also lists your division-only EA clubs, e.g. Sellers V2): bot-game record and form (unplayed modes hidden), EA division W-D-L, goals and form, EA stat leaders (goals, assists, MOTM, best rating) for bot and division games, top player
```
🏆 #leaderboard also keeps one message permanently up to date, refreshed
after every reported result.

## MMR bands (gains only, never shown)

Since 18 Dec 2026 the leaderboard, `/rank`, profiles and the season archive
show plain positions (#1, #2, #3...) with no rank letters: letters belong to
the tier list (S/A/B/C/D) alone. The bands below still set how much a win or
loss is worth on the visible ladder (`K_FACTORS` in `config.py`).

| Band | MMR floor | Win | Loss |
|------|-----------|-----|------|
| G    | below 300 | +32 | -0  |
| F    | 300       | +30 | -6  |
| E    | 400       | +29 | -12 |
| D    | 500 (start) | +28 | -18 |
| C    | 600       | +27 | -20 |
| B    | 700       | +26 | -22 |
| A    | 900       | +26 | -30 |
| S    | 1100      | +16 | -20 |
| S+   | 1500      | +10 | -24 |

Only individual players carry MMR — clubs/teams only ever have plain
win/loss records (see `/club_stats`). Tune all of this, team size, bench size, and
the queue/timeout numbers in `config.py`.

## Adding NTF to more than one server

A single bot application/token can be in as many servers as you want — you
don't need a second bot or a second token. Just re-open the OAuth2 invite
URL from step 4 and pick the other server (whoever does it needs Manage
Server permission there).

**Every server gets its own isolated data.** Clubs, the captain whitelist,
player MMR/ranks, match history, and the leaderboard are all scoped per
server — a player who's in two of your servers has a completely separate
MMR/rank in each one, and club name pools don't leak between servers either.
Run `/ntf_setup`, `/club add`, and `/captain add` again in each new server;
they only affect that server.

Queues and live sessions were already per-server from day one, so multiple
servers can even run sessions at the same time off the one running bot
process without interfering with each other.

## Known assumptions / things worth knowing

- **Discord can't force-join someone into voice from nowhere** — it can only
  *move* someone already connected somewhere.
- **Sessions live in memory while the bot is running.** A mid-session
  restart loses that session's live state (current round, etc.) — finish or
  end sessions before restarting the bot. Everything already reported
  (MMR, match/club history) is safe in the database regardless.
- Force-start team size is `players_ready // num_teams`, so a 16-player
  League force start seats 4 per team and a 12-player one seats 3; the
  voice channels are still created at the mode's full cap so subs can fill
  the rest later.
- Round matchups use a standard round-robin **circle method** for League, so
  it's a genuine mini-league, not a random bracket.
- The 5-minute League auto-close timer starts on the *first* person readying
  up for League, not from when the panel was posted.

## Seasons, the countdown, the Golden Crown and medals

- A season lasts `SEASON_LENGTH_DAYS` (60 days, about 2 months) from its start, saved when it starts. Season 1 started before that and keeps its 30 days (ends 26 Dec 2026). The clock
  starts by itself the first time the bot sees a server that has run
  `/ntf_setup`.
- Both leaderboards show the season number and when it ends. The date counts
  down by itself (Discord date stamps), in each member's own time zone.
- `SEASON_WARNING_HOURS` (24) before the end, a warning is posted in the
  season archive.
- When the countdown runs out the bot resets the season by itself. If a
  session is live it waits and tries again every 10 minutes.
  `/season_reset` still works and ends the season early.
- **Golden Crown and medals:** at each reset, the top 3 on each mode's
  leaderboard (highest MMR among players who played; ties: more wins, then
  fewer losses) get the 👑 Golden Crown (1st), 🥈 Silver Medal (2nd) and
  🥉 Bronze Medal (3rd). They're named in the season archive, carry their
  mark on the leaderboard, in `/rank` and on profiles for the next season,
  and stay in that season's profile history. (Before 18 Dec 2026 the crown
  went to the most wins; those seasons keep their winner.)
- **Each season keeps its own history.** The reset puts MMR and records back
  to the start, but every session, match and club result stays saved under
  its season, along with every player's final record and the Golden Crown
  winners. Leaderboards, profiles, club stats, head-to-head and
  `/session_history` show the current season. Session numbers start from #1
  each season. The #session-history channel is still cleared at each reset.
- **Profiles have a Season menu** once a player has an ended season: pick a
  season to see that season's final rank, MMR, W-L, form, crown and
  highlights (best club, teammates, rival).

## EA friendly stats (goals, assists, ratings)

EA refuses requests from servers and from programs, so the bot never asks EA
itself. An admin sends the club's EA page from their own browser after a game
night, and NTF matches each EA game to the NTF result it belongs to (same two
clubs, same score, reported soon after). Only matched games count, and only
for the member linked to that EA name who played that NTF game.

- `/ea_setup club_id:<ids>` (admin, once) — your clubs' EA ids separated by commas
  (e.g. `338654, 103917, 2528269`). Makes the hidden `#ea-stats-inbox`
  channel and gives you the **Send to NTF** bookmark, which reads every club's page
  (EA shows one club and one kind of game per page: friendlies, division league,
  division playoffs). Turn on **Message Content
  Intent** in the Developer Portal too (the bot starts without it if it's off).
- After a game night: click **Send to NTF** (it opens the club's EA page), then
  click it again on that page. EA's page blocks sending to Discord, so it
  saves one file of every club's games; run `/ea_import` and attach it. On a
  phone, run the bookmark by typing its name in Chrome's address bar and
  tapping the ⭐ suggestion. The admin log reminds
  you when a session ends. `/ea_import` takes a saved copy of the page instead.
- `/link_ea ea_name` — players link their EA name. If it's taken they're told,
  and admins get a note; admins fix it with `/link_ea ea_name member:@them`,
  which moves the name over. `/unlink_ea` removes a link; `/ea_links` (admin)
  lists every link with ⚠️ on any that keeps turning up in games that member
  didn't play. Fixing a link moves that season's stats with it.
- **Performance Score (PS)**, per player per NTF game: their EA rating minus
  the season's normal for their position, minus their team's average of the
  same in that game. 0 = played to the team's level. Only players who played at
  least half the game get one.
- **MMR top-up** = PS × 4, capped at a quarter of a win at the player's rank,
  on visible and hidden MMR, once per game, when that game's stats arrive.
  `/performance_mmr on|off` (admin). Off (the default) is practice mode: the
  admin log shows what MMR would have done.
- `/player_stats` shows NTF games (goals, assists, rating, MOTM, clean sheets,
  average PS) and **Division games** (EA league/playoff games vs other clubs:
  goals, assists, rating, W-D-L). Division games are credited by EA link alone
  (no NTF result to check) and count in the NTF season they were played in.
- `/golden_boot [games]` — most goals this season in NTF games (default) or
  Division games. Ties: assists, then goals per game.
- `/golden_playmaker [games]` — most assists this season, same choice. Ties: goals,
  then assists per game.
- `/golden_glove [games]` — most clean sheets in goal (goalkeepers only), same
  choice. Ties: saves, then clean sheets per game.
- `/golden_wall [games]` — most tackles won as a defender (defenders only), same
  choice. Ties: tackle success, then tackles per game. Profiles show tackles and
  success rate (from 18 Dec 2026; earlier games show none).
- `/golden_ball [games]` — most Man of the Match awards (EA's own pick), same
  choice. Ties: average rating, then fewer games.
- **📊 ntf-tier-list** channel (made by `/ntf_setup`, top level and read-only like
  the leaderboard): one live tier list per season, updated every time stats are
  sent; last season's stays as its final.
- `/tier_list` — 5+ counted NTF games. 70% average PS (pulled towards 0 for few
  games, as if 5 extra games at 0), 30% win rate. Top 10% S, next 20% A, middle
  40% B, next 20% C, bottom 10% D.
- EA only keeps each club's last few games of each kind (5 on EA's NHL clubs):
  send after every session.

## Hidden MMR (admins only)

Every player has a second rating per mode that seasons never reset. It is
what teams and sub picks are balanced on, so a new season where everyone shows
the starting MMR still gets even teams. It never appears on the leaderboard,
in `/rank` or in match posts.

**Skill-based since 18 Dec 2026.** It used to copy the visible MMR's change,
and since a ladder win pays more than a loss costs, an average player who
played a lot climbed above a better player who played less. Now, before each
game, the two teams' average hidden MMR gives each side's chance of winning,
and the result moves every player by `K x (result - chance)`:
- even teams: +-12; a favourite (100 MMR higher) winning: +9 / -9; the
  underdog winning: +15 / -15. Never more than 24 a game (`HIDDEN_K`).
- a player's first 10 games in a mode (`HIDDEN_NEW_GAMES`) use 40
  (`HIDDEN_K_NEW`), so new players find their level fast.
- a result always moves a player at least 1, up for a win, down for a loss.
- Performance Score top-ups (when switched on) still nudge it.
- undoing a result takes back exactly the hidden change it made.

- `/hidden_mmr mode:<mode> [member]` — private view: hidden MMR, where the
  player finished last season, and this season's MMR. Without a member it
  lists the top 25.
- `/hidden_mmr_set member mode value` — set it by hand, for example from an
  old season's leaderboard. Visible MMR and records are not changed.
- `/hidden_mmr_rebuild` — replays every recorded bot game (test sessions
  left out) through the skill formula from the starting MMR and shows each
  player's hidden MMR now -> rebuilt. Nothing changes until an admin presses
  **Apply** (refused while a session runs; a backup is taken first). Visible
  MMR, records and the leaderboard are never touched. Hand-set values are
  replaced for players with games.

## Tests

```
python3 tests/run_all.py
```

Runs every test in `tests/` against a throwaway database, with a stand-in
for Discord (`tests/fakes.py`), so it never touches real player data or a
real server. Run it before every update to the live bot.

## Backups and restarts

- The bot backs the database up by itself before every season reset. A daily
  backup timer and the restore steps are in `deploy/ORACLE.md`.
- A running session lives in the bot's memory, so restarting the bot ends
  it. When the bot starts again it tidies up by itself: the cut-off
  session's channels are removed (only that session's, checked by their
  saved ids and name), spectator mutes it applied are lifted, results
  already reported stay saved and count, and the admin log gets a note. No
  session bonus is given for a session that didn't finish. The queue
  channel is tidied and gets a fresh panel. Still best to update between
  sessions.
- `/ntf_status` (admins, only you see it): sessions running, both queues,
  the newest backup and the last errors. Important failures (a session that
  won't start, a failed backup or season archive, a restart mid-session)
  are also posted in the admin log.
- `/end_vc channel:` (admins): when a session ends, finished or ended
  early, everyone still in its calls (players, the Bench, spectators) is
  moved into that voice channel before the calls are deleted. Run
  `/end_vc` with no channel to turn it off. The bot needs Move Members in
  that channel.
- Voice access follows the roster: a transferred or removed player loses
  their old team's call, and a replaced captain goes back to normal player
  access. Admins and ghosts are never changed.
