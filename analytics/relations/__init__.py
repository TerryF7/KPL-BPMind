"""分开给出同边搭配、对方出现后的选择和阵容胜负。"""

from collections import Counter, defaultdict
from itertools import combinations, product

from ..facts import Record, rate


def conditional(turns):
    """在同届、同轮、同侧和同一候选可选的条件下比较。保留零命中。"""
    for window in turns:
        pos = window.turn
        if pos.kind != "pick":
            continue
        for context, (available, chosen) in window.context.items():
            for i, j in zip(*available.nonzero()):
                n, k = int(available[i, j]), int(chosen[i, j])
                m, base = int(window.available[j]) - n, int(window.chosen[j]) - k
                yield dict(
                    ban_slots=pos.ban_slots, turn=pos.number, camp=pos.side + 1, context=context,
                    trigger=window.heroes[i], hero=window.heroes[j],
                    chosen=k, available=n, rate=k/n, other_chosen=base, other_available=m,
                    other_rate=rate(base, m), diff=(k/n - base/m) if m else None,
                )


def pairs(event):
    allies, opponents = defaultdict(Record), defaultdict(Record)
    uses, joint, later, later_wins = Counter(), Counter(), Counter(), Counter()
    drafts = event.drafts
    for game in drafts:
        picked = {h: t.number for t in game.turns if t.kind == "pick" for h in t.heroes}
        for i, team in enumerate(game.teams):
            uses.update(team.picks)
            for a, b in combinations(team.picks, 2):
                allies[a, b].add(game, i)
                joint[a, b] += picked[a] == picked[b]
            for a, b in product(team.picks, game.teams[1 - i].picks):
                opponents[a, b].add(game, i)
                if picked[a] > picked[b]:
                    later[a, b] += 1
                    later_wins[a, b] += i == game.winner
    same = [
        dict(hero=a, partner=b, **rec.result(), simultaneous=joint[a, b],
             p_partner_given_hero=rec.games / uses[a], p_hero_given_partner=rec.games / uses[b],
             lift=2 * len(drafts) * rec.games / (uses[a] * uses[b]))
        for (a, b), rec in sorted(allies.items())
    ]
    versus = [
        dict(hero=a, opponent=b, **rec.result(), picked_later=later[a, b],
             later_wins=later_wins[a, b], later_win_rate=rate(later_wins[a, b], later[a, b]))
        for (a, b), rec in sorted(opponents.items())
    ]
    return same, versus
