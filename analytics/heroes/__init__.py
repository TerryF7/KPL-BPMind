"""英雄热度、分路、普通 BP 与巅峰对决分开统计。"""

from collections import Counter, defaultdict

from ..facts import Record, rate


def profiles(event, turns):
    normal, peak, by_lane = defaultdict(Record), defaultdict(Record), defaultdict(Record)
    bans, side_picks, opening = Counter(), Counter(), Counter()
    for g in event.games:
        for i, s in enumerate(g.teams):
            for p in s.lineup:
                (peak if g.blind else normal)[p.hero].add(g, i)
                if not g.blind:
                    side_picks[p.hero, i] += 1
                    by_lane[p.hero, p.lane].add(g, i)
        for turn in g.turns:
            for hero in turn.heroes:
                if turn.kind == "ban":
                    bans[hero] += 1
                elif turn.number == 5:
                    opening[hero] += 1
    regular = len(event.drafts)
    opportunities, first, available = Counter(), Counter(), Counter()
    by_turn = []
    for window in turns:
        t = window.turn
        for i, hero in enumerate(window.heroes):
            exposure, taken = int(window.available[i]), int(window.chosen[i])
            by_turn.append(dict(ban_slots=t.ban_slots, turn=t.number, camp=t.side + 1, kind=t.kind,
                                hero=hero, available=exposure, chosen=taken, rate=rate(taken, exposure)))
            if t.number == 5:
                first[hero] += taken
                available[hero] += exposure
            if t.kind == "pick":
                opportunities[hero] += exposure
    heroes = []
    for hero, name in event.heroes.items():
        rec, blind = normal[hero], peak[hero]
        heroes.append(dict(
            hero=hero, name=name, picks=rec.games, bans=bans[hero],
            pick_rate=rate(rec.games, regular), ban_rate=rate(bans[hero], regular),
            bp_rate=rate(rec.games + bans[hero], regular), wins=rec.wins,
            win_rate=rate(rec.wins, rec.games), series=len(rec.series), teams=len(rec.teams),
            blue_picks=side_picks[hero, 0], red_picks=side_picks[hero, 1],
            first_picks=opening[hero], eligible_first_picks=first[hero], available_first=available[hero],
            first_rate=rate(first[hero], available[hero]), available_turns=opportunities[hero],
            blind_picks=blind.games, blind_wins=blind.wins,
        ))
    lanes = [dict(hero=h, lane=lane, **rec.result()) for (h, lane), rec in sorted(by_lane.items())]
    return heroes, by_turn, lanes
