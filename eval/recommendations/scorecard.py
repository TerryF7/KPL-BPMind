"""模拟题的统一分母、同题对照及跨场复核。只用本地答卷。"""

from . import double, endgame, evidence, minimax, pick, ranking
from .options import finishers, preferred
from eval.recommendations.responses import recorded
from eval.shared.estimates import delta, fraction, mean, pct, value


def task_row(name, samples, total, measured, label, *, count=False):
    """每个样本是（同题基线，模型结果）。未测显示横线，测过但失败的样本全题记零。"""
    def show(x):
        return f"{x:.2f}" if count and x is not None else pct(x)

    n = len(samples)
    baseline = mean([base for base, _ in samples])
    valid = [(base, score) for base, score in samples if score is not None]
    rate = f"{len(valid)}/{n}" if measured and n else "—"
    full = show(mean([score or 0 for _, score in samples])) if measured else "—"
    answers = show(mean([score for _, score in valid]))
    matched = show(mean([base for base, _ in valid]))
    return (f"| {name} ↑ | {n}/{total} | {rate} | {full} | {show(baseline)} | "
            f"{answers} | {matched} | {label} |")


def pick_rows(tasks, answers):
    originals = [t for t in tasks if t.label == "original"]
    if answers is None:
        first = [(int(preferred(t.case.frequency) in finishers(t.case.context)), None) for t in originals]
        return first, [(0, None) for t in tasks if t.label == "switch"]
    rows = pick.grade(tasks, answers)
    first = [(r["frequency"], r["first_if_valid"]) for r in rows]
    switched = [(0, r["switch_both"] if r["switch_valid"] else None) for r in rows if r["switch_both"] is not None]
    return first, switched


def ranking_lines(db, split, tasks, answers):
    index = ranking.indices(db, split)
    base = ranking.baseline(index)["overall"]
    lines = ["## 末选排序", "",
             f"真实阵容遮一人后，在可比较位置上用三名备选做两两排序。按局平均，热度规则 "
             f"{pct(base['popularity']['mean'])}，搭档规则 {pct(base['allies']['mean'])}。"]
    if answers is None:
        return lines
    # 换位题没有历史标签，逆序题只作扰动对照。这里单列原题。
    measured = ranking.recorded(index, tasks, answers).get("original", {}).get("overall")
    if not measured:
        return lines + ["", "模拟末选没有可核对原题。"]
    lines += ["", f"模拟末选原题中可核对且有效的有 {fraction(measured['valid'])}。"
              "下列一致率仅比较有效回答和等长的搭档规则，未列英雄并列。"]
    if "model" in measured:
        lines.append(f"模型 {pct(measured['model']['mean'])}，同题规则 {pct(measured['allies']['mean'])}，"
                     f"相差 {delta(measured['over_allies'], points=True)} 个百分点。")
    return lines


def fraction_of(rows, field):
    return f"{sum(r[field] for r in rows)}/{len(rows)}" if rows else "—"


def endgame_row(label, frontier, loss):
    measured = [r for r in frontier if "valid" in r]
    valid = [r for r in measured if r["valid"]]
    scores = loss["overall"]
    paired = loss["paired"]
    return (
        f"| {label} | {fraction_of(frontier, 'greedy')} | {fraction_of(measured, 'delivered')} | "
        f"{fraction_of(measured, 'greedy')} | {fraction_of(valid, 'front')} | {fraction_of(valid, 'greedy')} |",
        f"| {label} | {scores['hot']['n']} | {value(scores, 'hot', 4)} | {value(scores, 'exact', 4)} | "
        f"{delta(scores['exact_gain'], digits=4)} | {paired['pairs']} | {delta(paired['effect'], digits=4)} |",
    )


def render(db, split, batches, runs, directory):
    total = sum(len(b.target) for b in batches)

    def read(name, tasks):
        return recorded(tasks, runs[name], directory=directory) if name in runs else None

    rows = [
        "## 模拟推荐与证据核对", "",
        "有效交付要求该任务所需的回答全部有效。全题列把失败计零，有效题基线只在相同成功子集上重算。", "",
        "| 任务 | 可评局数 | 有效交付 ↑ | 全题成绩 | 全题基线 | 仅有效回答 | 有效题基线 | 对照 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |",
    ]
    prepared = pick.experiments(db, split)
    tasks, _ = prepared
    answers = read("pick", tasks)
    first, switch = pick_rows(tasks, answers)
    rows.append(task_row("末选首选补齐", first, total, answers is not None, "热度"))
    rows.append(task_row("原题与换位都补齐", switch, total, answers is not None, "固定首选"))

    pairs, edges, _ = double.plans(db, split)
    if "double" in runs:
        result = double.recorded(pairs, edges, runs["double"], directory=directory)
        completed = [(r["frequency"], r["completed_if_both_valid"]) for r in result]
    else:
        completed = [(double.comparison(t.case, edges[t.case.game.id]), None) for t in pairs]
    rows.append(task_row("双选连续补齐", completed, total, "double" in runs, "热度"))

    space = ["## 模拟末段的双方选择空间", "",
             "若改选能扩大己方选择且不增加对手选择，或压缩对手选择且不减少己方选择，首选未通过。"
             "末禁优先减少对手组合，第四选优先选择当前搭档多的英雄。", "",
             "| 手次 | 全部局规则 ↑ | 批次全题通过 ↑ | 批次同题规则 ↑ | 有效题通过 ↑ | 有效题规则 ↑ |",
             "| --- | ---: | ---: | ---: | ---: | ---: |"]
    search = ["## 末段最坏回复", "",
              "先按参考期出场数选定首手，再用同窗其他系列赛的每局出场频率重算最坏回复。"
              "同日配对另限每场只负责出题或复核。差额与胜率无关。", "",
              "| 手次 | 跨场可评局 | 热度差额 ↓ | 精确解差额 ↓ | 改善 ↑ | 同日场对 | 配对改善 ↑ |",
              "| --- | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for turn, name, label in ((16, "ban", "蓝方末禁"), (17, "reserve", "红方第四选")):
        positions = list(endgame.boards(db, split, turn))
        replies = read(name, endgame.tasks(positions))
        single, front = endgame.evaluate(positions, replies)
        title, control = ("末禁移除组合", "按空位") if turn == 16 else ("末选保留数", "当前数量")
        rows.append(task_row(title, single, total, replies is not None, control, count=turn == 17))
        comparison, check = endgame_row(label, front, minimax.evaluate(db, batches, positions))
        space.append(comparison)
        search.append(check)

    questions, _ = evidence.questions(db, split, prepared=prepared)
    if "evidence" in runs:
        replies = recorded(questions, runs["evidence"], evidence.EvidenceProtocol, directory=directory)
        cited = [(0, r["complete"] if r["joint_valid"] else None)
                 for r in evidence.grade(questions, replies) if r["complete"] is not None]
    else:
        cited = [(0, None) for q in questions if q.label == "swap"]
    rows.append(task_row("结构化证据三题全对", cited, total, "evidence" in runs, "照抄原题"))
    return [*rows, "", *ranking_lines(db, split, tasks, answers), "", *space, "", *search]
