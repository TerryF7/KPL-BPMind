"""赛季名单可做回顾。预测另用当时已在 KPL 赛程中出场的队伍。"""

import csv
from pathlib import Path


def memberships(db):
    starts = {}
    for year, name, first, second, start in db.execute("""
        SELECT l.year, l.league_name, m.team1_id, m.team2_id, m.start_time
          FROM matches m JOIN leagues l USING (league_id)
         WHERE l.league_name LIKE '%KPL%'
         ORDER BY m.start_time
    """):
        if any(season in name for season in ("春季赛", "夏季赛", "秋季赛")):
            for team in (first, second):
                if team is not None:
                    starts.setdefault((year, team), start)
    return starts


def divisions():
    groups = {}
    with Path(__file__).with_name("groups.csv").open(encoding="utf-8", newline="") as stream:
        for row in csv.DictReader(stream):
            for team in row["teams"].split():
                key = row["league"], row["stage"], team
                if key in groups or not row["source"]:
                    raise ValueError(f"分组证据冲突或无来源 {key}")
                groups[key] = row["division"], row["published_on"], row["source"]
    return groups
