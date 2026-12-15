"""复核某一轮的建议，只显示当时的前缀、候选和模拟结果，不展示实际后续动作。"""

import argparse
import json
from contextlib import closing
from pathlib import Path

from scipy.special import expit

from analytics.models.policy import Board
from analytics.models.strength import Fixture
from kpl_core.dataset import connect

from . import DEFAULT
from .replay import Replay, models
from .schedule import schedule


def inspect(batch, protocol, game_id, turn, options=None, samples=512):
    results = json.loads((batch/"lock.json").read_text())
    windows = {w.key: w for w in schedule()}
    targets = [(w, g) for w in windows.values() if w.protocol == protocol
               and (protocol == "frozen" or w.split != "development")
               for g in w.target if g.id == game_id]
    if len(targets) != 1:
        raise ValueError("小局不在该回放方案的评估范围")
    window, game = targets[0]
    if not game.pool_known or not any(s.known for s in game.teams) or not 1 <= turn <= len(game.turns):
        raise ValueError("全局池、战队身份或轮次不满足回放条件")
    short = windows[window.key.replace("history/", "recent/")]
    cal, strength, rollouts = models(window, short, results)
    rollout = rollouts.get(len(game.turns)-7)
    if rollout is None:
        raise ValueError("无同手序证据")
    pre = cal.pre(strength.project([Fixture.before(game)]).probability[0])
    board = Board(tuple(s.spent for s in game.teams))
    for move, previous in zip(rollout.policy.moves, game.turns[:turn-1]):
        board = board.push(move, previous.heroes)
    session = Replay(window.key, rollout.policy, rollout, pre, board)
    row, _, _ = session.estimate(game_id, samples, options)
    if "before" not in row:
        raise ValueError("本轮没有足够的可行后续分支")
    # 展示名称也只查参考期，未见过的英雄仍保留 ID。
    with closing(connect()) as db:
        names = dict(db.execute("""
            SELECT DISTINCT hero_id, hero_name FROM bp_actions JOIN games USING(game_key)
             WHERE coalesce(games.game_id, games.game_key) IN (SELECT value FROM json_each(?))
               AND hero_id IS NOT NULL
        """, (json.dumps([g.id for g in window.reference]),)))
    def label(h):
        return f"{names.get(h, '未见')}({h})"
    alternatives = []
    for action, value in zip(row["actions"].split("|"), row["action_values"].split("|"), strict=True):
        p = float(value)
        alternatives.append(dict(heroes=[label(h) for h in action.split("+")],
                                 actor_probability=p if not row["side"] else 1-p))
    return dict(
        window=window.key, game=game_id, turn=turn, kind=row["kind"], actor=("蓝方","红方")[row["side"]],
        blue_pre=float(expit(pre)), blue_before=row["before"],
        confirmed=[[label(h) for h in heroes] for heroes in board.picks],
        bans=[label(h) for t in game.turns[:turn-1] if t.kind == "ban" for h in t.heroes],
        prior_spent=[sorted(side) for side in board.spent],
        candidates=alternatives, selected_in_first_half=row["selected"]+1,
        repeat_in_second_half=row["repeat"]+1, same_under_role_only=None if "consistent" not in row else bool(row["consistent"]),
        same_top_across_scorers=bool(row["same_scorer"]), held_out_gain=row["gain"],
        mc_se=row["mc_se"], samples=samples, retained=row["kept"], exact=bool(row["exact"]),
        relaxed_prefix=bool(row["relaxed"]),
        scope="仅用于复核模拟假设。候选概率取全样本均值，独立差值相对自然策略，不能解释为真实收益。")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--batch", type=Path, default=DEFAULT)
    parser.add_argument("--protocol", choices=("history", "frozen"), default="history")
    parser.add_argument("--game", required=True)
    parser.add_argument("--turn", type=int, required=True, help="按轮次，双选算一轮")
    parser.add_argument("--candidate", action="append", help="英雄 ID 或两个 ID 用 + 连接，多个备选可重复传参")
    parser.add_argument("--samples", type=int, default=512)
    args = parser.parse_args()
    options = [tuple(item.split("+")) for item in args.candidate] if args.candidate else None
    try:
        result = inspect(args.batch, args.protocol, args.game, args.turn, options, args.samples)
    except (ValueError, FileNotFoundError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
