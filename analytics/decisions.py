"""历史局面重放。释放一轮的全部选择后才更新下一轮的已知信息。"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import TYPE_CHECKING, Iterator

if TYPE_CHECKING:
    import numpy as np

from kpl_core.rules import blocked_by_pick

from .events import Game


@dataclass(frozen=True, slots=True)
class Position:
    match: str
    game: str
    side: int
    number: int
    kind: str
    ban_slots: int  # 全局 Ban 槽位数，区分历史 8 Ban 和 10 Ban。
    own: tuple[str, ...]
    enemy: tuple[str, ...]
    blocked: frozenset[str]


def replay(game: Game) -> Iterator[tuple[Position, tuple[str, ...]]]:
    """返回决策前快照和本轮标签。既不读取本局出场分配，也不读取胜负。"""
    if not game.pool_known:
        return
    picks = ([], [])
    occupied = set()
    for turn in game.turns:
        side = turn.side
        # 有效 Ban 的分母用对方仍可选的英雄。空 Ban 和已失效的 Ban 仍占一轮。
        subject = side if turn.kind == "pick" else 1 - side
        blocked = game.teams[subject].spent | occupied
        yield Position(game.match, game.id, side, turn.number, turn.kind, len(game.turns) - 7,
                       tuple(picks[side]), tuple(picks[1 - side]), blocked), turn.heroes
        if turn.kind == "pick":
            picks[side].extend(turn.heroes)
            for hero in turn.heroes:
                occupied.update(blocked_by_pick(hero))
        else:
            occupied.update(turn.heroes)


@dataclass(slots=True)
class Exposures:
    turn: Position
    heroes: tuple[str, ...]
    available: np.ndarray
    chosen: np.ndarray
    context: dict[str, tuple[np.ndarray, np.ndarray]]

    @property
    def key(self):
        return self.turn.ban_slots, self.turn.number


def exposures(games, heroes, *, include_context=True):
    """每个候选在每轮最多一次机会。矩阵的行是小局，列是候选英雄。"""
    import numpy as np

    heroes = tuple(heroes)
    index = {hero: i for i, hero in enumerate(heroes)}
    by_turn = defaultdict(list)
    for game in games:
        for state, labels in replay(game):
            by_turn[state.ban_slots, state.number].append((state, labels))
    for _, items in sorted(by_turn.items()):
        def matrix(rows):
            result = np.zeros((len(items), len(heroes)), dtype=np.float64)
            for i, subset in enumerate(rows):
                for hero in subset:
                    if hero in index:
                        result[i, index[hero]] = 1
            return result

        available = 1 - matrix(pos.blocked for pos, _ in items)
        chosen = matrix(labels for _, labels in items) * available
        contexts = {}
        for field in (("own", "enemy") if include_context else ()):
            seen = matrix(getattr(pos, field) for pos, _ in items)
            if seen.any():
                contexts[field] = (seen.T @ available, seen.T @ chosen)
        yield Exposures(items[0][0], heroes, available.sum(0), chosen.sum(0), contexts)
