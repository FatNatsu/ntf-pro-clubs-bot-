"""
Turns a popped queue (list of player dicts: discord_id, mmr, is_captain,
is_na, is_girl) into balanced teams.

Algorithm:
1. If there are any NA-whitelisted players, build dedicated NA team(s)
   first - one team's worth of NA players, and if there are more than
   that, a SECOND dedicated NA team too, so more of them actually get to
   play together rather than sitting out. Anyone beyond what two teams can
   hold is drafted onto the other teams like everyone else.
2. Same clustering, separately, for the girl whitelist - runs on whatever
   is left of the pool after NA teams are built, so someone who happens to
   be on both lists is grouped once (via NA) rather than fought over by
   two competing "must be together" rules.
   Both clustering passes happen BEFORE normal captain selection
   specifically so a whitelisted player can never accidentally end up
   captaining an unrelated team by MMR-tiebreak luck.
3. The remaining teams get captains chosen normally (whitelisted first,
   highest MMR fallback) from whoever's left.
4. Everyone still unassigned is sorted by MMR descending and assigned one
   at a time, each going to whichever team (with room left) CURRENTLY has
   the lowest total MMR - a greedy least-loaded approach that re-checks the
   real situation before every pick, rather than committing to a fixed
   snake pattern in advance. This self-corrects for uneven captain MMR or
   unlucky runs of similar players, and produces a measurably tighter
   balance than a rigid snake order, especially with small team sizes.
5. Nobody starts on the Bench. When the players don't split evenly (a
   Force Start with 14 in League, 7 in Rivals...), the leftover players are
   seated too, one per team, so teams differ by at most one player
   (14 in League = 4, 4, 3, 3). The Bench is only ever used if every team
   is already at the mode's hard cap, which the queue caps don't allow.
"""

import random
import config


def _cluster_whitelist(pool: list, teams: list, flag_key: str, initial_team_size: int):
    """Builds dedicated team(s) for whoever in `pool` has flag_key set,
    filling one team fully before starting a second rather than scattering
    them - the same "must be together" guarantee for any whitelist flag.
    Mutates `pool` (removing whoever gets clustered) and appends any newly
    built teams onto `teams` in place. Returns nothing; both lists are
    modified directly since the caller needs the updated pool immediately
    for the next step."""
    flagged = [p for p in pool if p.get(flag_key)]
    if not flagged:
        return
    flagged.sort(key=lambda p: -p["mmr"])
    for p in flagged:
        pool.remove(p)

    chunks = [flagged[:initial_team_size], flagged[initial_team_size:initial_team_size * 2]]
    overflow = flagged[initial_team_size * 2:]

    for chunk in chunks:
        if not chunk:
            continue
        chunk_whitelisted = sorted([p for p in chunk if p["is_captain"]], key=lambda p: -p["mmr"])
        captain = chunk_whitelisted[0] if chunk_whitelisted else min(chunk, key=_stand_in_order)
        members = [captain] + [p for p in chunk if p is not captain]
        teams.append({"captain": captain, "members": members, "bench": []})

    # more flagged players than 2 teams can hold between them: the rest go
    # back into the pool and are drafted onto the other teams (nobody starts
    # on the Bench)
    pool.extend(overflow)


def _stand_in_order(p):
    """Who captains a team when no listed captain is left for it: highest
    MMR first, but admins who aren't on the captain list go last (Founder,
    17 Dec 2026) - they run the session from the admin log and shouldn't be
    handed a team just for their rating. They're only picked when nobody
    else is left."""
    return (bool(p.get("is_admin")), -p["mmr"])


def build_teams(queued_players: list, num_teams: int, initial_team_size: int = None, teammate_counts: dict = None,
                max_team_size: int = None):
    """
    queued_players: list of dicts {discord_id, display_name, mmr, is_captain, is_na, is_girl, is_admin?}
    initial_team_size: how many starters to seat per team right now (defaults
        to config.STARTING_TEAM_SIZE). Force-started sessions pass a smaller number
        (e.g. 4 for a 16-player league force start) - the team VOICE
        CHANNELS are still created at the mode's full team cap so
        later subs from the bench can fill the remaining seats. When the
        players don't divide evenly, the leftovers are seated one per team
        on top of this number rather than benched.
    max_team_size: the mode's hard cap per team. Leftover players are never
        seated past it (None = no limit). Only when every team is at this
        cap does anyone start on the Bench.
    teammate_counts: optional {frozenset({discord_id_a, discord_id_b}): count}
        - how many times each pair has been teammates in a real recorded
        match (see database.get_teammate_pair_counts). When given, a
        player who's already been on the SAME captain's team 3+ times
        skips that captain's team in favor of another one with room, so
        e.g. a captain doesn't keep getting handed the same strong
        teammate over and over. Defaults to {} (no anti-stacking applied)
        if not given, so existing callers keep working unchanged.
    Returns: list of team dicts:
        {captain_id, members: [discord_id...], bench: [discord_id...]}
    """
    if initial_team_size is None:
        initial_team_size = config.STARTING_TEAM_SIZE
    teammate_counts = teammate_counts or {}
    pool = list(queued_players)
    teams = []

    _cluster_whitelist(pool, teams, "is_na", initial_team_size)
    _cluster_whitelist(pool, teams, "is_girl", initial_team_size)

    remaining_teams_needed = num_teams - len(teams)

    # A listed captain in the queue is never passed over (Founder, 13 Dec 2026):
    # if more listed captains are queued than the other teams need, the spare
    # ones captain any NA/girl team that has no listed captain of its own. The
    # lowest-rated player of that group goes back into the pool to make room.
    # (With fewer listed captains than teams, every one of them still captains
    # a team, so a non-listed captain only ever exists when none are spare.)
    for team in teams:
        spare = sorted([p for p in pool if p["is_captain"]], key=lambda p: -p["mmr"])
        if not spare or len(spare) <= max(0, remaining_teams_needed) or team["captain"]["is_captain"]:
            continue
        new_captain = spare[0]
        pool.remove(new_captain)
        others = team["members"][1:]  # members[0] is the old captain, who stays on the team
        if others:
            dropped = min(others, key=lambda p: p["mmr"])
            team["members"].remove(dropped)
            pool.append(dropped)
        else:
            team["members"].remove(team["captain"])
            pool.append(team["captain"])
        team["captain"] = new_captain
        team["members"].insert(0, new_captain)

    # --- choose captains for the remaining teams -------------------------
    whitelisted = sorted([p for p in pool if p["is_captain"]], key=lambda p: -p["mmr"])
    chosen_captains = whitelisted[:remaining_teams_needed]

    if len(chosen_captains) < remaining_teams_needed:
        remaining_pool = [p for p in pool if p not in chosen_captains]
        remaining_pool.sort(key=_stand_in_order)
        chosen_captains += remaining_pool[: remaining_teams_needed - len(chosen_captains)]

    for c in chosen_captains:
        pool.remove(c)
    for c in chosen_captains:
        teams.append({"captain": c, "members": [c], "bench": []})

    # --- distribute everyone else, greedily balancing by MMR ---------------
    # Instead of a fixed snake pattern committing to a pick order in
    # advance, re-check the ACTUAL current situation before every single
    # assignment: each remaining player (highest MMR first) goes to
    # whichever team with room still has the LOWEST total MMR right now.
    # This self-corrects as it goes - if one team ends up with an unlucky
    # captain or a run of strong players, it naturally gets prioritized for
    # the next weaker player too - producing a measurably tighter spread
    # than a rigid snake order, especially with small team sizes where a
    # fixed pattern has little room to average out.
    #
    # Anti-stacking: before settling on the least-loaded team, skip past
    # any team whose CAPTAIN has already had this exact player as a
    # teammate 3+ times before, as long as another team with room is
    # available instead - so a captain doesn't keep getting handed the
    # same strong (or any) teammate session after session. If every
    # eligible team has that conflict (rare), the least-loaded one is used
    # anyway rather than breaking the draft over an unavoidable case.
    pool.sort(key=lambda p: -p["mmr"])

    for player in pool:
        # Every team fills to initial_team_size first. Once they all have,
        # the leftover players (an uneven Force Start) are seated one more per
        # team, so sizes never differ by more than one and nobody is benched.
        seat_limit = max(initial_team_size, min(len(t["members"]) for t in teams) + 1)
        if max_team_size is not None:
            seat_limit = min(seat_limit, max_team_size)
        eligible = [t for t in teams if len(t["members"]) < seat_limit]
        if not eligible:
            teams[0]["bench"].append(player)  # every team is at the hard cap - safety net, shouldn't normally happen
            continue
        eligible.sort(key=lambda t: sum(m["mmr"] for m in t["members"]))

        target_team = eligible[0]
        for candidate in eligible:
            pair = frozenset({player["discord_id"], candidate["captain"]["discord_id"]})
            if teammate_counts.get(pair, 0) >= 3:
                continue  # this captain has already had this player 3+ times - try another team first
            target_team = candidate
            break
        target_team["members"].append(player)

    return teams


def pick_random_club_names(available_clubs: list, num_teams: int):
    """Randomly assign distinct club names to each team, if enough exist."""
    pool = list(available_clubs)
    random.shuffle(pool)
    if len(pool) >= num_teams:
        return pool[:num_teams]
    # Not enough stored clubs - pad with generic placeholders
    names = pool[:]
    while len(names) < num_teams:
        names.append(f"Team {len(names) + 1}")
    return names


def generate_round_robin(team_ids: list, double_round: bool = False):
    """
    Circle-method round robin: every team plays every other team exactly
    once. For 2 teams -> 1 round of 1 match. For 4 teams -> 3 rounds of 2
    concurrent matches each (every team plays 3 games total), matching the
    "each team plays 3 times" league format.

    double_round=True repeats the whole fixture list as a second leg, so
    every team faces each opponent twice in total instead of once - used
    for Rivals, where a single match wouldn't otherwise give a real
    "best of two" session between the two teams.

    Returns: list of rounds, each a list of (team_a_id, team_b_id) tuples.
    """
    teams = list(team_ids)
    bye = None
    if len(teams) % 2 == 1:
        teams.append(bye)

    n = len(teams)
    rounds = []
    for _ in range(n - 1):
        pairs = []
        for i in range(n // 2):
            a, b = teams[i], teams[n - 1 - i]
            if a is not None and b is not None:
                pairs.append((a, b))
        rounds.append(pairs)
        teams.insert(1, teams.pop())

    if double_round:
        rounds = rounds + [list(pairs) for pairs in rounds]

    return rounds
