"""终局阵容集合遮一人。可行池只依赖可见的九名英雄、禁用、往局消耗和冻结分路。"""

from dataclasses import dataclass

from kpl_core.rules import blocked_by_pick

from .structure import assign, lane_reference, states
from eval.datasets.cohorts import Game


@dataclass(frozen=True)
class Board:
    game: Game
    camp: int  # 0 蓝方，1 红方
    allies: tuple[str, ...]
    enemies: tuple[str, ...]
    choices: tuple[str, ...]


@dataclass(frozen=True)
class Mask:
    board: Board
    hidden: str
    reason: str | None


def unavailable(allies, enemies, banned, spent):
    blocked = set(banned) | spent
    for hero in allies + enemies:
        blocked.update(blocked_by_pick(hero))
    return blocked


def pool(allies, enemies, banned, spent, counts):
    """不传入遮住的英雄。禁一种形态只禁该种，选一种形态则整组不可用。"""
    if len(allies) != 4 or len(enemies) != 5:
        raise ValueError("只支持四名队友和五名对手")
    if assign(allies, counts).status != "covered":
        return None
    blocked = unavailable(allies, enemies, banned, spent)
    return tuple(h for h in sorted(counts, key=int)
                 if h not in blocked and assign(allies + (h,), counts).status == "covered")


def positions(games, counts):
    for game, draft, used in games:
        for camp, own in enumerate(draft.picks):
            opponents = draft.picks[1 - camp]
            for held in own:
                allies = tuple(x for x in own if x != held)
                banned = draft.bans[0] + draft.bans[1]
                options = pool(allies, opponents, banned, used[camp], counts)
                board = Board(game, camp, allies, opponents, options or ())
                yield board, held, unavailable(allies, opponents, banned, used[camp]), options is None


def masks(db, batch, *, include=None):
    counts, _ = lane_reference(db, batch, include=include)
    for board, held, _, unresolved in positions(states(db, batch), counts):
        if unresolved:
            reason = "visible_unresolved"
        elif held not in board.choices:
            reason = "unseen_or_unsupported"
        elif len(board.choices) < 2:
            reason = "no_alternative"
        else:
            reason = None
        yield Mask(board, held, reason)
