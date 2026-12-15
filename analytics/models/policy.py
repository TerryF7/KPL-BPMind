"""只从参考期学习的逐轮对手模型。历史分路仅用于模拟可行性，不改变游戏规则。"""

from dataclasses import dataclass
from functools import lru_cache

import numpy as np

from kpl_core.rules import blocked_by_pick

from .choice import OTHER, PASS, Choice
from .roles import LANES
from .strength import training_window


@dataclass(frozen=True, slots=True)
class Move:
    side: int
    kind: str
    slots: int

    @property
    def subject(self):
        return self.side if self.kind == "pick" else 1-self.side

    @property
    def label(self):
        return "double" if self.slots == 2 else self.kind


@dataclass(frozen=True)
class Board:
    """同局只带已经发生的禁选。spent 为两支队伍在前局已消耗的英雄集合。"""
    spent: tuple[frozenset[str], frozenset[str]]
    picks: tuple[tuple[str, ...], tuple[str, ...]] = ((), ())
    occupied: frozenset[str] = frozenset()
    rounds: int = 0

    def blocked(self, move):
        return self.occupied | self.spent[move.subject]

    def push(self, move, actions):
        if len(actions) != move.slots and not (move.kind == "ban" and not actions):
            raise ValueError("轮次名额数异常")
        occupied = set(self.occupied)
        picks = list(self.picks)
        for h in sorted(actions):
            if not h or h in occupied:
                raise ValueError("本局已占用英雄或形态")
            if move.kind == "pick":
                if h in self.spent[move.side]:
                    raise ValueError("本队前局已消耗")
                occupied.update(blocked_by_pick(h))
                picks[move.side] += (h,)
            else:
                # 实际空禁或禁用对面已消耗英雄时，可用池不作为硬性 Ban 规则。
                occupied.add(h)
        return Board(self.spent, tuple(picks), frozenset(occupied), self.rounds+1)


@lru_cache(maxsize=1)
def lanes():
    """状态保存所有可实现的分路占用掩码。双选逐个加入时保留摇摆空间。"""
    states, ids = [(0,)], {(0,): 0}
    transitions, free = [], []
    for used in states:
        free.append(int(np.bitwise_or.reduce([31 ^ x for x in used])))
        row = []
        for mask in range(32):
            after = tuple(sorted({u | bit for u in used for bit in (1, 2, 4, 8, 16)
                                  if mask & bit and not u & bit}))
            if after and after not in ids:
                ids[after] = len(states)
                states.append(after)
            row.append(ids.get(after, -1))
        transitions.append(row)
    return np.array(transitions, np.int16), np.array(free)


class Policy:
    """参考期确定英雄池、手序和条件频率。绝不从目标局补缺失的候选或轮次。"""

    def __init__(self, reference, cutoff, bans):
        games = training_window(reference, cutoff)
        same = [g for g in games if g.pool_known and len(g.turns) == bans+7]
        if not same:
            raise ValueError("参考期没有相同手序的可回放比赛")

        def schedule(game):
            return tuple(Move(t.side, t.kind, len(t.heroes) if t.kind == "pick" else 1)
                         for t in game.turns)

        self.moves = schedule(same[0])
        if any(schedule(g) != self.moves for g in same):
            raise ValueError("同一手序下轮次冲突")
        choice = Choice(same)
        self.pool = tuple(h for h in choice.index if h not in (OTHER, PASS))
        self.ids = {h: i for i, h in enumerate(self.pool)}
        n = len(self.pool)
        self.forms = {i: [self.ids[k] for k in blocked_by_pick(h) if k in self.ids]
                      for h, i in self.ids.items() if len(blocked_by_pick(h)) > 1}
        support = np.zeros(n, dtype=np.int16)
        for game in same:
            for s in game.teams:
                for a in s.lineup:
                    if a.lane in LANES:
                        support[self.ids[a.hero]] |= 1 << LANES.index(a.lane)
        self.support = support
        self.next, self.free = lanes()
        open_bits = np.arange(32)[:, None]
        vacant = (open_bits & (1 << np.arange(5))) != 0
        lane = vacant @ choice.roles.lane[:n].T
        self.base = []
        for i, move in enumerate(self.moves, 1):
            raw = choice.frequencies[bans, i].by_turn[:n]
            # 没有出场分路记录的英雄可作 Ban。模拟 Pick 限至少在参考期出场一次。
            allowed = (support & open_bits) != 0 if move.kind == "pick" else True
            self.base.append(np.asarray(raw * lane * allowed, dtype=np.float32))
        # 每次新增一个已选英雄时乘一次，固定尺度控制多名队友的累计作用。
        self.same = np.exp(.30 * choice.ally[:n, :n]).astype(np.float32)
        self.versus = np.exp(.15 * choice.opponent[:n, :n]).astype(np.float32)

    def table(self, board, context=True):
        return Paths(self, board, context)


class Paths:
    """按行并行模拟，一条路径的一次抽样只使用本行已知选择。"""

    def __init__(self, policy, board, context):
        self.model = policy
        n = len(policy.pool)
        self.available = np.ones((2, 1, n), dtype=bool)
        self.weight = np.ones((2, 1, n), dtype=np.float32) if context else None
        self.state = np.zeros((2, 1), dtype=np.int16)
        self.relaxed = False
        for side, chosen in enumerate(board.picks):
            for h in sorted(chosen):
                col = policy.ids.get(h)
                mask = int(policy.support[col]) if col is not None else 0
                current = self.state[side, 0]
                new = policy.next[current, mask]
                if new == -1:
                    # 前缀真实选择超出历史分路支持。仅对这一名已揭示英雄放宽，显式记录。
                    self.relaxed = True
                    new = policy.next[current, 31]
                if new == -1:
                    raise ValueError("已选英雄超过五名")
                self.state[side, 0] = new
                if self.weight is not None and col is not None:
                    self.weight[side, 0] *= policy.same[col]
                    self.weight[1-side, 0] *= policy.versus[col]
            taken = board.occupied | board.spent[side]
            self.available[side, 0, [policy.ids[h] for h in taken if h in policy.ids]] = False

    def expand(self, n):
        self.available = self.available.repeat(n, axis=1)
        self.state = self.state.repeat(n, axis=1)
        if self.weight is not None:
            self.weight = self.weight.repeat(n, axis=1)

    def weights(self, r):
        subject = self.model.moves[r].subject
        free = self.model.free[self.state[subject]]
        prob = self.model.base[r][free] * self.available[subject]
        if self.weight is not None:
            prob *= self.weight[subject]
        return prob

    def play(self, move, actions):
        row = np.arange(len(actions))
        self.available[:, row, actions] = False
        if move.kind == "ban":
            return
        model, side = self.model, move.side
        for col, forms in model.forms.items():
            mask = actions == col
            if mask.any():
                self.available[:, row[mask, None], forms] = False
        self.state[side] = model.next[self.state[side], model.support[actions]]
        if self.weight is not None:
            self.weight[side] *= model.same[actions]
            self.weight[1-side] *= model.versus[actions]


@dataclass
class Distribution:
    probabilities: np.ndarray
    relaxed: bool

    def top(self, n):
        p = self.probabilities
        flat = p.ravel()
        if n < len(flat):
            threshold = np.partition(flat, -n)[-n]
            order = np.flatnonzero((flat >= threshold) & (flat > 0))
        else:
            order = np.flatnonzero(flat > 0)
        top = order[np.argsort(-flat[order], kind="stable")[:n]]
        return [tuple(map(int, np.unravel_index(i, p.shape))) for i in top]


def choices(policy, board, context=True, *, single=False):
    """双选概率精确合并两种次序，不把第二人当作一个独立的单选。"""
    paths = policy.table(board, context)
    r = board.rounds
    p = paths.weights(r)[0].astype(float)
    if p.sum():
        p /= p.sum()
    if policy.moves[r].slots == 2 and not single:
        valid = np.flatnonzero(p)
        paths.expand(len(valid))
        paths.play(policy.moves[r], valid)
        q = paths.weights(r).astype(float)
        denom = q.sum(axis=1, keepdims=True)
        both = np.zeros((len(p), len(p)))
        both[valid] = p[valid, None] * np.divide(q, denom, out=np.zeros_like(q), where=denom>0)
        p = np.triu(both + both.T, 1)
    return Distribution(p, paths.relaxed)
