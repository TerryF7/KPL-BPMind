"""以共同随机数比较一轮合法干预，随后双方继续按参考期策略出招。"""

from dataclasses import dataclass
from hashlib import sha256

import numpy as np
from scipy.special import expit

from .policy import choices


def seed_for(window, game, turn):
    label = f"bp12/{window}/{game}/{turn}".encode()
    return int.from_bytes(sha256(label).digest()[:8], "big")


@dataclass
class Estimate:
    # 第 0 行为不干预的策略，后续行与 actions 对齐。每列共用相同的后续随机数。
    actions: tuple[tuple[str, ...], ...]
    blue: np.ndarray
    attempted: int
    exact: bool
    stress: dict[str, np.ndarray] | None = None

    @property
    def supported(self):
        return bool(self.actions) and self.blue.shape[1] >= 2

    def compare(self, side):
        if not self.supported:
            raise ValueError("缺少可比较的完整模拟")
        values = self.blue if side == 0 else 1-self.blue
        a, b = np.array_split(values, 2, axis=1)
        top = lambda data: 1 + int(data[1:].mean(1).argmax())
        selected, check = top(a), top(b)
        # 只在独立的后一半估值。避免从同一批模拟中挑最高分又用其报告增益。
        gain = b[selected] - b[0]
        return dict(selected=selected-1, repeat=check-1, stable=int(selected == check),
                    policy=float(b[0].mean()), forced=float(b[selected].mean()),
                    gain=float(gain.mean()), vs_mode=float((b[selected]-b[1]).mean()),
                    mc_se=float(gain.std(ddof=1)/np.sqrt(len(gain))) if len(gain)>1 else 0.)


class Rollout:
    """已冻结的两个逐手协议仅选用了可加的锁阵项。禁止静默忽略非加性项。"""

    def __init__(self, policy, book, calibration):
        effect = calibration.combine(book)
        if effect.experience or effect.ally.any() or effect.enemy.any():
            raise ValueError("当前逐手模拟需要可加的锁阵项，请重新验证模拟器")
        self.policy = policy
        self.effects = {h: effect.single[i] for h, i in book.index.items()}
        self.lookup = np.array([self.effects.get(h, 0.) for h in policy.pool])
        self.stress = {}
        for key in ("priority", "broad"):
            effect = book.effects[key]
            by_id = {h: effect.single[i] for h, i in book.index.items()}
            self.stress[key] = by_id, np.array([by_id.get(h, 0.) for h in policy.pool])

    def prefix(self, pre, board):
        return pre + sum(sign * self.effects.get(h, 0.)
                         for sign, side in zip((1, -1), board.picks, strict=True) for h in side)

    def simulate(self, pre, board, seed, samples=128, *, context=True, options=None, limit=3,
                 distribution=None, stress=False):
        """pre 为赛前蓝方 log-odds。默认筛选策略概率最大的若干可行行动。"""
        if samples < 4 or samples % 2 or not np.isfinite(pre) or limit < 1:
            raise ValueError("模拟需有效赛前值、正数候选数和至少四次偶数抽样")
        policy, r = self.policy, board.rounds
        move = policy.moves[r]
        dist = distribution if distribution is not None else choices(policy, board, context)
        p = dist.probabilities
        if options is None:
            indices = dist.top(limit)
        else:
            indices = []
            for option in options:
                if len(option) != move.slots or any(h not in policy.ids for h in option):
                    raise ValueError("名额不符或候选未在参考期出现")
                ids = tuple(sorted(policy.ids[h] for h in option))
                if p[ids] <= 0 or ids in indices:
                    raise ValueError("候选重复、不可用或不在历史分路支持内")
                indices.append(ids)
        actions = tuple(tuple(policy.pool[i] for i in option) for option in indices)
        if not actions:
            return Estimate((), np.empty((1, 0)), samples, False)
        z = self.prefix(pre, board)
        # 复用同一组模拟阵容，只替换终局价值函数。两种压力测试均使用未校准的单项。
        alternatives = {}
        if stress:
            for name, (by_id, lookup) in self.stress.items():
                start = pre + sum(sign * by_id.get(h, 0.) for sign, side in
                                  zip((1, -1), board.picks, strict=True) for h in side)
                alternatives[name] = (lookup, np.full((len(indices)+1)*samples, start))
        if r+1 == len(policy.moves):
            # 末手是单选，直接枚举整张分布，不抽样。
            if move.slots != 1 or move.kind != "pick":
                raise ValueError("不支持的末手")
            def exact(prior, scores):
                values = expit(prior + (1-2*move.side)*scores)
                result = np.r_[p @ values, values[np.array(indices).ravel()]]
                return np.tile(result[:, None], (1, samples))
            checks = {k: exact(initial[0], scores) for k, (scores, initial) in alternatives.items()}
            return Estimate(actions, exact(z, self.lookup), samples, True, checks)

        branches = len(indices)+1
        rng = np.random.default_rng(seed)
        # 每行对应一次完整模拟。增加抽样次数时，原有轨迹保持不变。
        rest = sum(m.slots for m in policy.moves[r+1:])
        random = rng.random((samples, 1+rest))
        cdf = np.cumsum(p.ravel())
        initial = np.searchsorted(cdf, random[:, 0]*cdf[-1], side="right")
        drawn = np.array(np.unravel_index(initial, p.shape)).T
        first = np.vstack((drawn, np.repeat(np.array(indices), samples, axis=0)))
        paths = policy.table(board, context)
        paths.expand(branches*samples)
        log_odds = np.full(branches*samples, z, dtype=float)
        valid = np.ones_like(log_odds, dtype=bool)
        def advance(current, col):
            paths.play(current, col)
            if current.kind == "pick":
                sign = 1-2*current.side
                log_odds[:] += sign * self.lookup[col]
                for lookup, subtotal in alternatives.values():
                    subtotal += sign * lookup[col]

        for col in first.T:
            advance(move, col)
        cursor = 1
        for i in range(r+1, len(policy.moves)):
            upcoming = policy.moves[i]
            for _ in range(upcoming.slots):
                prob = paths.weights(i)
                np.cumsum(prob, axis=1, out=prob)
                total = prob[:, -1]
                valid &= total > 0
                u = np.tile(random[:, cursor], branches)
                col = (prob > (u*total)[:, None]).argmax(1)
                advance(upcoming, col)
                cursor += 1
        # 相同采样列中任一分支走不完，整列剔除并报告，不能偷偷放宽英雄或分路条件。
        good = valid.reshape(branches, samples).all(0)
        blue = expit(log_odds.reshape(branches, samples)[:, good])
        checks = {key: expit(values.reshape(branches, samples)[:, good])
                  for key, (_, values) in alternatives.items()}
        return Estimate(actions, blue, samples, False, checks)
