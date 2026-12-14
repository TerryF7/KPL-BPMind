"""赛事表入库和人读摘要。所有输出与来源库分开，整批写完再发布到本地目录。"""

import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

from kpl_core.dataset import SHA256, VERSION, connect

from . import catalog
from .decisions import exposures
from .events import events
from .facts import audit
from .heroes import profiles as hero_profiles
from .models.retrospective import analyze, attach_effects
from .players.profiles import profiles as player_profiles
from .relations import conditional, pairs
from .teams.membership import divisions, memberships
from .teams.strength import profiles as team_profiles


def tables(event, draws=None):
    yield "events", [audit(event)]
    full = draws is not None  # 0 仍要求模型点估计，只有网页路径跳过建模。
    turns = list(exposures(event.games, event.heroes, include_context=full))
    heroes, by_turn, lanes = hero_profiles(event, turns)
    teams, stages = team_profiles(event, draws)
    same, versus = pairs(event)
    review = analyze(event, draws) if full else None
    if full:
        attach_effects(review, heroes, same, versus)
    players, mastery, swaps = player_profiles(event, review)
    yield "heroes", heroes
    yield "allies", same
    yield "opponents", versus
    yield "teams", teams
    yield "players", players
    yield "mastery", mastery
    if not full:
        return
    yield "turns", by_turn
    yield "lanes", lanes
    yield "conditions", conditional(turns)
    yield "stages", stages
    yield "swaps", swaps
    yield "coverage", [
        dict(game=g.id, series_id=g.match, start=g.start, end=g.end, stage=g.stage, number=g.number,
             slots=sum(len(t.heroes) if t.kind == "pick" else 1 for t in g.turns),
             pool_known=g.pool_known, timed=g.timed, version=g.version,
             blue_kpl=g.teams[0].kpl, red_kpl=g.teams[1].kpl,
             blue_known=g.teams[0].known, red_known=g.teams[1].known,
             blue_team=g.teams[0].id if g.teams[0].kpl else None,
             red_team=g.teams[1].id if g.teams[1].kpl else None)
        for g in event.games
    ]


# 明确键和可空列类型，即使仅分析一届且没有换人，表结构仍然相同。
_KEYS = {
    "events": "", "coverage": "game", "heroes": "hero", "turns": "ban_slots turn hero",
    "lanes": "hero lane", "conditions": "ban_slots turn context trigger hero",
    "allies": "hero partner", "opponents": "hero opponent", "teams": "team",
    "stages": "", "players": "team player", "mastery": "team player hero lane",
    "swaps": "team core player_a player_b",
}
_TEXT = set("""name start end game series_id stage version hero kind context trigger lane partner opponent
               support team blue_team red_team component division rival_division player main_lane same_appearances core
               player_a player_b""".split())
_REAL = set("""pick_rate ban_rate bp_rate win_rate first_rate adjusted p05 p95 rate other_rate diff
               p_partner_given_hero p_hero_given_partner lift later_win_rate series_win_rate kpl_schedule
               bt neutral_vs_zero effective_pool relative_to_peers on_field_delta usage lane_usage_others
               usage_smoothed conditional_usage expected_wins shrunk_delta adjusted_a_minus_b""".split())


def append_rows(db, league, table, rows):
    entries = iter(rows)
    first = next(entries, None)
    if first is None and table != "swaps":
        return
    columns = list(first) if first else [
        "team", "core", "player_a", "player_b", "games_a", "games_b", "series_a",
        "series_b", "wins_a", "wins_b", "adjusted_a_minus_b", "p05", "p95"]
    fields = ['league TEXT NOT NULL']
    for name in columns:
        kind = "TEXT" if name in _TEXT else "REAL" if name in _REAL else "INTEGER"
        fields.append(f'"{name}" {kind}')
    if table != "stages":
        key = ", ".join(["league", *_KEYS[table].split()])
        fields.append(f"PRIMARY KEY ({key})")
    suffix = " STRICT" if table == "stages" else " STRICT, WITHOUT ROWID"
    db.execute(f'CREATE TABLE IF NOT EXISTS "{table}" ({", ".join(fields)}){suffix}')
    if first:
        sql = f'INSERT INTO "{table}" VALUES (?{", ?" * len(columns)})'
        db.execute(sql, (league, *first.values()))
        db.executemany(sql, ((league, *row.values()) for row in entries))


def _evidence(source, db):
    db.execute("""CREATE TABLE season_kpl(
        year INTEGER, team TEXT, first_start TEXT, PRIMARY KEY(year,team)) STRICT""")
    db.execute("""CREATE TABLE group_sources(
        league TEXT, stage TEXT, team TEXT, division TEXT, published TEXT, url TEXT,
        PRIMARY KEY(league,stage,team)) STRICT""")
    selected = dict(db.execute("SELECT league, year FROM events"))
    db.executemany("INSERT INTO season_kpl VALUES (?,?,?)", [
        (year, team, date) for (year, team), date in memberships(source).items()
        if year in selected.values()
    ])
    db.executemany("INSERT INTO group_sources VALUES (?,?,?,?,?,?)", [
        (*key, *value) for key, value in divisions().items() if key[0] in selected
    ])
    db.commit()


def _card(db, code):
    event = db.execute("SELECT * FROM events WHERE league=?", (code,)).fetchone()
    teams = db.execute("SELECT * FROM teams WHERE league=? ORDER BY bt DESC", (code,)).fetchall()
    heroes = db.execute("SELECT * FROM heroes WHERE league=? ORDER BY bp_rate DESC, hero LIMIT 10", (code,))
    players = db.execute("""
        SELECT sum(same_count>1), sum(contrasts>0) FROM players WHERE league=?
    """, (code,)).fetchone()
    lines = [
        f"## {event['name']}（{code}）", "",
        f"{event['start']} 至 {event['end']}，{event['series']} 场，普通局 {event['regular']}，巅峰对决 {event['blind']}。"
        f"可还原全局池 {event['pool_known']} 局，时间异常 {event['invalid_time_series']} 场。"
        f"有分组证据 {event['grouped']} 局。", "",
        "### BP 率前十", "", "| 英雄 | 禁 | 选 | BP 率 | 胜 / 选 | 可一抢时拿到 |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for h in heroes:
        win = f"{h['wins']}/{h['picks']}" if h["picks"] else "—"
        first = f"{h['eligible_first_picks']}/{h['available_first']}" if h["available_first"] else "—"
        lines.append(f"| {h['name']} | {h['bans']} | {h['picks']} | {h['bp_rate']:.1%} | {win} | {first} |")
    lines += ["", "### 条件选择", "",
              "下面只列两组选择倾向差异较大的例子，两侧分母至少 15 局。分母只含该英雄仍可选的同轮局面。", ""]
    for context, label in (("own", "己方"), ("enemy", "对方")):
        row = db.execute("""
            SELECT a.name, b.name, c.turn, c.chosen, c.available, c.other_chosen, c.other_available
              FROM conditions c JOIN heroes a ON a.league=c.league AND a.hero=c.trigger
                   JOIN heroes b ON b.league=c.league AND b.hero=c.hero
             WHERE c.league=? AND c.context=? AND c.available>=15 AND c.other_available>=15
               AND c.diff>0 ORDER BY c.diff DESC, c.available DESC, c.trigger, c.hero LIMIT 1
        """, (code, context)).fetchone()
        if row:
            a, b, turn, k, n, base, m = row
            lines.append(f"- 第 {turn} 轮，{label}已拿{a}时选{b} {k}/{n}，未拿时 {base}/{m}。")
        else:
            lines.append(f"- {label}已选条件的证据不足。")
    lines += ["", "### KPL 队伍与选手", "",
              f"{event['kpl_players']} 名队内选手中，{players[0]} 人和队友出场记录完全一致。"
              f"{players[1]} 人有满足样本门槛的固定四人替换对照。", "",
              "| 队伍 | 小局胜 / 局 | 对非 KPL | 五人组数 | BT | 90% 稳定区间 |",
              "|---|---:|---:|---:|---:|---:|"]
    for team in teams:
        span = f"[{team['p05']:+.2f}, {team['p95']:+.2f}]" if team["p05"] is not None else "—"
        lines.append(f"| {team['name']} | {team['wins']}/{team['games']} | {team['vs_other']} | "
                     f"{team['rosters']} | {team['bt']:+.2f} | {span} |")
    return lines + [""]


def summary(db, draws):
    db.row_factory = sqlite3.Row
    records = db.execute("SELECT * FROM events ORDER BY start").fetchall()

    def total(key):
        return sum(e[key] for e in records)

    lines = [
        "# 赛事复盘", "",
        f"KPL-Dataset v{VERSION}，{len(records)} 届赛事、{total('series'):,} 场系列赛、"
        f"{total('games'):,} 局。按赛事年份统计，数据范围以发布库实际收录为准。", "",
        f"- 英雄覆盖全部队伍。普通局 {total('regular'):,} 局，巅峰对决 {total('blind')} 局。"
        f"其中 {total('regular') - total('pool_known')} 局普通 BP 的全局池不确定，只作无条件统计和终局建模。",
        f"- 战队和选手只列当赛季参加 KPL 春、夏、秋季联赛的队伍，含杯赛对非 KPL 队的 {total('kpl_vs_other')} 局。"
        f"另有 {total('other_vs_other')} 局双方均非 KPL。",
        "- 涉及战队或选手的统计使用赛季身份。不同赛季、队伍间不按姓名合并。",
        f"- 比赛服版本已知 {total('version_known')} 局。时间异常 {total('invalid_time_series')} 场，均保留在复盘中。",
        f"- 战队 BT 是校正阵营与对手后的对数胜算，零为模型基准，按整场重抽 {draws} 次。"
        "不同赛事、没有交手路径的队伍不宜直接比较。",
        "- 同轮双选无手内顺序。英雄条件选择仅描述偏好，对位与搭配的胜负关联见数据库，均不能解释为因果。",
        "- 赛后同届统计不可当作当时已知的推荐依据。", "",
    ]
    if any(e["league"] == "202100201" for e in records):
        lines += ["2021 KPL 春季赛补录 4 场共 21 局，以战报键关联。无完赛时间，纳入复盘，排除在时间外验证之外。", ""]
    for e in records:
        lines.extend(_card(db, e["league"]))
    return "\n".join(lines)


def build(output: Path, league=None, draws=500):
    if output.exists():
        raise FileExistsError(f"结果目录已存在，请换用其他 --output 路径 {output}")
    if draws < 0:
        raise ValueError("重抽次数不能为负")
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as tmp:
        batch = Path(tmp) / "report"
        batch.mkdir()
        with closing(connect()) as source, closing(sqlite3.connect(batch / "events.sqlite3")) as db:
            db.execute("""CREATE TABLE source(version TEXT, sha256 TEXT, draws INTEGER, analytics_version INTEGER,
                          model_version INTEGER, scope TEXT, generated_at TEXT) STRICT""")
            db.execute("INSERT INTO source VALUES (?,?,?,?,?,?,?)",
                       (VERSION, SHA256, draws, catalog.ANALYTICS_VERSION, catalog.MODEL_VERSION,
                        league or catalog.ALL_EVENTS, datetime.now(timezone.utc).isoformat()))
            for event in events(source, league):
                for name, rows in tables(event, draws):
                    append_rows(db, event.id, name, rows)
                db.commit()
                print(f"{event.id} {event.name} {len(event.games)} 局", flush=True)
            _evidence(source, db)
            if db.execute("PRAGMA quick_check").fetchone() != ("ok",):
                raise ValueError("输出库未通过一致性检查")
            (batch / "summary.md").write_text(summary(db, draws), encoding="utf-8")
        batch.rename(output)
