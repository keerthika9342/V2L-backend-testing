"""Builds a realistic, rules-correct ball-by-ball scorecard for a seeded match, so the seeded matches carry real
batting / bowling figures (used by the Best Players lists, Team History and the match scorecard screens).

The innings are generated BALL BY BALL with the same event vocabulary as the live scorer (0,1,2,3,4,6, wide,
no ball, bye, leg bye, wicket), strike rotates exactly like ``cricket._replay_positions``, a bowler never bowls two
overs in a row, and totals are exact.  Everything is stored through ``cricket.reconcile_innings`` /
``compute_innings_stats`` so the result is indistinguishable from a match scored live.
"""
import math
import random

from . import cricket

BATTING_LADDER = [0, 1, 2, 3, 4, 6]
BASE_WEIGHTS = {0: 0.30, 1: 0.32, 2: 0.08, 3: 0.02, 4: 0.18, 6: 0.10}
WICKET_TYPES = [('Bowled', 0.30), ('Caught', 0.40), ('LBW', 0.10), ('Stumped', 0.05), ('Run Out', 0.15)]


def _weighted(rng, pairs):
    total = sum(w for _, w in pairs)
    x = rng.random() * total
    for item, w in pairs:
        x -= w
        if x <= 0:
            return item
    return pairs[-1][0]


def _bat_runs(rng, count, total):
    """`count` batting outcomes (0,1,2,3,4,6) that add up to exactly `total`."""
    if count == 0:
        if total:
            raise ValueError('no scoring balls left for the remaining runs')
        return []
    mean = total / count
    lo, hi = -4.0, 4.0
    for _ in range(30):                                     # tilt the weights until the expected run per ball ~ mean
        k = (lo + hi) / 2
        w = {v: BASE_WEIGHTS[v] * math.exp(k * v) for v in BATTING_LADDER}
        exp = sum(v * x for v, x in w.items()) / sum(w.values())
        lo, hi = (k, hi) if exp < mean else (lo, k)
    weights = [(v, BASE_WEIGHTS[v] * math.exp(((lo + hi) / 2) * v)) for v in BATTING_LADDER]
    values = [_weighted(rng, weights) for _ in range(count)]
    diff = total - sum(values)
    guard = 0
    while diff != 0:
        guard += 1
        if guard > 5000:
            raise ValueError('could not fit the runs')
        if diff > 0:
            options = [i for i, v in enumerate(values) if v in (0, 1, 2, 3) or (v == 4 and diff >= 2)]
            if not options:
                raise ValueError('too many runs for the balls available')
            i = rng.choice(options)
            step = 2 if values[i] == 4 else 1
            values[i] += step
            diff -= step
        else:
            options = [i for i, v in enumerate(values) if v in (1, 2, 3, 4) or (v == 6 and diff <= -2)]
            i = rng.choice(options)
            step = 2 if values[i] == 6 else 1
            values[i] -= step
            diff += step
    return values


def _innings(rng, *, batting_team, bowling_team, batters, bowlers, total, finish_runs=None, full_overs=10):
    """One complete innings.  `batters`/`bowlers` are lists of ``(member_id, name)``.
    `finish_runs`: a chase that is won on the last ball, by a delivery worth that many runs."""
    max_balls = full_overs * cricket.BALLS_PER_OVER
    wides, noballs = rng.randint(1, 6), rng.randint(0, 2)
    byes, legbyes = rng.randint(0, 3), rng.randint(0, 2)
    extras = wides + noballs + byes + legbyes
    bat_total = total - extras - (finish_runs or 0)

    def fewest_balls(inner_wickets, tail):                 # at most ~3.2 runs a ball keeps the scoring believable
        return math.ceil(bat_total / 3.2) + byes + legbyes + inner_wickets + (1 if tail else 0)

    all_out = False
    if finish_runs is None:
        all_out = rng.random() < 0.28 and fewest_balls(9, True) <= max_balls - 1
        if all_out:
            inner, tail = 9, 'w'
            balls = rng.randint(max(30, fewest_balls(9, True)), max_balls - 1)
        else:
            inner, tail, balls = rng.randint(2, 9), None, max_balls
    else:
        inner, tail = rng.randint(1, 6), str(finish_runs)
        balls = max(fewest_balls(inner, True), min(max_balls, max(18, round(total / rng.uniform(1.3, 2.2)))))
    if balls > max_balls or balls < fewest_balls(inner, bool(tail)):
        raise ValueError(f'{total} runs do not fit in {full_overs} overs')
    scoring = balls - byes - legbyes - inner - (1 if tail else 0)
    runs = _bat_runs(rng, scoring, bat_total)

    legal = [str(v) for v in runs] + ['b'] * byes + ['lb'] * legbyes + ['w'] * inner
    rng.shuffle(legal)
    if tail:
        legal.append(tail)                                  # the winning hit, or the 10th wicket that ends the innings
    # illegal deliveries (wides / no balls) sit before random legal ones
    sequence = []
    extras_left = ['wd'] * wides + ['nb'] * noballs
    positions = sorted(rng.sample(range(len(legal)), min(len(extras_left), len(legal))))
    for i, ev in enumerate(legal):
        while extras_left and positions and positions[0] == i:
            sequence.append(extras_left.pop())
            positions.pop(0)
        sequence.append(ev)

    # ---- walk the deliveries: who faced, who bowled, who was out --------------------------------
    order = list(batters)
    striker, non_striker = order[0], order[1]
    next_in = 2
    pool = list(bowlers)
    rng.shuffle(pool)
    legal_count = 0
    history = []
    for ev in sequence:
        over = legal_count // cricket.BALLS_PER_OVER
        bowler = pool[over % len(pool)]
        if ev == 'w':
            kind = _weighted(rng, WICKET_TYPES)
            out = striker
            if kind == 'Run Out' and rng.random() < 0.4:
                out = non_striker
            incoming = order[next_in] if next_in < len(order) and (len([h for h in history if h['wicket']]) < 9) else None
            ball = cricket.build_ball('w', batsman=striker[1], bowler=bowler[1], out_batsman=out[1], wicket_type=kind,
                                      new_batsman=incoming[1] if incoming else None, batsman_id=striker[0],
                                      bowler_id=bowler[0], out_batsman_id=out[0],
                                      new_batsman_id=incoming[0] if incoming else None)
            if incoming:
                next_in += 1
                if out == non_striker:
                    non_striker = incoming
                else:
                    striker = incoming
        else:
            ball = cricket.build_ball(ev, batsman=striker[1], bowler=bowler[1], batsman_id=striker[0], bowler_id=bowler[0])
            if ev in ('1', '3', 'b', 'lb'):
                striker, non_striker = non_striker, striker
        history.append(ball)
        if ball['legal']:
            legal_count += 1
            if legal_count % cricket.BALLS_PER_OVER == 0:
                striker, non_striker = non_striker, striker

    opening_bowler = pool[0]
    innings = {
        'batting_team': batting_team, 'bowling_team': bowling_team,
        'opening_striker_id': batters[0][0], 'opening_striker': batters[0][1],
        'opening_non_striker_id': batters[1][0], 'opening_non_striker': batters[1][1],
        'opening_bowler_id': opening_bowler[0], 'opening_bowler': opening_bowler[1],
        'striker_id': batters[0][0], 'striker': batters[0][1],
        'non_striker_id': batters[1][0], 'non_striker': batters[1][1],
        'bowler_id': opening_bowler[0], 'bowler': opening_bowler[1],
        'previous_bowler_id': None, 'previous_bowler': None, 'awaiting_bowler': False, 'completed': False,
        'history': history,
    }
    cricket.reconcile_innings(innings)
    innings['completed'] = True
    innings['awaiting_bowler'] = False
    got = cricket.compute_innings_stats(innings)['runs']
    if got != total:
        raise ValueError(f'generated {got} runs, wanted {total}')
    return innings


def build_scorecard(*, first, second, first_total, second_total, rosters, rng, level_label, overs=10):
    """`first`/`second`: team ids in batting order.  `rosters[team_id]` -> {'batters': [...], 'bowlers': [...]}.
    The chase side wins when ``second_total > first_total`` (its innings then ends on the winning delivery)."""
    first_innings = _innings(rng, batting_team=first, bowling_team=second, batters=rosters[first]['batters'],
                             bowlers=rosters[second]['bowlers'], total=first_total, full_overs=overs)
    target = first_total + 1
    chase_win = second_total >= target
    finish = None
    if chase_win:
        k = second_total - target                              # runs beyond the target scored on the winning ball
        finish = next(v for v in (1, 2, 3, 4, 6) if v >= k + 1)
        second_total = target + (finish - 1)
    second_innings = _innings(rng, batting_team=second, bowling_team=first, batters=rosters[second]['batters'],
                              bowlers=rosters[first]['bowlers'], total=second_total, finish_runs=finish, full_overs=overs) \
        if chase_win else _innings(rng, batting_team=second, bowling_team=first, batters=rosters[second]['batters'],
                                   bowlers=rosters[first]['bowlers'], total=second_total, full_overs=overs)
    # Seed a coherent toss: whoever bats first either won the toss and chose to bat, or lost it and was put in.
    toss_winner = rng.choice([first, second])
    toss = {'winner_team': toss_winner, 'decision': cricket.TOSS_BAT if toss_winner == first else cricket.TOSS_BOWL,
            'batting_first_team': first}
    return {'toss': toss, 'current_innings': 2, 'target': target, 'winner_team': None, 'result_text': None, 'max_overs': overs,
            'tournament_level': level_label, 'innings': {'1': first_innings, '2': second_innings}}
