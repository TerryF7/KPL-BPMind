"""末禁与第四选的精确最坏回复。选择先冻结，换一批比赛的出场权重再评分。"""

from collections import Counter
from math import inf, isfinite

from kpl_core.rules import blocked_by_pick

from .options import edges
from eval.bp import paired_series
from eval.bp.preference import reference
from eval.datasets.records import draft
from eval.shared.estimates import interval


def exact(red, blue, turn, counts):
    """蓝方为正。红四、蓝双选、红五都必须补齐分路，无法完成时记为无穷损失。"""
    if turn not in (16, 17):
        raise ValueError("精确求解只接受第 16、17 手")
    # 按当前评分依据重新排列，最低有效位就是最有价值的可行末选。
    ids = sorted(red.keys() | blue.keys(), key=lambda h: (-counts[h], int(h)))
    bit = {h: 1 << i for i, h in enumerate(ids)}

    def mask(heroes):
        return sum(bit.get(h, 0) for h in heroes)

    blocks = {h: mask(blocked_by_pick(h)) for h in ids}
    pairs = [(bit[a] | bit[b], blocks[a] | blocks[b], counts[a] + counts[b]) for a, b in edges(blue)]
    partners = {h: mask(others) for h, others in red.items()}

    def best_blue(first, last, banned):
        unavailable = blocks[first] | banned
        best = -inf
        for pair, removed, strength in pairs:
            if pair & unavailable:
                continue
            replies = last & ~removed
            if not replies:
                return inf
            final = ids[(replies & -replies).bit_length() - 1]
            best = max(best, strength - counts[first] - counts[final])
        return best

    def replies(banned):
        return {h: best_blue(h, last & ~banned, banned) for h, last in partners.items()
                if not bit[h] & banned and last & ~banned}

    if turn == 17:
        return replies(0)
    return {h: min(replies(bit[h]).values(), default=inf) for h in red}


def freeze(positions, counts):
    """只用参考期出场数选首手，同分优先选热门，再按 ID 破同分。"""
    frozen, forced = [], 0
    for board in positions:
        if not any(board.red.values()) or not any(board.blue.values()):
            continue
        game = board.case.game
        turn = board.case.context.turn
        prior = counts[game.match]
        values = exact(board.red, board.blue, turn, prior)
        if not all(map(isfinite, values.values())):
            forced += 1
            continue
        side = 1 if turn == 16 else -1
        moves = {
            "hot": min(values, key=lambda h: (-prior[h], int(h))),
            "exact": min(values, key=lambda h: (-side * values[h], -prior[h], int(h))),
        }
        frozen.append((board, side, moves))
    return frozen, forced


def labels(db, batches, *, pairs=None):
    result = {}
    for b in batches:
        by_match = {}
        for g in b.target:
            by_match.setdefault(g.match, Counter()).update(h for side in draft(db, g.id).picks for h in side)
        for mid in by_match:
            if pairs is None:
                selected = by_match.keys() - {mid}
            elif mid in pairs:
                selected = {pairs[mid]}
                if not selected <= by_match.keys() or not selected.isdisjoint(pairs):
                    raise ValueError("复核场必须与出题场分离且在同一窗口")
            else:
                continue
            peers = sum((v for k, v in by_match.items() if k in selected), Counter())
            result[mid] = b.key, peers, sum(g.match in selected for g in b.target)
    return result


def residuals(scores, moves, side, size):
    if size < 1 or not set(moves.values()) <= scores.keys():
        raise ValueError("没有同窗其他场次或首手不在同一决策池")
    maximum = max(side * x for x in scores.values())
    gaps = {key: (maximum - side * scores[i]) / size for key, i in moves.items()}
    return {**gaps, "exact_gain": gaps["hot"] - gaps["exact"]}


def rescore(frozen, peers):
    """事后核对。不能把同窗其他场的统计带回首手选择。"""
    rows = []
    for board, side, moves in frozen:
        g = board.case.game
        if g.match not in peers:
            continue
        window, weights, size = peers[g.match]
        if not size:
            continue
        values = exact(board.red, board.blue, board.case.context.turn, weights)
        rows.append({"game": g.id, "window": window, "match": g.match, "peer_games": size,
                     **residuals(values, moves, side, size)})
    return rows


def evaluate(db, batches, positions):
    counts = {}
    for batch in batches:
        prior = reference(db, batch).seen
        counts.update({g.match: prior for g in batch.target})
    frozen, forced = freeze(positions, counts)
    rows = rescore(frozen, labels(db, batches))
    pairs, sample, _ = paired_series.plan(batches)
    independent = rescore(frozen, labels(db, batches, pairs=pairs))
    metrics = {k: interval((r["match"], r[k]) for r in rows) for k in ("hot", "exact", "exact_gain")}
    return {"overall": metrics, "games": rows, "forced": forced, "no_peers": len(frozen) - len(rows),
            "paired": paired_series.by_pair(independent, "exact_gain", sample)}
