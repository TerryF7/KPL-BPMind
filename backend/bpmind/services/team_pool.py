"""仅在明确指定模拟阵营时查询该战队的全年英雄池。"""

import re
import sqlite3

from ..history.advice import HALF_LIFE, pool, season
from ..schemas import Context


def team_pool(position: Context, question: str) -> str | None:
    match = re.fullmatch(r"(蓝方|红方|我方|对方)(?:战队|的)?(?:选手([\w·]{1,24}?)的?)?(?:英雄池|常用英雄|偏好)[。?？]?",
                         re.sub(r"\s+", "", question))
    if not match:
        return None
    ref = position.bp_reference
    if not ref or ref.start or ref.before or ref.league_id or ref.match_ids:
        return "当前局面没有可使用的全年参考范围。"
    blue = {"蓝方": True, "红方": False, "我方": position.side == "blue", "对方": position.side != "blue"}
    team = position.blue_team_id if blue[match[1]] else position.red_team_id
    if not team:
        return "请先在模拟器中选择对应战队。"
    try:
        data = season(ref.cutoff)
    except (ImportError, OSError, sqlite3.Error, ValueError, KeyError):
        return "全年赛事数据暂不可用。"
    player = match[2]
    rows = pool(data, team, player)
    if not rows:
        return "全年参考期未匹配到该战队或选手的出场记录。"
    header = (f"{data.teams[team]} · {ref.cutoff.year} 年初至 {ref.decision_date} 前的普通局，"
              f"按 {HALF_LIFE} 天半衰期排序，展示前 {min(10, len(rows))} 项。局数未加权，不代表本场首发。")
    return "\n".join([header, *(f"{r['player']} · {r['hero']}（{r['lane']}）{r['games']} 局" for r in rows[:10])])
