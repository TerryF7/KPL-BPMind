"""本地模拟器的普通局预测。只使用锁定的历史模型，不依赖离线评估目录。"""

from contextlib import closing
from dataclasses import dataclass, replace
from datetime import date, timedelta
from functools import lru_cache
from threading import Lock

from scipy.special import expit

from kpl_core.dataset import connect
from kpl_core.rules import CURRENT_BANS, TURNS, WINDOWS, blocked_by_pick
from ..events import events
from .calibration import Calibration
from .draft_signal import Book
from .policy import Board, Move, Policy, choices
from .rollout import Rollout, seed_for
from .strength import PLAYERS, Fixture, Strength

# v0.3.0 Phase 11, history/mix. 6,695 development games from 2019 through 2025-01-11.
CALIBRATION = Calibration(0.009614583347264559, 1.1015062497937627, {
    "priority": 0.9192899334664458, "broad": 0.8583089180582039, "hero": 0.0,
})
_fit_lock = Lock()


def team_fixture(strength, season, teams):
    """工作台未输入首发，双方都能匹配时才计入战队实力。"""
    paired = all(t and ("team", t) in strength.index for t in teams)
    return Fixture(season, teams if paired else (None, None), ((), ()), (None, None))


@dataclass(frozen=True)
class LiveModel:
    last_day: date
    strength: Strength
    rollout: Rollout

    def predict(self, history, teams, spent):
        fixture = team_fixture(self.strength, str(self.last_day.year), teams)
        paired = all(fixture.teams)
        prior = float(CALIBRATION.pre(self.strength.project([fixture]).probability)[0])
        board = Board(tuple(frozenset(k for h in side for k in blocked_by_pick(h)) for side in spent))
        partial = False
        for i, window in enumerate(WINDOWS):
            actions = history[window[0]-1:window[-1]]
            if not actions:
                break
            move = self.rollout.policy.moves[i]
            partial = len(actions) < move.slots
            board = board.push(replace(move, slots=len(actions)), actions)
            if partial:
                # The first hero of a double pick is public. Only simulate the second slot.
                board = replace(board, rounds=i)
                break

        logit = self.rollout.prefix(prior, board)
        if board.rounds == len(WINDOWS):
            probability = float(expit(logit))
            stage = "已锁阵"
        else:
            dist = choices(self.rollout.policy, board, single=partial)
            seed = seed_for(self.last_day.isoformat(), ",".join(history), board.rounds)
            result = self.rollout.simulate(prior, board, seed, samples=512, distribution=dist)
            if result.supported:
                probability = float(result.blue[0].mean())
                stage = "末手枚举" if result.exact else f"模拟后续禁选 {result.blue.shape[1]} 次"
                if dist.relaxed:
                    stage += "（部分分路放宽）"
            else:
                probability = float(expit(logit))
                stage = "后续模拟样本不足，仅计已选英雄"
        baseline = "计入双方战队实力，未指定首发" if paired else "未匹配双方战队，仅用阵营基准和英雄信息"
        unknown = any(h not in self.rollout.effects for side in board.picks for h in side)
        note = "。未见英雄按中性处理" if unknown else ""
        return probability, f"{stage}。{baseline}{note}。历史普通局截至 {self.last_day}，仅供参考。"


def _history(today: date):
    """按实际完赛日期找最近一年，跨年杯赛归属的赛季不影响截断。"""
    with closing(connect()) as db:
        leagues = db.execute("""SELECT league_id, max(m.end_time)
            FROM matches m
            WHERE m.end_time > m.start_time AND m.end_time < ?
            GROUP BY league_id ORDER BY max(m.end_time) DESC""", (today.isoformat(),))
        games = []
        start = ""
        for league, end in leagues:
            if end[:10] < start:
                break
            event, = events(db, league)
            games.extend(g for g in event.drafts if g.timed and g.end[:10] < today.isoformat())
            if games:
                latest = date.fromisoformat(max(g.end[:10] for g in games))
                start = (latest - timedelta(days=364)).isoformat()
    if not games:
        raise ValueError("没有已完赛普通局")
    last = max(games, key=lambda g: g.end)
    last_day = date.fromisoformat(last.end[:10])
    cutoff = last_day + timedelta(days=1)
    history = sorted((g for g in games if g.day >= start), key=lambda g: g.start)
    return history, last, cutoff


@lru_cache(maxsize=1)
def _fit(today: date):
    history, last, cutoff = _history(today)
    last_day = date.fromisoformat(last.end[:10])
    recent = [g for g in history if g.league == last.league and g.day >= (cutoff - timedelta(days=21)).isoformat()]
    policy = Policy(recent, cutoff, CURRENT_BANS)
    expected = tuple(Move(TURNS[w[0]-1][0]-1, TURNS[w[0]-1][1], len(w)) for w in WINDOWS)
    if policy.moves != expected:
        raise ValueError("历史手序与当前赛制不匹配")
    strength = Strength.fit([g for g in history if any(s.known for s in g.teams)], cutoff, PLAYERS)
    book = Book.fit(history, cutoff, last.league)
    return LiveModel(last_day, strength, Rollout(policy, book, CALIBRATION))


def model_for(today: date):
    # lru_cache alone permits duplicate fits on concurrent cold requests.
    with _fit_lock:
        return _fit(today)
