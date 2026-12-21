"""仅在明确指定模拟阵营时查询该战队的近期英雄池。"""

import re

from ..history.advice import HALF_LIFE, pool, season_for
from ..history.temporal import label
from ..schemas import Context


def team_pool(position: Context, question: str) -> str | None:
    match = re.fullmatch(r"(蓝方|红方|我方|对方)(?:战队|的)?(?:选手([\w·]{1,24}?)的?)?(?:英雄池|常用英雄|偏好)[。?？]?",
                         re.sub(r"\s+", "", question))
    if not match:
        return None
    ref = position.bp_reference
    if not ref or not ref.uses_season:
        return "当前局面没有可使用的近期参考范围。"
    blue = {"蓝方": True, "红方": False, "我方": position.side == "blue", "对方": position.side != "blue"}
    team = position.blue_team_id if blue[match[1]] else position.red_team_id
    if not team:
        return "请先在模拟器中选择对应战队。"
    data = season_for(ref)
    if data is None:
        return "近期赛事数据暂不可用。"
    player = match[2]
    rows = pool(data, team, player)
    if not rows:
        return "参考期未匹配到该战队或选手的出场记录。"
    header = (f"{data.teams[team]} · {data.start or ref.since} 至 {ref.decision_date} 前的普通局，"
              f"按 {HALF_LIFE} 天半衰期排序，展示前 {min(10, len(rows))} 项。局数未加权，不代表本场首发。")
    lines = [header]
    for row in rows[:10]:
        note = " · " + label(row["evidence"]) if row["evidence"] else ""
        lines.append(f"{row['player']} · {row['hero']}（{row['lane']}）{row['games']} 局{note}")
    return "\n".join(lines)
