"""按届导出网页所需的统计字段。开发服务器和 Pages 构建共用同一份投影。"""

import json
import re
import subprocess
import sys
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT / "backend"))

from bpmind.dataset import SHA256, VERSION, connect

REPORTS = ROOT / "data/analytics"


def web_snapshot():
    """复用同版全量报告。网页不使用重抽区间，快速结果单独缓存。"""
    full = REPORTS / f"v{VERSION}-2020-onward/events.sqlite3"
    if full.is_file():
        return full
    output = REPORTS / f"web-v{VERSION}"
    path = output / "events.sqlite3"
    if not path.is_file():
        subprocess.run(
            ["uv", "run", "--locked", "--group", "analytics", "python", "-m", "analytics",
             "--draws", "0", "--output", str(output)],
            cwd=ROOT, stdout=sys.stderr, check=True,
        )
    return path


def detail(db, league):
    def rows(sql):
        return [dict(row) for row in db.execute(sql, (league,))]

    return dict(
        heroes=rows("""SELECT hero, name, picks, bans, wins, blue_picks, first_picks, eligible_first_picks,
                              available_first, blind_picks, blind_wins
                       FROM heroes WHERE league=? ORDER BY picks+bans DESC, picks DESC, hero"""),
        teams=rows("""SELECT team, name, games, wins, series, series_wins, rosters, changes_in_series
                      FROM teams WHERE league=? ORDER BY win_rate DESC, games DESC, team"""),
        players=rows("""SELECT team, player, main_lane, games, wins, regular, pool_size, effective_pool
                        FROM players WHERE league=? ORDER BY games DESC, wins DESC, team, player"""),
        mastery=rows("""SELECT team, player, hero, lane, games, wins FROM mastery
                        WHERE league=? ORDER BY games DESC, wins DESC, hero"""),
        # 每对只发一次。对方胜局由这对英雄的交手局数减去本方胜局得到。
        allies=list(map(tuple, db.execute(
            "SELECT hero, partner, games, wins FROM allies WHERE league=?", (league,)))),
        opponents=list(map(tuple, db.execute(
            "SELECT hero, opponent, games, wins FROM opponents WHERE league=? AND hero<opponent", (league,)))),
    )


def event_index(db, release):
    scores = {league: (series, games, blue) for league, series, games, blue in release.execute("""
        SELECT league_id, count(DISTINCT match_key), count(*), sum(win_camp=1)
          FROM games JOIN matches USING(match_key) JOIN leagues USING(league_id)
         WHERE year>=2020 AND win_camp IN (1,2) GROUP BY league_id
    """)}
    events = []
    for row in db.execute("""
        SELECT league, name, start, end, series, games, regular, blind, entrants, pool_known,
               kpl_teams, kpl_players, hero_count, invalid_time_series
          FROM events WHERE year>=2020 ORDER BY start DESC, league
    """):
        code = row["league"]
        score = scores.pop(code, None)
        if not re.fullmatch(r"[0-9]+", code) or not score or score[:2] != (row["series"], row["games"]):
            raise ValueError(f"赛事 {code} 的场局数与发布库不符")
        events.append(dict(row, blue=score[2]))
    if scores or not events:
        raise ValueError("赛事报告不完整，请使用全量复盘库")
    return events


def read(key, path=None):
    with closing(connect(path if path is not None else web_snapshot())) as db:
        if db.execute("SELECT 1 FROM source WHERE version=? AND sha256=?", (VERSION, SHA256)).fetchone() is None:
            raise ValueError(f"复盘库与 KPL-Dataset v{VERSION} 版本或来源摘要不符")
        if key not in ("index", "all"):
            present = db.execute("SELECT 1 FROM events WHERE league=? AND year>=2020", (key,)).fetchone()
            return detail(db, key) if present else None
        with closing(connect()) as release:
            events = event_index(db, release)
        if key == "index":
            return events
        return {"index": events, **{e["league"]: detail(db, e["league"]) for e in events}}


if __name__ == "__main__":
    key, = sys.argv[1:]
    print(json.dumps(read(key), ensure_ascii=False, separators=(",", ":"), allow_nan=False))
