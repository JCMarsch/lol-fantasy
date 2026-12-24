"""Who plays whom, for any number of teams and weeks. Pure sums: nothing here touches the database."""


def round_robin(teams):
    """Every pair meets once. Returns a list of rounds, each a list of (team, team).

    With an odd number of teams, None joins in and whoever meets None has a bye.
    """
    circle = list(teams)
    if len(circle) % 2:
        circle.append(None)
    half = len(circle) // 2
    rounds = []
    for _ in range(len(circle) - 1):
        pairs = [(circle[i], circle[-1 - i]) for i in range(half)]       # first meets last, and so on inwards
        rounds.append([pair for pair in pairs if None not in pair])
        circle = [circle[0], circle[-1]] + circle[1:-1]                  # the first stays, the others move one place
    return rounds


def fixtures(teams, weeks):
    """[(week_no, home, away)]. The rounds repeat for as many weeks as there are."""
    rounds = round_robin(teams)
    out = []
    for i, week in enumerate(weeks):
        times_round, round_no = divmod(i, len(rounds))
        swap = (times_round + round_no) % 2 == 1                         # home and away change each time round
        for a, b in rounds[round_no]:
            out.append((week, b, a) if swap else (week, a, b))
    return out


# ── Playoffs ─────────────────────────────────────────────────────────────────

def bracket(seeds):
    """Knockout for 2 to 8 teams. `seeds` = the teams, best first. The top seeds get the byes.

    Returns every match of every round. Teams of later rounds are None until they are known:
        {id, round, home, away, home_seed, away_seed, next, side}
    `next` and `side` say where the winner goes. The final has next = None.
    """
    size = 2
    while size < len(seeds):
        size *= 2

    matches = _empty_bracket(size)
    order = _seed_order(size)
    for i, match in enumerate(matches[:size // 2]):                      # the first round comes first in the list
        _seat(match, "home", order[2 * i], seeds)
        _seat(match, "away", order[2 * i + 1], seeds)
    return _give_byes(matches)


def _seed_order(size):
    """[1, 8, 4, 5, 2, 7, 3, 6] for 8: the best two can only meet in the final."""
    order = [1]
    while len(order) < size:
        total = 2 * len(order) + 1
        order = [seed for s in order for seed in (s, total - s)]
    return order


def _empty_bracket(size):
    matches = []
    round_no, in_round, first_id = 1, size // 2, 0
    while in_round >= 1:
        for i in range(in_round):
            is_final = in_round == 1
            matches.append({
                "id": first_id + i, "round": round_no,
                "home": None, "away": None, "home_seed": None, "away_seed": None,
                "next": None if is_final else first_id + in_round + i // 2,
                "side": None if is_final else ("home" if i % 2 == 0 else "away"),
            })
        first_id += in_round
        round_no += 1
        in_round //= 2
    return matches


def _seat(match, side, seed, seeds):
    if seed <= len(seeds):
        match[side] = seeds[seed - 1]
        match[side + "_seed"] = seed


def _give_byes(matches):
    """A first round match with one team is no match: that team goes straight to round 2."""
    kept = []
    for match in matches:
        if match["round"] == 1 and (match["home"] is None or match["away"] is None):
            who = "home" if match["home"] is not None else "away"
            next_match, side = matches[match["next"]], match["side"]
            next_match[side] = match[who]
            next_match[side + "_seed"] = match[who + "_seed"]
        else:
            kept.append(match)
    return kept
