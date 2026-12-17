"""从本地发布库提取名称与 ID 对照。只用来消歧，不把历史成绩带进决策。"""

import os
import re
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from functools import lru_cache

from kpl_core import dataset


@dataclass(frozen=True)
class Directory:
    heroes: dict[str, str]
    teams: dict[str, str]
    leagues: dict[str, str]
    players: frozenset[str]


@lru_cache(maxsize=1)
def _read(path):
    with closing(dataset.connect(path)) as db:
        heroes = dict(db.execute("SELECT DISTINCT hero_name, hero_id FROM lineups WHERE hero_name IS NOT NULL"))
        teams = dict(db.execute("SELECT team1_name,team1_id FROM matches UNION SELECT team2_name,team2_id FROM matches"))
        leagues = dict(db.execute("SELECT league_name,league_id FROM leagues"))
        players = frozenset(r[0] for r in db.execute("SELECT DISTINCT player_name FROM lineups WHERE player_name IS NOT NULL"))
    return Directory({name: str(key) for name, key in heroes.items() if name and key},
                     {name: str(key) for name, key in teams.items() if name and key}, leagues, players)


def directory() -> Directory:
    # 纯模拟查询和受限回放不为载入别名表主动下载数据库。
    try:
        if (dataset.RELEASE / dataset.ASSET).is_file() or os.environ.get("KPL_DATASET_PATH"):
            return _read(dataset.resolve_database())
    except (OSError, sqlite3.Error, ValueError):
        pass
    return Directory({}, {}, {}, frozenset())


def explicit(text: str, names: dict[str, str]) -> dict[str, str]:
    """先匹配长名称，避免把“鲁班大师”等完整名称拆开。"""
    remaining = re.sub(r"\s", "", text).casefold()
    remaining = re.sub(r"影响|身影|影像|镜像|镜头|镜面", " ", remaining)
    found = {}
    for name in sorted(names, key=len, reverse=True):
        key = name.casefold()
        if key in remaining:
            found[name] = names[name]
            remaining = remaining.replace(key, " ")
    return found


def team_mentions(text, names):
    found = explicit(text, names)
    for alias in ("AG", "WB", "狼队"):
        if alias in text.upper():
            matches = {name: key for name, key in names.items() if alias in name.upper()}
            if len(matches) == 1:
                found.update(matches)
    return found
