"""按战队更新全局消耗，按窗口冻结分路，交换同局英雄检验分路冲突。"""

from collections import Counter, defaultdict
from dataclasses import dataclass
from functools import lru_cache
from itertools import product
from typing import get_args

from bpmind.schemas import Lane

from eval.datasets.cohorts import cohorts
from eval.datasets.records import appearances, reviewed, verify_public
from eval.shared.estimates import interval, mean

LANES = get_args(Lane)
MIN_SUPPORTED = 8


@dataclass(frozen=True)
class Assignment:
    supported: int
    deficit: int
    missing: int

    @property
    def status(self):
        if self.deficit:
            return "conflict"
        return "incomplete" if self.missing else "covered"


@lru_cache(maxsize=8192)
def _matched(options):
    """五路最多 32 种已占集合。允许跳过英雄，得到最多能一人一路的位置数。"""
    masks = {0}
    for choices in options:
        masks = masks | {used | lane for used in masks for lane in choices if not used & lane}
    return max(used.bit_count() for used in masks)


def assign(heroes, counts):
    if len(heroes) > 5 or len(set(heroes)) != len(heroes):
        raise ValueError("仅支持不超过五名不同英雄")
    choices = [tuple(1 << i for i, lane in enumerate(LANES) if counts.get(hero, {}).get(lane, 0) > 0)
               for hero in heroes]
    observed = tuple(sorted(lanes for lanes in choices if lanes))
    n = len(observed)
    return Assignment(n, n - _matched(observed), len(heroes) - n)


def compatibility(picks, counts):
    """只在同一批十人之间比较。负号使可解释的冲突越少，得分越高。"""
    sides = [assign(side, counts) for side in picks]
    if sum(side.supported for side in sides) < MIN_SUPPORTED:
        return None
    return -sum(side.deficit for side in sides)


def lane_reference(db, batch, *, include=None):
    verify_public(db, batch)
    if include is not None and not set(include) <= {game.match for game in batch.reference}:
        raise ValueError("分路参考不得加入窗口外系列赛")
    counts = defaultdict(Counter)
    skipped = 0
    for game in batch.reference:
        if include is not None and game.match not in include:
            continue
        seen = appearances(db, game.id)
        for side in (1, 2):
            roles = {hero: role for camp, hero, _, role in seen if side == camp}
            if set(roles.values()) != set(LANES):
                skipped += 1
                continue
            for hero, role in roles.items():
                counts[hero][role] += 1
    return dict(counts), skipped


def states(db, batch):
    """目标局要求双方各禁用五名英雄。含空 Ban 或禁用冲突的参考局单独排除。"""
    for game, played, used, issue in reviewed(db, batch.target):
        if issue:
            raise ValueError(f"{game.id} 的全局 BP 禁用证据不可用 {issue}")
        yield game, played, used


def alternatives(picks, used):
    blue, red = map(frozenset, picks)
    for left, right in product(sorted(blue), sorted(red)):
        if right in used[0] or left in used[1]:
            continue
        yield left, right, (tuple(sorted(blue - {left} | {right})), tuple(sorted(red - {right} | {left})))


def diagnostic_labels(db, gid):
    rows = appearances(db, gid)
    if any({r[3] for r in rows if r[0] == side} != set(LANES) for side in (1, 2)):
        return {}
    return {hero: role for _, hero, _, role in rows}


def comparisons(db, batch, metric, shuffle=None):
    counts, skipped = lane_reference(db, batch)
    if shuffle is not None:
        # 保留英雄是否有记录及分路记录总分布，只扰乱英雄与整份记录的对应关系。
        records = list(counts.values())
        shuffle.shuffle(records)
        counts = dict(zip(counts, records, strict=True))
    rows = []
    for game, played, used in states(db, batch):
        actual = metric(played.picks, counts)
        variants = [(a, b, metric(swapped, counts)) for a, b, swapped in alternatives(played.picks, used)]
        # 选手的实际分路只在所有分数固定后作对照分层，不能传给 metric。
        labels = diagnostic_labels(db, game.id)
        all_pairs, cross, same, ties = [], [], [], []
        for a, b, score in variants:
            if score is None or actual is None:
                continue
            value = 0.5 if actual == score else int(actual > score)
            all_pairs.append(value)
            if labels:
                if labels[a] == labels[b]:
                    same.append(value)
                    ties.append(int(value == 0.5))
                else:
                    cross.append(value)
        rows.append({
            "game": game.id, "league": batch.league, "group": game.group, "match": game.match,
            "alternatives": len(variants), "scorable": len(all_pairs), "actual": actual,
            "preference": mean(all_pairs), "cross": mean(cross), "same": mean(same),
            "same_tied": mean(ties), "unique_role_labels": bool(labels),
            "supported": sum(hero in counts for side in played.picks for hero in side),
        })
    return rows, skipped


def summary(rows):
    def estimate(field):
        return interval((row["match"], row[field]) for row in rows)

    return {
        "games": len(rows), "assessed": sum(row["scorable"] > 0 for row in rows),
        "alternatives": sum(row["alternatives"] for row in rows),
        "scorable": sum(row["scorable"] for row in rows),
        "actual_scores": dict(Counter(r["actual"] for r in rows if r["actual"] is not None)),
        "supported_heroes": dict(Counter(r["supported"] for r in rows)),
        **{field: estimate(field) for field in ("preference", "cross", "same", "same_tied")},
    }


def evaluate(db, split):
    rows = []
    excluded = 0
    batches = cohorts(db, split)
    for batch in batches:
        games, skipped = comparisons(db, batch, compatibility)
        excluded += skipped
        rows.extend(games)
    return {
        "split": split, "skipped_reference_sides": excluded, "overall": summary(rows),
        **{f"by_{field}": {value: summary([r for r in rows if r[field] == value])
                           for value in sorted({r[field] for r in rows})} for field in ("league", "group")},
        "games": rows,
    }
