"""在固定的比赛库上离线复算统一报告。所有模型成绩来自已有答卷。"""

from . import ban_probabilities, ban_set, matched_bans, preference, structure
from eval import TASKS, TITLES
from eval.datasets import audit
from eval.datasets.cohorts import cohorts
from eval.datasets.records import roster_coverage
from eval.recommendations import scorecard
from eval.shared.estimates import delta, estimate, fraction, pct, value


def baseline(db, split, batches):
    release = audit.integrity(db)
    audit.verify_evidence(db, batches)
    games = [g for b in batches for g in b.target]
    n = len(games)
    count = audit.coverage(db, games)
    seen = sum(sum(roster_coverage(db, b)) for b in batches)
    issues = sum(len(audit.pool_issues(db, b.reference)) for b in batches)
    base = structure.evaluate(db, split)["overall"]
    wide = preference.evaluate(db, split)
    pool = wide["overall"]
    if base["games"] != n or pool["slots"] != 10*n:
        raise ValueError("阵容或偏好位置分母与赛程不一致")
    lines = [
        f"# KPL 评估 · {TITLES[split]}", "",
        f"发布库 {release['games']:,} 局，{len(batches)} 个窗口，目标 {count['series']} 场 {n} 局。"
        f"目标期手次范围 {count['bounded']}/{count['actions']}，其中精确手次 {count['exact']}/{count['actions']}。"
        "双选不区分同轮先后，模拟题按同队同类动作的固定哈希构造。"
        "比赛服版本未知。模拟前缀不能当作真实手序，偏好与模拟差额不能换算成胜率。", "",
        "— 代表未提供批次或无适用样本。方括号为按系列赛重抽的 95% 区间，另列场对或窗口时按相应单位重抽。"
        "同一留出期重复分析，未增加独立比赛。", "",
        "## 时间、分组和当前五人", "",
        f"参考期同队记录覆盖 {seen}/{10*n} 个当局选手出场位。"
        f"有 {issues} 个参考局含空 Ban 或全局禁用冲突，已从五人禁用集合校准中排除。"
        "当前五人用作条件复盘，未将本局分路和胜负作为推荐输入。", "",
        "| 赛事与赛段 | 参考日期 | 参考局 | 目标日期 | 目标局 |",
        "| --- | --- | ---: | --- | ---: |",
    ]
    for b in batches:
        ref, target = b.reference, b.target
        lines.append(f"| {b.league} {b.stage} | {ref[0].start[:10]} 至 {ref[-1].start[:10]} | {len(ref)} | "
                     f"{target[0].start[:10]} 至 {target[-1].start[:10]} | {len(target)} |")
    lines += [
        "", "## 阵容结构", "",
        f"参考分路至少覆盖 {structure.MIN_SUPPORTED} 人的有 {sum(base['actual_scores'].values())}/{n} 局，"
        f"其中已知位置有冲突的共 {sum(v for k, v in base['actual_scores'].items() if k < 0)} 局。", "",
        f"阵容可比较 {base['assessed']}/{n} 局。跨位置区分率 {estimate(base, 'cross')}，"
        f"同位置平手率 {estimate(base, 'same_tied')}。",
        "", "## 近期职业选择偏好", "",
        f"真实终局遮去一名英雄，对全部 {pool['slots']} 个位置计分。参考期未见 {pool['other']} 个，合并为一类。"
        f"加入搭档前后，Brier 损失从 {value(pool, 'lanes_brier')} 变为 {value(pool, 'partners_brier')}。", "",
        "| 当轮分组 | 局数 | 实际选择在可补位池 / 全部 | 分路热度损失 ↓ | 加搭档损失 ↓ | 对数损失改善 ↑ |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for label, x in [("合计", pool), *wide["by_group"].items()]:
        lines.append(f"| {label} | {x['games']} | {x['inside']}/{x['slots']} | {value(x, 'lanes')} | "
                     f"{value(x, 'partners')} | {delta(x['pair_gain'])} |")
    return lines


def observed(db, split, run, directory):
    raw = ban_set.evaluate(db, split)
    x = raw["overall"]
    lines = ["## 下一局真实禁用集合", "",
             f"第 2 至 5 局开局前预测双方各自五名禁用英雄，不看当局行动。共 {x['games']} 局、"
             f"{x['sides']} 组。参考池未见 {x['missed']}/{x['sides']*5} 个禁用，均计入 Brier。"
             "加消耗的模型单独估计只有对手能选的英雄的权重。", "",
             "| 分组 | 单方组数 | 阵营频率 Brier ↓ | 加消耗 Brier ↓ | 改善 ↑ | 五名全在池内 | 整组对数损失改善 ↑ |",
             "| --- | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for title, group in [("合计", x), *raw["by_group"].items()]:
        b, nll = group["brier"], group["log_loss"]["gain"]
        lines.append(f"| {title} | {group['sides']} | {value(b, 'frequency', 4)} | {value(b, 'depletion', 4)} | "
                     f"{delta(b['gain'], digits=4)} | {nll['n']}/{group['sides']} | {delta(nll, digits=4)} |")
    check = matched_bans.evaluate(db, split)
    matched = check["overall"]
    lines += ["", f"同日 {matched['pairs']} 对系列赛，固定英雄、局号和阵营。{matched['heroes']} 个英雄对照中，"
              f"仅对手可选和双方可选时的禁用比例为 {pct(matched['exclusive']['mean'])} 和 "
              f"{pct(matched['shared']['mean'])}。两者相差 {delta(matched['gap'], points=True)} 个百分点。"
              f"有 {matched['positive']} 对为正，按场对重抽。双向对照不足的局号与阵营组合有 "
              f"{check['missing_direction']} 个。此处测禁用倾向，不能据此判断禁用的胜负收益。"]
    forecast = ban_probabilities.evaluate(db, split, run, directory=directory)
    m = forecast["overall"]
    if m["sides"] + forecast["excluded"] != x["sides"]:
        raise ValueError("概率对照与整组开局数不一致")
    lines += ["", "### 英雄对的条件禁用概率", "",
              f"开局预先配好 {m['pairs']:,} 对英雄。实际只禁一名 {m['scorable']:,} 对，"
              f"两名都禁 {m['both']:,} 对，都未禁 {m['neither']:,} 对。每个单方局面先平均可评英雄对，"
              f"只在 {m['frequency']['n']}/{m['sides']} 组上计算二元 Brier。"
              f"阵营频率 {value(m, 'frequency', 4)}，加消耗 {value(m, 'depletion', 4)}。"
              "量纲与整组 Brier 不同。"]
    if run:
        lines += ["", "| 提供给模型的信息 | 有效交付 ↑ | 二元 Brier ↓ | 相对只给基础概率改善 ↑ | 相对消耗规则改善 ↑ |",
                  "| --- | ---: | ---: | ---: | ---: |",
                  f"| 仅基础概率 | {fraction(m['prior_valid'])} | {value(m, 'prior', 4)} | — | — |",
                  f"| 再给消耗标记 | {fraction(m['context_valid'])} | {value(m, 'context', 4)} | "
                  f"{delta(m['gain'], digits=4)} | {delta(m['over_rule'], digits=4)} |",
                  "", f"失败时回退到基础概率。共同有效的 {m['valid_gain']['n']} 组上，"
                  f"补充消耗标记的改善为 {delta(m['valid_gain'], digits=4)}。"]
    else:
        lines.append("未提供禁用概率批次，未测模型成绩。")
    return lines


def render(db, split, runs, *, directory=None):
    if split not in TITLES or runs.keys() - TASKS.keys():
        raise ValueError("未知的评估划分或答卷类型")
    if any(not name for name in runs.values()):
        raise ValueError("批次名不能为空")
    batches = cohorts(db, split)
    lines = baseline(db, split, batches)
    lines += ["", *observed(db, split, runs.get("ban_probabilities"), directory)]
    lines += ["", *scorecard.render(db, split, batches, runs, directory)]
    return "\n".join(lines)
