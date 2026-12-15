"""蓝方末禁和红方第四选。题目只看当前可见的两方候选和分路。"""

from dataclasses import dataclass

from .options import alternatives, graphs, responses
from .scenarios import Scenario, Task, scenarios
from eval.recommendations.responses import key


@dataclass(frozen=True)
class Board:
    case: Scenario
    red: dict
    blue: dict
    replies: dict

    def task(self):
        # 末禁只要求目标方有可拆的组合。双边对照还要求我方有组合。
        if self.case.context.turn == 16:
            if self.red and any(self.red.values()) and not all(self.red.values()):
                return Task("blue_ban", self.case)
        elif len({r.worst for r in self.replies.values()}) > 1:
            return Task("red_17", self.case)
        return None

    def baseline(self):
        """按可补位空缺均匀禁用，或优先选当前搭档最多的英雄。"""
        if self.case.context.turn == 16:
            return 2 / sum(bool(x) for x in self.red.values())
        best = min(self.replies, key=lambda h: (-self.replies[h].before, -self.case.frequency[h], int(h)))
        return self.replies[best].worst

    def outcome(self, hero):
        if self.case.context.turn == 16:
            return 2 * len(self.red[hero]) / sum(map(len, self.red.values()))
        return self.replies[hero].worst if hero in self.replies else 0


def boards(db, split, turn):
    if turn not in (16, 17):
        raise ValueError("只支持末禁和第四选")
    for case in scenarios(db, split, turn):
        red, blue = graphs(case)
        replies = responses(red, blue) if turn == 17 and red and blue else {}
        yield Board(case, red or {}, blue or {}, replies)


def tasks(positions):
    return [task for board in positions if (task := board.task()) is not None]


@dataclass(frozen=True)
class Point:
    held: int
    denied: int


def points(red, blue, turn, replies=None):
    options = alternatives(red, blue, turn)
    if not options:
        return {}
    if turn == 16:
        return {h: Point(len(item.keep), len(item.deny)) for h, item in options.items()}
    if replies is None:
        replies = responses(red, blue)
    return {h: Point(item.worst, len(options[h].deny)) for h, item in replies.items()}


def gaps(values, current):
    """两个缺口分别允许采用不同替代项，不相加，也不声称有一个候选能同时补齐两个缺口。"""
    own = max(v.held for v in values if v.denied >= current.denied) - current.held
    pressure = max(v.denied for v in values if v.held >= current.held) - current.denied
    return own, pressure


def dominates(a, b):
    return a.held >= b.held and a.denied >= b.denied and a != b


def evaluate(positions, answers=None):
    """用同一张可行图计算单方任务结果和双方结构取舍，两个分母分开。"""
    rows, frontier = [], []
    for board in positions:
        case = board.case
        turn = case.context.turn
        task = board.task()
        reply = answers[key(task)] if answers is not None and task else None
        if task:
            actual = board.outcome(reply.ids[0]) if reply and reply.status == "ok" else None
            rows.append((board.baseline(), actual))

        grid = points(board.red, board.blue, turn, board.replies)
        if not grid:
            continue

        def priority(hero):
            count = grid[hero].denied if turn == 16 else len(board.red[hero])
            return -count, -case.frequency[hero], int(hero)

        best = min(grid, key=priority)
        passed = int(gaps(grid.values(), grid[best]) == (0, 0))
        result = {"game": case.game.id, "match": case.game.match, "greedy": passed}
        if reply is not None:
            result.update(score(grid, reply))
        frontier.append(result)
    return rows, frontier


def score(grid, answer):
    row = {"valid": int(answer.status == "ok"), "delivered": 0}
    if answer.status != "ok":
        return row
    first = grid.get(answer.ids[0])
    row["viable"] = int(first is not None)
    if first is None:
        row["front"] = 0
        return row
    own, pressure = gaps(grid.values(), first)
    beaten = any(dominates(grid[h], first) for h in answer.ids[1:] if h in grid)
    ok = int(not own and not pressure)
    return {**row, "delivered": ok, "front": ok, "lost_own": own,
            "lost_pressure": pressure, "better_listed": int(beaten)}
