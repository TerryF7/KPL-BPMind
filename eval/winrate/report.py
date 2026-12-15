"""供分析人员复核的中文报告。所有数字直接取自同批次逐局、逐轮记录。"""

import json
from collections import Counter

from kpl_core.dataset import VERSION

from ..shared.files import csv_rows

PROTOCOLS = {"history": "一年历史", "recent": "同届近 21 天", "transfer": "前一届", "frozen": "短窗"}
SPLITS = {"replication": "复查", "finals": "年总", "development": "短窗开发"}
KIND = {"ban": "Ban", "pick": "单选", "double": "双选"}
STAGES = {"start": "空 BP", "first_bans": "首轮禁用后", "first_pick": "蓝方一抢后",
          "first_picks": "双方各三选", "second_bans": "第二轮禁用后", "red_four": "红方四选后",
          "blue_five": "蓝方五选后", "post": "锁阵"}
NAMES = {"even": "50%", "elo": "Elo", "bt": "固定 BT", "glicko": "Glicko-2", "fast": "14 天 BT",
         "medium": "45 天 BT", "slow": "90 天 BT", "dynamic": "135 天 BT", "tiers": "组别先验",
         "lineup": "整套五人组", "players": "选手分层", "map": "选手 MAP", "hierarchy": "选手及五人组",
         "broad": "长期英雄", "hero": "近期英雄", "priority": "近期热度", "mastery": "短期强度加熟练度",
         "broad_mastery": "长期强度加熟练度", "pairs": "短期独立配对", "latent": "短期低秩",
         "broad_pairs": "长期独立配对", "broad_latent": "长期低秩", "pre": "校准赛前", "post": "锁阵",
         "recent_bt": "近 21 天 BT", "neutral": "只看英雄"}
REASONS = {"interval": "复查的系列赛重抽区间未完全低于零", "annual_log_loss": "年总 Log Loss 上升",
           "annual_brier": "年总 Brier 上升", "majority_events": "改善届数未过半",
           "calibration": "五箱校准误差超过 5%", "average_event": "各届等权未改善",
           "brier": "复查 Brier 未下降", "events": "赛事覆盖不足"}


def delta(row):
    if row["low"] in ("", None):
        return f"{float(row['delta']):+.5f}"
    return (f"{float(row['delta']):+.5f} "
            f"[{float(row['low']):+.5f}, {float(row['high']):+.5f}]")


def render(batch):
    read = lambda name: json.loads((batch / name).read_text())
    gates, locked, simulations = read("gates.json"), read("lock.json"), read("replay.json")
    metrics = list(csv_rows(batch / "metrics.csv"))
    turns = csv_rows(batch / "turn_metrics.csv")
    stages = csv_rows(batch / "stages.csv")
    subs = csv_rows(batch / "slices.csv")
    def compare(protocol, split, model, base):
        return next(r for r in metrics if (r["protocol"], r["split"], r["model"], r["base"]) ==
                    (protocol, split, model, base))

    lines = [f"# KPL 单局胜率和逐手回放 · v{VERSION}", "",
             "## 结论与适用范围", "",
             "胜负部分只评至少一方已有当季 KPL 身份的普通局。采用当局双方五人集合已知的假设，"
             "隐藏本局真实分路和选手所用英雄。胜率以蓝方视角计算。", ""]
    for key, title in (("pre", "赛前模型对近 21 天 BT"), ("post", "锁阵模型对校准赛前")):
        item = gates[key]
        why = "、".join(REASONS[k] for k, ok in item["checks"].items() if not ok)
        decision = "通过预设预测检验" if item["passed"] else f"未通过，{why}"
        lines.append(f"- **{title}** {decision}。")
    lines.extend(["- 逐手结果仅用于策略敏感性分析。真实比赛只观察到一种选择，"
                  "模拟中的优势不能解释为换英雄后真实胜率的提升。", "",
                  "## 主检验", "",
                  "| 样本 | 对照 → 方法 | 局 / 系列赛 | 对照损失 ↓ | 方法损失 ↓ | 差值与 95% 区间 ↓ | Brier ↓ | AUC ↑ |",
                  "|---|---|---:|---:|---:|---:|---:|---:|"])
    for split in ("replication", "finals"):
        for model, base in (("pre", "recent_bt"), ("post", "pre"), ("neutral", "even")):
            r = compare("history", split, model, base)
            lines.append(f"| {SPLITS[split]} | {NAMES[base]} → {NAMES[model]} | {r['games']} / {r['series']} | "
                         f"{float(r['base_loss']):.5f} | {float(r['loss']):.5f} | {delta(r)} | "
                         f"{float(r['brier']):.5f} | {float(r['auc']):.4f} |")
    lines.extend(["", "只看英雄是补充诊断，输入移除队名、五人和蓝红先验，只保留已冻结的阵容增量。"
                  "主检验先比较有战队信息的赛前预测，再单独计算同一局加入 BP 的增量。", "",
                  f"Log Loss 与 Brier 越低越好。差值为方法减对照，按系列赛配对重抽 {gates['draws']:,} 次。"
                  "区间没有校正多重比较或同一战队跨系列赛的相关性。年总已有历次复盘，属于历史回测。", "",
                  "## Phase 7–10 · 相同参考期的逐项对照", "",
                  "下表使用一年历史、2025 至 2026 夏季赛复查集。每一行只与所列方法配对。"
                  "长期项按 135 天半衰期衰减。近期强度看 84 天内的样本，半衰期 21 天，跨届降权。"
                  "比赛服版本未知，热度按距目标日的时长衰减。", "",
                  "| 方法 | 对照 | Log Loss ↓ | 差值与 95% 区间 ↓ | Brier ↓ | 改善届数 ↑ |",
                  "|---|---|---:|---:|---:|---:|"])
    for r in metrics:
        if r["protocol"] != "history" or r["split"] != "replication":
            continue
        if r["model"] in {"pre", "post", "neutral"} or r["base"].startswith("recent_"):
            continue
        lines.append(f"| {NAMES[r['model']]} | {NAMES[r['base']]} | {float(r['loss']):.5f} | "
                     f"{delta(r)} | {float(r['brier']):.5f} | {r['wins']}/{r['events']} |")
    lines.extend(["", "组别先验只在双方组别都有赛前来源且可比较时启用，同组相减为零。"
                  "组内赛不能估计跨组差。下面的分组样本与人员变动切片会重复，不能相加。", "",
                  "| 复查切片 | 局数 | 一年赛前对近 21 天 BT 的损失差 ↓ | 选手对动态 BT 的损失差 ↓ |",
                  "|---|---:|---:|---:|"])
    slices = {(r["dimension"], r["value"], r["model"], r["base"]):r for r in subs
              if r["protocol"] == "history" and r["split"] == "replication"}
    for (dimension, value, model, base), r in slices.items():
        if (model,base) != ("pre","recent_bt") or dimension == "league":
            continue
        desc = {"new_five": {"1":"有未见五人组", "0":"首发组合均见过"},
                "field":{"kpl":"KPL 内战", "mixed":"KPL 对其他战队"}}.get(dimension, {}).get(value, value)
        players = slices[dimension, value, "players", "dynamic"]
        lines.append(f"| {desc} | {r['games']} | {delta(r)} | {delta(players)} |")
    tiers = batch / "tier_metrics.csv"
    if tiers.exists():
        lines.extend(["", "### 赛前已知的上轮 S/A/B 分组", "",
                      "主检验中的 S、A、B 组都是组内比赛。下表另取卡位赛双方的第二轮分组，"
                      "以及季后赛、决赛双方的第三轮分组，只纳入同届双方有记录且上轮组别不同的比赛。"
                      "保持每级 0.20 的对数胜算偏移，不用这些比赛调参。"
                      "各队能晋级到这个赛段本身就经过筛选，样本较小。该诊断不进入主检验。", "",
                      "| 赛段 | 局 / 系列赛 | 动态 BT 损失 ↓ | 加上轮分组 ↓ | 差值与 95% 区间 ↓ |",
                      "|---|---:|---:|---:|---:|"])
        for r in csv_rows(tiers):
            lines.append(f"| {r['stage']} | {r['games']} / {r['series']} | {float(r['base_loss']):.5f} | "
                         f"{float(r['loss']):.5f} | {delta(r)} |")
        lines.extend(["", "逐局分组、公告日期和来源见 [previous_tiers.csv](previous_tiers.csv)。"])
    lines.extend(["", "## Phase 11 · 校准和时间窗口", "",
                  "按赛季用 2019–2022 年训练校准参数，用 2023–2024 年选择阵容项，"
                  "用全部开发期时间外预测重估参数。逐手回放限英雄可加项，另保留含熟练度的锁阵对照。短窗直接沿用同届近 21 天校准。"
                  "各协议目标可能重叠。短窗另核对战报公开时间，其他窗口只核对已完赛。", "",
                  "| 训练范围 | 样本 | 局数 | 赛前损失 ↓ | 锁阵损失 ↓ | 差值与 95% 区间 ↓ | 锁阵 ECE5 ↓ |",
                  "|---|---|---:|---:|---:|---:|---:|"])
    for protocol, name in PROTOCOLS.items():
        for split in ("replication", "finals"):
            r = compare(protocol, split, "post", "pre")
            lines.append(f"| {name} | {SPLITS[split]} | {r['games']} | {float(r['base_loss']):.5f} | "
                         f"{float(r['loss']):.5f} | {delta(r)} | {float(r['ece5']):.2%} |")
    cal = locked["methods"]["history"]["calibration"]
    lines.extend(["", "主协议冻结的校准参数如下。零权重项对预测没有贡献。", "",
                  f"- 赛前蓝方对数胜算为 {cal['intercept']:.4f} + {cal['slope']:.4f} × 选手分层模型对数胜算。",
                  "- 阵容增量按各模型相对其基线的对数胜算差加权，" +
                  "，".join(f"{NAMES[k]}权重 {v:.4f}" for k,v in cal["effects"].items())+"。",
                  "", "## Phase 12 · 逐手回放", ""])
    skipped = Counter()
    for entry in simulations["skipped"].values():
        skipped.update(entry)
    lines.extend([f"共 {simulations['decisions']:,} 条决策记录，包含重叠时间方案。"
                  f"因全局池不明排除 {skipped['pool_unknown']} 局，因缺少同手序参考排除 "
                  f"{skipped['unseen_schedule']} 局。以实际选择逐轮推进，双选同一轮揭示，最后一手枚举。"
                  f"其余每个候选和自然策略各抽 {simulations['samples']} 条后续路径。", "",
                  "| 主回放 | 阶段 | 局数 | Log Loss ↓ | 相对赛前差值与 95% 区间 ↓ | Brier ↓ |",
                  "|---|---|---:|---:|---:|---:|"])
    for r in stages:
        if r["protocol"] == "history" and r["base"] == "pre":
            lines.append(f"| {SPLITS[r['split']]} | {STAGES[r['model']]} | {r['games']} | "
                         f"{float(r['loss']):.5f} | {delta(r)} | {float(r['brier']):.5f} |")
    lines.extend(["", "### 已知全局消耗后，本局禁选还增加了多少预测信息", "",
                  "空 BP 保留阵营、五人、前局英雄消耗及后续策略预期。锁阵对空 BP 的差值可以把"
                  "单纯引入模拟器和前局消耗的变化分开。这是补充诊断，不参与模型选择。", "",
                  "| 样本 | 局数 | 锁阵对空 BP 的损失差与 95% 区间 ↓ |", "|---|---:|---:|"])
    for r in csv_rows(batch / "information.csv"):
        if r["model"] == "post" and r["split"] != "development" and r["sample"] == "all":
            lines.append(f"| {PROTOCOLS[r['protocol']]}·{SPLITS[r['split']]} | {r['games']} | {delta(r)} |")
    lines.extend(["", "### 模拟推荐的稳定性", "",
                  "先在参考策略支持内按条件概率取三个备选。用前一半模拟选最高分，"
                  "用独立后一半估计与参考策略的模型内差异。只比较真实选择的后续预测损失能否降低，"
                  "其余候选没有真实反事实胜负。", "",
                  "| 样本 | 操作 | 轮数 | 真实选择在支持内 | 独立抽样同选 | 改后续策略同选 | 改胜率依据同选 |",
                  "|---|---|---:|---:|---:|---:|---:|"])
    for r in turns:
        if r["split"] == "development":
            continue
        lines.append(f"| {PROTOCOLS[r['protocol']]}·{SPLITS[r['split']]} | {KIND[r['kind']]} | {r['decisions']} | "
                     f"{int(r['covered'])/int(r['decisions']):.1%} | {float(r['stable']):.1%} | "
                     f"{float(r['consistent']):.1%} | {float(r['same_scorer']):.1%} |")
    lines.extend(["", "- 改后续策略时去掉同边和对位权重，保留按轮次和分路选择。"
                  "改胜率依据时复用完全相同的模拟阵容，分别只用近期 BP 热度和长期英雄胜负关联。",
                  "- 支持范围以预测时已有的禁选记录和可匹配分路定义。缺少出场分路的新英雄、"
                  "空禁和历史上未见的分配仍保留在选择 Brier 分母。未知临时禁用无法确证。",
                  "- 逐局概率见 [paths.csv](paths.csv)，逐轮候选见 [turns.csv.gz](turns.csv.gz)，"
                  "策略敏感性见 [turn_metrics.csv](turn_metrics.csv)。",
                  "- 赛前和锁阵配对见 [metrics.csv](metrics.csv)，校准箱见 [calibration.csv](calibration.csv)，"
                  "筛选规则与开发参数见 [lock.json](lock.json)，各项条件见 [gates.json](gates.json)。", ""])
    (batch/"report.md").write_text("\n".join(lines), encoding="utf-8")
