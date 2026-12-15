"""输出冻结清单、逐局损失和配对比较。"""

import csv
import gzip
from collections import Counter, defaultdict
from contextlib import closing
from dataclasses import astuple, fields
from io import TextIOWrapper
from pathlib import Path
from tempfile import TemporaryDirectory

from kpl_core.dataset import SHA256, VERSION, connect

from ..datasets.windows import calendar, evaluation_events
from ..shared.files import dump, write_csv
from .metrics import compare
from .scoring import Score, evaluate

PROTOCOLS = {"transfer": "跨届冻结", "recent": "同届近 21 天", "frozen": "2026 短窗口"}
SPLITS = {"development": "开发", "replication": "复查", "finals": "年度总决赛"}
TASKS = {"outcome": "胜负", "pick": "Pick", "ban": "Ban", "assignment": "分配"}
METHODS = {
    "even": "五五开", "elo": "Elo", "side": "仅阵营", "team": "战队 BT",
    "roster": "加五人组", "raw_roster": "五人组未校准", "hero": "加英雄",
    "experience": "加经验匹配", "ally": "加同边", "opponent": "加对边", "joint": "加双方关系",
    "popularity": "总热度", "turn": "按轮机会", "role": "加分路", "context": "加双方关系",
    "lane": "分路履历", "personal": "加个人使用",
}


def _slices(records):
    by_event = defaultdict(list)
    by_group = defaultdict(list)
    for r in records:
        by_event[r.league].append(r)
        if r.group != "未知":
            by_group[r.group].append(r)
        by_group[r.field].append(r)
    for kind, groups in (("event", by_event), ("group", by_group)):
        for key, subset in sorted(groups.items()):
            for result in compare(subset, draws=0):
                yield dict(dimension=kind, value=key, **result)


def _section(protocol, split, metrics, details, batches):
    def percent(n, denominator):
        return f"{n/denominator:.1%}" if denominator else "—"

    counts = Counter()
    for w in batches:
        counts.update(w["coverage"])
    people = percent(counts["known_rosters"], counts["player_sides"])
    seen = percent(counts["prior_player_hero"], counts["player_slots"])
    new_pick = percent(counts["pick_unseen"], counts["pick_slots"])
    new_ban = percent(counts["ban_unseen"], counts["ban_slots"])
    n = sum(w["target"] for w in batches)
    lines = [
        f"## {PROTOCOLS[protocol]} · {SPLITS[split]}", "",
        f"{len(batches)} 个窗口，{n:,} 个目标普通局。KPL 五人组见过 {people}，"
        f"实际选手与英雄搭配见过 {seen}。参考期未见的 Pick 名额 {new_pick}，Ban 名额 {new_ban}。"
        f"不同手序未评分 {counts['different_format']:,} 轮。", "",
        "| 任务 | 方法 | 对照 | 局 / 场 | 对照损失 ↓ | 方法损失 ↓ | 差值及 95% 区间 ↓ | Brier ↓ | 改善赛事 ↑ |",
        "|---|---|---|---:|---:|---:|---:|---:|---:|",
    ]
    for row in metrics:
        span = f"[{row['lower']:+.4f}, {row['upper']:+.4f}]" if row["lower"] is not None else "—"
        lines.append(
            f"| {TASKS[row['task']]} | {METHODS[row['model']]} | {METHODS[row['base']]} | "
            f"{row['games']}/{row['series']} | {row['base_loss']:.4f} | {row['loss']:.4f} | "
            f"{row['delta_loss']:+.4f} {span} | {row['brier']:.4f} | {row['event_wins']}/{row['events']} |"
        )
    groups = [r for r in details if r["dimension"] == "group" and r["value"] in ("S", "A", "B", "大师×精英")
              and ((r["task"] == "outcome" and r["model"] == "team")
                   or (r["task"] == "pick" and r["model"] == "context"))]
    if groups:
        lines += ["", "分组只列实际有证据的赛段，子组只作描述。", "",
                  "| 组别 | 任务 | 方法 | 局 | 对照损失 ↓ | 方法损失 ↓ |",
                  "|---|---|---|---:|---:|---:|"]
        for r in groups:
            lines.append(f"| {r['value']} | {TASKS[r['task']]} | {METHODS[r['model']]} | {r['games']} | "
                         f"{r['base_loss']:.4f} | {r['loss']:.4f} |")
    return lines + [""]


def _head(draws):
    return [
        "# 赛事信号的时间外验证", "",
        f"KPL-Dataset v{VERSION}。跨届用前一届完整参考样本，同届每七天冻结一次，此前最多 21 天。"
        "开发为 2019–2024，复查为 2025 至 2026 夏季赛，年度总决赛单列。"
        "短窗口沿用独立固定日历。不同方案的目标可能重合，不能把局数相加。", "",
        "- 蓝方胜负按小局，限当时已有 KPL 身份的一方或双方。英雄选择含所有队伍。"
        "选手分配限 KPL 队。各任务使用各自相同的一组小局做配对。",
        "- Pick、Ban 先对每轮取平均，双选对应随机一个名额。分配按每队完整五人排列计分。"
        "用自然对数损失和 Brier，差值为方法减对照，负值表示改善。只在同一任务和窗口内比较。",
        f"- 按系列赛整块配对重抽 {draws:,} 次。区间只反映当前样本的场间波动，"
        "未校正多重比较或同队跨场依赖。跨赛事还要看改善届数和各届等权差。",
        "- 赛后数据用本局五人集合模拟已知出场信息，隐藏本局分路、选手英雄对应和赛果。"
        "经验项只用更早比赛日的记录。比赛服版本和临时禁用不可核实。",
        "- 结果衡量选择、分配与胜负的可预测性，不能推导改选一个英雄将增加多少胜率。"
        "年度总决赛已用于历史复盘，本次是冻结时间回测。", "",
    ]


def run(output: Path, draws=2000, only=None):
    if output.exists():
        raise FileExistsError(f"结果目录已存在，请另选 --output {output}")
    if draws < 0:
        raise ValueError("重抽次数不能为负")
    with closing(connect()) as db:
        schedule = calendar(db, evaluation_events(db))
    groups = defaultdict(list)
    for w in schedule:
        if only is None or w.protocol == only:
            groups[w.protocol, w.split].append(w)
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as tmp:
        batch = Path(tmp) / "verification"
        batch.mkdir()
        manifest, metrics, details, lines = [], [], [], _head(draws)
        with gzip.GzipFile(batch / "scores.csv.gz", "wb", mtime=0) as archive, TextIOWrapper(
                archive, encoding="utf-8", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(["window", "split", *(f.name for f in fields(Score))])
            for (protocol, split), windows in sorted(groups.items(),
                    key=lambda pair: (list(PROTOCOLS).index(pair[0][0]), list(SPLITS).index(pair[0][1]))):
                rows, inputs = [], []
                for w in windows:
                    scored, coverage = evaluate(w)
                    inputs.append({**w.manifest(), "coverage": coverage})
                    writer.writerows((w.key, w.split, *astuple(r)) for r in scored)
                    rows.extend(scored)
                manifest.extend(inputs)
                comparisons = compare(rows, draws)
                slices = list(_slices(rows))
                metrics.extend(dict(protocol=protocol, split=split, **r) for r in comparisons)
                details.extend(dict(protocol=protocol, split=split, **r) for r in slices)
                lines.extend(_section(protocol, split, comparisons, slices, inputs))
                print(protocol, split, len(windows), sum(w["target"] for w in inputs), flush=True)
        write_csv(batch / "metrics.csv", metrics)
        write_csv(batch / "breakdowns.csv", details)
        payload = dict(version=VERSION, sha256=SHA256, draws=draws, windows=manifest)
        dump(batch / "windows.json", payload)
        (batch / "report.md").write_text("\n".join(lines), encoding="utf-8")
        batch.rename(output)
