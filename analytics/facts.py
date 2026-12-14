"""同一场系列赛内的小局和英雄出现次数分别计数。"""

from dataclasses import dataclass, field

from .events import Event


def rate(n, total):
    return n / total if total else None


@dataclass(slots=True)
class Record:
    games: int = 0
    wins: int = 0
    series: set = field(default_factory=set)
    teams: set = field(default_factory=set)

    def add(self, game, side):
        self.games += 1
        self.wins += game.winner == side
        self.series.add(game.match)
        self.teams.add(game.teams[side].id)

    def result(self, *, count_teams=True):
        result = dict(games=self.games, wins=self.wins, win_rate=rate(self.wins, self.games),
                      series=len(self.series))
        if count_teams:
            result["teams"] = len(self.teams)
        return result


def audit(event: Event):
    games = event.games
    sides = [s for g in games for s in g.teams]
    counts = [sum(s.kpl for s in g.teams) for g in games]
    return dict(
        name=event.name, year=event.year, start=games[0].day, end=max((g.end or g.start)[:10] for g in games),
        series=len({g.match for g in games}), games=len(games), regular=len(event.drafts),
        blind=sum(g.blind for g in games), slots18=sum(len(g.turns) == 15 for g in games),
        slots20=sum(len(g.turns) == 17 for g in games),
        empty_bans=sum(not t.heroes for g in games for t in g.turns if t.kind == "ban"),
        pool_known=sum(g.pool_known for g in games),
        reused=sum(not g.blind and any(s.spent.intersection(s.picks) for s in g.teams) for g in games),
        invalid_time_series=len({g.match for g in games if not g.timed}),
        version_known=sum(bool(g.version) for g in games),
        hero_count=len(event.heroes), entrants=len({s.id for s in sides}),
        kpl_teams=len({s.id for s in sides if s.kpl}),
        kpl_players=len({(s.id, p.name) for s in sides if s.kpl for p in s.lineup}),
        kpl_rosters=len({(s.id, s.roster) for s in sides if s.kpl}),
        kpl_vs_kpl=counts.count(2), kpl_vs_other=counts.count(1), other_vs_other=counts.count(0),
        later_kpl_sides=sum(s.kpl and not s.known for s in sides),
        grouped=sum(all(s.group for s in g.teams) for g in games),
    )
