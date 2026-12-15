"""三种时间外检验。普通局为共同胜负样本，全局池不明时不检验逐轮概率。"""

from dataclasses import dataclass
from datetime import date, timedelta

from analytics.events import Game, events

from .audit import verify_evidence
from .cohorts import FINALS, cohorts
from .records import verify_public


def evaluation_events(db):
    """覆盖发布库全部赛季，按比赛时间而非赛事编号截取可用历史。"""
    return list(events(db))


@dataclass(frozen=True)
class Window:
    protocol: str
    split: str
    reference: tuple[Game, ...]
    target: tuple[Game, ...]

    def __post_init__(self):
        if not self.reference or not self.target:
            raise ValueError("空时间窗")
        if any(g.blind or not g.timed for g in self.reference + self.target):
            raise ValueError("胜负验证只使用完赛时间可信的普通局")
        if max(g.end[:10] for g in self.reference) >= min(g.day for g in self.target):
            raise ValueError("参考集必须在第一个目标比赛日前完赛")
        if {g.match for g in self.reference} & {g.match for g in self.target}:
            raise ValueError("不能拆分同一系列赛")
        if len({g.league for g in self.target}) > 1:
            raise ValueError("同一目标窗不能跨赛事")

    @property
    def league(self):
        return self.target[0].league

    @property
    def key(self):
        return "/".join((self.protocol, self.league, min(g.day for g in self.target)))

    def manifest(self):
        start = min(g.day for g in self.target)
        end = max(g.end for g in self.reference)
        return dict(window=self.key, protocol=self.protocol, split=self.split, league=self.league,
                    reference_start=min(g.day for g in self.reference), reference_end=end,
                    target_start=start, target_end=max(g.end for g in self.target),
                    gap_days=(date.fromisoformat(start) - date.fromisoformat(end[:10])).days,
                    reference_matches=len({g.match for g in self.reference}), reference=len(self.reference),
                    target_matches=len({g.match for g in self.target}), target=len(self.target),
                    choice_target=sum(g.pool_known for g in self.target),
                    reference_ids=[g.id for g in self.reference], target_ids=[g.id for g in self.target])


def _regular(event):
    return tuple(g for g in event.drafts if g.timed)


def _split(event):
    if event.id == FINALS:
        return "finals"
    return "development" if event.year <= 2024 else "replication"


def transfer(events):
    """以完整的前一届收录赛事为参考，当前整届冻结。"""
    for previous, current in zip(events, events[1:]):
        reference, target = _regular(previous), _regular(current)
        # 2019 春季赛决赛晚于世冠选拔赛开赛，整届迁移不能借用未来赛果。
        if reference and target and max(g.end[:10] for g in reference) < min(g.day for g in target):
            yield Window("transfer", _split(current), reference, target)


def recent(events):
    """同赛事内用此前最多 21 天预测随后 7 天。一个目标系列赛仅出现一次。"""
    for event in events:
        games = _regular(event)
        if not games:
            continue
        day = date.fromisoformat(games[0].day) + timedelta(days=7)
        last = date.fromisoformat(games[-1].day)
        while day <= last:
            start = (day - timedelta(days=21)).isoformat()
            next_week = day + timedelta(days=7)
            reference = tuple(g for g in games if start <= g.day and g.end[:10] < day.isoformat())
            target = tuple(g for g in games if day.isoformat() <= g.day < next_week.isoformat())
            if target and len({g.match for g in reference}) >= 3:
                yield Window("recent", _split(event), reference, target)
            day = next_week


def frozen(db, events):
    """已核对赛程和战报时间的 2026 近邻窗口。"""
    lookup = {g.id: g for e in events for g in e.games}
    batches = cohorts(db) + cohorts(db, "replication")
    verify_evidence(db, batches)
    for b in batches:
        verify_public(db, b)
        yield Window("frozen", b.split, tuple(lookup[g.id] for g in b.reference),
                     tuple(lookup[g.id] for g in b.target))


def calendar(db, events):
    windows = [*transfer(events), *recent(events), *frozen(db, events)]
    seen = set()
    for window in windows:
        keys = {(window.protocol, g.match) for g in window.target}
        if keys & seen:
            raise ValueError("同一方案重复计入目标系列赛")
        seen.update(keys)
    return windows
