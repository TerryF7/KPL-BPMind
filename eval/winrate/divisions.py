"""补充诊断。沿用上一轮可核实的分组，避免当轮全为同组时隐藏跨组偏差。"""

from collections import defaultdict
from dataclasses import replace

from scipy.special import expit, logit

from analytics.models.strength import Fixture
from analytics.teams.membership import divisions

from ..shared.files import write_csv
from .metrics import compared
from .records import read
from .schedule import schedule

# 只把卡位赛和季后赛与同届相邻常规赛轮次关联，不把旧分组认作新赛段的官方分组。
PREVIOUS = {"卡位赛": "常规赛第二轮", "季后赛": "常规赛第三轮", "决赛": "常规赛第三轮"}


def evidence(game, sources):
    stage = PREVIOUS.get(game.stage)
    if not stage or not all(side.known for side in game.teams):
        return None
    prior = [sources.get((game.league, stage, side.id)) for side in game.teams]
    if not all(row and row[1] < game.day and row[0] in ("S", "A", "B") for row in prior):
        return None
    groups = tuple(row[0] for row in prior)
    fixture = replace(Fixture.before(game), groups=groups)
    if not fixture.tier_gap:
        return None
    return dict(stage=game.stage, prior_stage=stage, blue=groups[0], red=groups[1], gap=fixture.tier_gap,
                published=max(row[1] for row in prior), source_blue=prior[0][2], source_red=prior[1][2])


def audit(batch, draws, windows=None):
    sources = divisions()
    scores = {r["game"]: r for r in read(batch / "evaluation.csv.gz")
              if r["protocol"] == "history" and r["split"] == "replication"}
    groups = defaultdict(list)
    rows = []
    for w in windows if windows is not None else schedule():
        if w.protocol != "history" or w.split != "replication":
            continue
        for g in w.target:
            extra = evidence(g, sources)
            if not extra:
                continue
            s = scores[g.id]
            base = s["dynamic"]
            p = float(expit(logit(base) + .20 * extra["gap"]))
            row = {key:s[key] for key in ("league", "window", "match", "day", "game", "outcome")}
            row.update(**extra, dynamic=base, previous_tier=p)
            rows.append(row)
            subset = "卡位赛" if g.stage == "卡位赛" else "季后赛与决赛"
            groups[subset].append(row)
    if not rows:
        return []
    stats = []
    for stage, selected in groups.items():
        metric, = compared(selected, [("previous_tier", "dynamic")], draws)
        stats.append(dict(stage=stage, **metric))
    write_csv(batch/"previous_tiers.csv", rows)
    write_csv(batch/"tier_metrics.csv", stats)
    return stats
