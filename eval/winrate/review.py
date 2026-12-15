"""冻结主结果后的补充诊断。分开检查五人组合、决策分布和模拟误差，不重新选模型。"""

import argparse
from collections import defaultdict
from itertools import groupby
from pathlib import Path
from statistics import fmean
from tempfile import TemporaryDirectory

import numpy as np

from kpl_core.dataset import digest

from . import DEFAULT
from ..shared.bootstrap import paired_bands
from ..shared.files import csv_rows, dump, write_csv
from .case import inspect
from .metrics import compared
from .records import read
from .report import KIND, NAMES, SPLITS
from .stability import audit
from .verify import verify_manifest


def actions(turns, draws):
    # 真实选择即使在历史分路支持之外也必须保留。双选按整对记一次。
    grouped = defaultdict(list)
    key = lambda r: (r["protocol"], r["split"], r["match"], r["game"])
    for (method, split, match, game), steps in groupby(turns, key=key):
        if method != "history":
            continue
        by_kind = defaultdict(list)
        for row in steps:
            by_kind[row["kind"]].append((float(row["role_brier"]), float(row["joint_brier"])))
        for kind, values in by_kind.items():
            grouped[split,kind].append((match, game, len(values), *np.mean(values, axis=0)))
    for (split, kind), samples in grouped.items():
        matches, games, count, baseline, model = zip(*samples, strict=True)
        if len(games) != len(set(games)):
            raise ValueError("不能重复计入同一目标小局")
        change = np.subtract(model, baseline)
        (lo, hi), = paired_bands(matches, change[:, None], draws)
        yield dict(split=split, kind=kind, games=len(games), series=len(set(matches)), turns=sum(count),
                   role=fmean(baseline), joint=fmean(model), delta=change.mean(), low=lo, high=hi)


def rosters(data, draws):
    groups = defaultdict(list)
    for r in data:
        if r["protocol"] == "history":
            groups[r["split"], r["new_five"]].append(r)
    for (split, new), subset in groups.items():
        for item in compared(subset, [("lineup","dynamic"), ("players","dynamic"),
                                      ("hierarchy","lineup")], draws):
            yield dict(split=split, new_five=new, **item)


def band(record):
    if record["low"] is None or record["series"] < 10:
        return f"{record['delta']:+.5f}（小样本）"
    return f"{record['delta']:+.5f} [{record['low']:+.5f}, {record['high']:+.5f}]"


def describe(dest, choice, lineups, stability, main):
    lines = [
        "# 补充复核", "",
        "这批诊断与主检验共用相同的历史局，不能增加独立证据，也不改变预先锁定的模型。"
        "以下差值为新方法减对照。按系列赛配对重抽，少于 10 场的切片只展示点估计。", "",
        "## 已揭示的英雄能否帮助预测下一次选择", "",
        "对照保留手序、全局可用池和参考分路。实验组再加同边与对边的共现权重。"
        "对整张动作分布计算多分类 Brier，双选按无序英雄对评分，未知与空禁也保留。"
        "每种操作先在局内等权平均，再跨局平均。不同操作的候选空间不同，只横向比较同一行。", "",
        "| 样本 | 类型 | 局数 | 轮数 | 分路 Brier ↓ | 加关系 Brier ↓ | 差值与 95% 区间 ↓ |",
        "|---|---|---:|---:|---:|---:|---:|",
    ]
    for r in choice:
        lines.append(f"| {SPLITS[r['split']]} | {KIND[r['kind']]} | {r['games']} | {r['turns']} | "
                     f"{r['role']:.5f} | {r['joint']:.5f} | {band(r)} |")
    lines.extend(["", "这项指标只衡量职业队实际选择的可预测性。对胜负的影响还需看主报告的锁阵增量。", "",
                  "## 同队同赛季五人组合是否见过", "",
                  "每局按参考窗内是否见过所有 KPL 方的当局五人分组。跨赛季、跨队不继承。"
                  "新组合也可能仅由参考窗太短造成，无法断言战队刚换了人。", "",
                  "| 样本 | 五人 | 局 / 系列赛 | 方法 | 对照 | Log Loss 差与 95% 区间 ↓ |",
                  "|---|---|---:|---|---|---:|"])
    for r in lineups:
        status = "有未见组合" if r["new_five"] else "均见过"
        lines.append(f"| {SPLITS[r['split']]} | {status} | {r['games']} / {r['series']} | "
                     f"{NAMES[r['model']]} | {NAMES[r['base']]} | {band(r)} |")
    lines.extend(["", "## 增加后续模拟次数", "",
                  f"每个回放窗口取第一局可回放比赛，用另一组随机数复查。主批每轮 {main:,} 次，"
                  f"本次 {stability[0]['samples']:,} 次。候选和胜率模型均不改变。"
                  "同选率比较两次模拟各自前半样本的首选。近邻短窗与一年方案可能包含同一小局。", "",
                  "| 时间方案 | 类型 | 轮数 | 两次同选 ↑ | 新样本两半同选 ↑ | 自然策略胜率平均绝对变化（百分点）↓ |",
                  "|---|---|---:|---:|---:|---:|"])
    for r in stability:
        name = "一年历史" if r["protocol"] == "history" else "短窗"
        lines.append(f"| {name} | {KIND[r['kind']]} | {r['decisions']} | {r['match']:.1%} | "
                     f"{r['independent_halves']:.1%} | {r['mean_abs_change']*100:.3f} |")
    lines.extend(["", "即使抽样首选稳定，换一套胜率依据也可能改变排序。"
                  "年度总决赛红方双选示例见 [case.json](case.json)，候选概率只用于复核模拟假设。", ""])
    (dest/"report.md").write_text("\n".join(lines), encoding="utf-8")


def review(batch, output, samples):
    if output.exists():
        raise FileExistsError(f"请另选复核输出目录 {output}")
    config = verify_manifest(batch)
    draws = config["draws"]
    output.parent.mkdir(exist_ok=True, parents=True)
    with TemporaryDirectory(dir=output.parent) as temp:
        work = Path(temp)/"checks"
        work.mkdir()
        choice = list(actions(csv_rows(batch/"turns.csv.gz"), draws))
        lineups = list(rosters(read(batch/"evaluation.csv.gz"), draws))
        stability = list(audit(batch, samples))
        write_csv(work/"choice.csv", choice)
        write_csv(work/"lineups.csv", lineups)
        write_csv(work/"stability.csv", stability)
        dump(work/"case.json", inspect(batch, "history", "1054884368_119_1791536354", 6, samples=config["samples"]))
        describe(work, choice, lineups, stability, config["samples"])
        dump(work/"manifest.json", dict(batch_sha256=digest(batch/"manifest.json"), samples=samples,
                                       files={f.name:digest(f) for f in sorted(work.iterdir())}))
        if output.exists():
            raise FileExistsError(output)
        work.rename(output)
    return output


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--batch", type=Path, default=DEFAULT)
    cli.add_argument("--output", type=Path)
    cli.add_argument("--samples", type=int, default=4096)
    args = cli.parse_args()
    print(review(args.batch, args.output or args.batch/"checks", args.samples))
