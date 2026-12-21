"""只读已交付的题面和文字，独立核对执行者及交手引用。无需赛事库或模型。"""

import argparse
import json
import re
from collections import Counter

from pydantic import ValidationError
from kpl_core.rules import TURNS

from .. import records
from .batch import read


def _enemies(q):
    # 不取生成端的私有标记。展示格式变化时报告无法核对，不能悄悄算作匹配。
    heading, *rows = q.prepared.source.split("。")
    own, other = ("蓝方", "红方") if TURNS[q.turn - 1][0] == 1 else ("红方", "蓝方")
    if not heading.endswith((own + "连选", own + "选用")):
        return set()
    prefix = other + "已选"
    picks = next((s for s in rows if s.startswith(prefix)), "")
    return set(picks.removeprefix(prefix).split("、")) - {""} if picks.startswith(prefix) else set()


def _actors(q, option, text):
    threat, _, action = text.partition("，我方")
    if TURNS[q.turn - 1][1] == "ban":
        return ("", "") if threat.startswith("若对方拿到该英雄，可能") and action else None
    enemies = [name for name in _enemies(q) if threat.startswith(f"对方{name}可能")]
    if q.turn == 5 and threat.startswith("对方可能"):
        enemies = [""]
    lanes = [lane for lane in option.lanes if action.startswith(lane)]
    if len(enemies) == len(lanes) == 1 and "，我方" not in action:
        return enemies[0], lanes[0]
    return None


def _matchup(facts, prefix, actors):
    enemy, lane = actors
    # 从教练能看到的补位原文找出反制英雄，再检查交手双方。保留括号内的英雄形态。
    fit = facts[prefix + "fit"].split("，")[0].split("、")
    heroes = [match[1] for row in fit
              if (match := re.fullmatch(rf"(.+)走{lane}(?:（[主次]分路 \d+ 局）)?", row))]
    history = re.fullmatch(r"(.+)后选对阵(.+) \d+ 局，\1一方 \d+ 胜。(?:（时效 [SAB]）)?",
                           facts[prefix + "versus"])
    if len(heroes) == 1 and history:
        return (heroes[0], enemy) == history.groups()
    return None


def audit(batch):
    if not batch.complete:
        raise ValueError("批次未完成")
    results = {}
    for arm in batch.limits:
        counts = Counter()
        problems = {}
        for q in batch.questions:
            options = {o.id: o for o in q.prepared.options}
            for opinion in batch.results[str(q.number)][arm].reviews:
                option = options[opinion.option_id]
                text = opinion.judgment
                counts[opinion.role] += 1
                if opinion.role == "lineup":
                    if len(option.lanes) == 1:
                        subject = "禁掉该英雄可" if TURNS[q.turn - 1][1] == "ban" else option.lanes[0]
                        aligned = text.startswith(subject) and "，我方" in text
                    else:
                        a, b = option.lanes
                        aligned = any(text.startswith(x) and "，" + y in text for x, y in ((a, b), (b, a)))
                    if not aligned:
                        problems.setdefault(q.number, []).append("lineup_actors")
                    continue
                actors = _actors(q, option, text)
                facts = {f.id: f.text for f in option.facts}
                prefix = option.id + "_"
                history = prefix + "versus"
                if history in facts:
                    counts["available"] += 1
                direct = history in opinion.refs
                if direct:
                    counts["direct"] += 1
                if opinion.background_ref:
                    counts["background"] += 1
                if not actors:
                    problems.setdefault(q.number, []).append("opponent_actors")
                elif direct or opinion.background_ref:
                    matched = _matchup(facts, prefix, actors)
                    if matched is None:
                        problems.setdefault(q.number, []).append("unknown_format")
                    elif matched != direct:
                        problems.setdefault(q.number, []).append("direct_mismatch" if direct else "misclassified")
                    elif matched:
                        counts["aligned"] += 1
        results[arm] = {k: counts[k] for k in ("lineup", "opponent", "available", "direct", "aligned", "background")}
        results[arm]["problems"] = problems
    return results


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--run", required=True)
    parser.add_argument("--check", action="store_true", help="执行者、交手关系或文字格式无法核对时失败")
    args = parser.parse_args(argv)
    try:
        with records.lock(args.run):
            batch = read(args.run)
        result = audit(batch)
    except ValidationError:
        parser.error("答卷格式错误")
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps(dict(run=args.run, mode=batch.mode, questions=len(batch.questions), results=result),
                     ensure_ascii=False, indent=2))
    if args.check and any(r["problems"] or not r["lineup"] or not r["opponent"] for r in result.values()):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
