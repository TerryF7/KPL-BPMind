"""整届复盘。按问题复用或生成基础统计和单届报告，不供本手推荐调用。"""

import re
import sqlite3
from contextlib import closing
from datetime import datetime
from time import perf_counter
from zoneinfo import ZoneInfo

from kpl_core.dataset import VERSION, connect

from ..schemas import AnalyticsEvidence, AnalyticsFact, EventReview, HeroReview, PairReview, PlayerReview, TeamReview
from ..services.telemetry import elapsed, record
from . import reports


class LookupProblem(ValueError):
    """可直接给教练展示的范围、实体或数据问题。"""


class EntityNotFound(LookupProblem):
    """没有匹配项。多义名称仍须用户澄清。"""

    def __init__(self, message: str, name: str):
        super().__init__(message)
        self.name = name


def _snapshots():
    from analytics import catalog, web

    yield from catalog.full_candidates()
    path = web.snapshot_path()
    if not path.is_file():
        start = perf_counter()
        record("analytics_init", "running", kind="context")
        try:
            # 在查询工作线程内使用后端的分析依赖，不启动额外模型或修改运行环境。
            path = web.web_snapshot(in_process=True)
        except (ImportError, OSError, sqlite3.Error, ValueError, RuntimeError, KeyError) as exc:
            record("analytics_init", "failed", kind="context", ms=elapsed(start), reason="storage")
            raise LookupProblem("赛事基础统计初始化失败，请检查分析依赖和本地数据后重试。") from exc
        record("analytics_init", "ok", kind="context", ms=elapsed(start))
    yield path, "web"


def _validate(db, kind):
    from analytics import catalog, web

    if kind == "web":
        web.check_source(db)
    else:
        catalog.check_report(db)
    return reports.check_tables(db, full=kind == "full")


def _normalized(text):
    return re.sub(r"\s|王者荣耀|kpl|年(?!度)", "", text.casefold().replace("年总", "年度总决赛"))


def _family(name):
    return re.sub(r"^20\d{2}", "", _normalized(name))


def _select_event(events, requested, relative=None, anchor=None):
    if requested == "multiple":
        raise LookupProblem("请一次指定一届赛事，避免混合不同届次的样本。")
    if relative == "previous" and not requested and not anchor:
        raise LookupProblem("请先指定参照赛事，例如 2026 年 KPL 夏季赛，再查询上一届。")
    matches = events
    if requested:
        key = _normalized(requested)
        exact = [r for r in events if requested == r[0] or key == _normalized(r[1])]
        family = [r for r in events if key == _family(r[1])]
        matches = exact or family or [r for r in events if key and key in _normalized(r[1])]
        if len(matches) > 1 and (not relative or not family):
            raise LookupProblem("请指定一届赛事，例如" + "、".join(r[1] for r in matches[:3]) + "。")
    if not matches:
        raise LookupProblem("未找到指定的已结束赛事，请核对年份和赛事名。")
    if relative != "previous":
        return matches[0]

    # 上一届按同类赛事的完赛时间判断，不能按 ID 减一或跨到其他杯赛、季前赛。
    base = matches[0]
    if anchor and requested and not requested.startswith("20"):
        base = next((r for r in events if r[0] == anchor), None)
        if base is None or _family(base[1]) != _family(matches[0][1]):
            raise LookupProblem("请明确上一届所参照的赛事和年份。")
    earlier = next((r for r in events if r[2] < base[2] and _family(r[1]) == _family(base[1])), None)
    if not earlier:
        raise LookupProblem(f"未找到{base[1]}的上一届已结束赛事。")
    return earlier


def _event(release, requested, relative=None, anchor=None):
    # 即使报告漏届，也不能把上一届冒充最新一届。
    today = datetime.now(ZoneInfo("Asia/Shanghai")).date().isoformat()
    events = release.execute("""
        SELECT league_id, league_name, end_time FROM leagues
        WHERE status=2 AND date(end_time)<? ORDER BY end_time DESC, league_id DESC
    """, (today,)).fetchall()
    league, name, _ = _select_event(events, requested, relative, anchor)
    counts = release.execute("""
        SELECT count(DISTINCT match_key), count(*), sum(win_camp=1)
        FROM games JOIN matches USING(match_key) WHERE league_id=? AND win_camp IN (1,2)
    """, (league,)).fetchone()
    return league, name, counts


class Report:
    def __init__(self, db, event, blue, call_id, tables, *, draws=None):
        self.db, self.event, self.blue = db, event, blue
        self.league = event["league"]
        self.tables = tables
        self.draws = draws
        self.result = AnalyticsEvidence(callId=call_id, leagueId=self.league, league=event["name"],
                                        sourceVersion=VERSION, facts=[], notes=["整届复盘，比赛服版本未知。"])

    def rows(self, sql, *args):
        return [dict(row) for row in self.db.execute(sql, (self.league, *args))]

    def fact(self, label, value):
        self.result.facts.append(AnalyticsFact(label=label, value=str(value) if value is not None else "证据不足"))

    def rate(self, label, hits, total):
        value = f"{hits}/{total}（{hits / total:.1%}）" if total else "无有效分母"
        self.result.facts.append(AnalyticsFact(label=label, value=value, numerator=hits, denominator=total))

    def entity(self, kind, text):
        # 仅允许内部指定的两类实体，不接受模型给的表名或 SQL。
        sql = {"英雄": "SELECT hero AS id,name FROM heroes WHERE league=?",
               "战队": "SELECT team AS id,name FROM teams WHERE league=?"}[kind]
        rows = self.rows(sql)
        key = re.sub(r"\s", "", text).casefold()
        matches = [r for r in rows if key in (r["id"], r["name"].casefold())]
        if not matches and kind == "战队" and len(key) >= 2:
            matches = [r for r in rows if key in r["name"].casefold()]
        if len(matches) != 1:
            message = f"请核对{self.result.league}的{kind}全名或 ID，当前无法唯一匹配。"
            if not matches:
                raise EntityNotFound(message, text)
            raise LookupProblem(message)
        return matches[0]["id"], matches[0]["name"]

    def overview(self):
        self.result.scope = EventReview(leagueId=self.league, topic="event")
        e = self.event
        self.fact("系列赛", e["series"])
        self.fact("普通局", e["regular"])
        self.fact("巅峰对决", e["blind"])
        self.rate("蓝方胜率（含巅峰）", self.blue, e["games"])
        self.rate("红方胜率（含巅峰）", e["games"] - self.blue, e["games"])

    def hero(self, hero, turn):
        if hero is None:
            self.result.scope = HeroReview(leagueId=self.league, topic="hero")
            for h in self.rows("""SELECT * FROM heroes WHERE league=?
                    ORDER BY picks+bans DESC, picks DESC, hero LIMIT 10"""):
                self.rate(h["name"] + " 普通局 BP 率", h["picks"] + h["bans"], self.event["regular"])
            self.result.notes.append("按普通局禁选次数列出前十名。")
            return
        hid, name = self.entity("英雄", hero)
        self.result.scope = HeroReview(leagueId=self.league, topic="hero", hero=hid, turn=turn)
        h, = self.rows("SELECT * FROM heroes WHERE league=? AND hero=?", hid)
        self.rate(name + " 普通局 BP 率", h["picks"] + h["bans"], self.event["regular"])
        self.fact(name + " 选用 / 禁用", f"{h['picks']} / {h['bans']}")
        self.rate(name + " 普通局胜率", h["wins"], h["picks"])
        self.rate("蓝方可一抢时选用" + name, h["eligible_first_picks"], h["available_first"])
        self.rate("巅峰对决胜率（按单方出场）", h["blind_wins"], h["blind_picks"])
        if "lanes" in self.tables:
            for row in self.rows("SELECT * FROM lanes WHERE league=? AND hero=? ORDER BY games DESC", hid):
                self.rate(row["lane"] + " 出场占比", row["games"], h["picks"])
        if turn is not None and "turns" in self.tables:
            rows = self.rows("SELECT * FROM turns WHERE league=? AND hero=? AND turn=?", hid, turn)
            if not rows:
                self.result.notes.append("该轮无可核对的机会记录。")
            for t in rows:
                self.rate(f"{t['ban_slots'] + 10} 手制第 {turn} 轮 {t['kind']} 机会",
                          t["chosen"], t["available"])
        if self.draws is not None:
            self.fact(name + " 校正关联（对数胜算）", _coefficient(h, "adjusted"))

    def relations(self, trigger, candidate, context, turn):
        anchor, name = self.entity("英雄", trigger)
        other = self.entity("英雄", candidate)[0] if candidate else None
        if other == anchor:
            raise LookupProblem("普通局关系需要两名不同的英雄。")
        self.result.scope = PairReview(leagueId=self.league, topic="relations", trigger=anchor,
                                       candidate=other, context=context, turn=turn)
        self.result.notes.append("普通局。条件频率仅比较同轮候选仍可选的局，双选无先后。共现与胜负均不能证明克制。")
        if "conditions" in self.tables:
            rows = self.rows("""
                SELECT c.*, h.name FROM conditions c JOIN heroes h USING(league,hero)
                WHERE c.league=? AND c.trigger=? AND c.context=?
                  AND (? IS NULL OR c.hero=?) AND (? IS NULL OR c.turn=?)
                ORDER BY c.chosen DESC, c.available DESC, c.turn, c.hero LIMIT 8
            """, anchor, context, other, other, turn, turn)
            side = "己方" if context == "own" else "对方"
            for row in rows:
                camp = "蓝" if row["camp"] == 1 else "红"
                label = f"第 {row['turn']} 轮{camp}方选{row['name']}"
                self.rate(f"{side}已选{name}，{label}", row["chosen"], row["available"])
                self.rate(f"{side}未选{name}，{label}", row["other_chosen"], row["other_available"])
            if not rows:
                self.result.notes.append("未找到相应的条件选择记录。")
            if not other and len(rows) == 8:
                self.result.notes.append("条件选择按命中次数最多列八项。")
        if context == "own":
            pairs = self.rows("""
                SELECT a.*, h.name FROM allies a JOIN heroes h ON h.league=a.league
                    AND h.hero=CASE WHEN a.hero=?2 THEN a.partner ELSE a.hero END
                WHERE a.league=?1 AND ?2 IN (a.hero,a.partner) AND (?3 IS NULL OR h.hero=?3)
                ORDER BY a.games DESC,h.hero LIMIT 5""", anchor, other)
        else:
            pairs = self.rows("""
                SELECT o.*, h.name FROM opponents o JOIN heroes h USING(league,hero)
                WHERE o.league=? AND o.opponent=? AND (? IS NULL OR o.hero=?)
                ORDER BY o.games DESC,h.hero LIMIT 5""", anchor, other, other)
        for row in pairs:
            label = row["name"] + (" 搭配 " if context == "own" else " 对阵 ") + name
            self.rate(label + " 胜率", row["wins"], row["games"])
            if context == "enemy":
                self.rate(label + " 后选胜率", row["later_wins"], row["picked_later"])
            if (other or self.draws is not None) and "adjusted" in row:
                self.fact(label + " 校正关联（对数胜算）", _coefficient(row, "adjusted"))
        if not pairs:
            self.result.notes.append("无对应交手或搭档记录。")
        elif not other:
            self.result.notes.append("胜负按实际同局次数最多列五项。")

    def team(self, team):
        tid, name = self.entity("战队", team)
        self.result.scope = TeamReview(leagueId=self.league, topic="team", team=tid)
        row, = self.rows("SELECT * FROM teams WHERE league=? AND team=?", tid)
        self.rate(name + " 系列赛胜率", row["series_wins"], row["series"])
        self.rate(name + " 小局胜率（含巅峰）", row["wins"], row["games"])
        self.fact("五人组数", row["rosters"])
        self.fact("系列赛内换人", row["changes_in_series"])
        if "bt" in row:
            self.fact("对手校正 BT（对数胜算）", _coefficient(row, "bt"))
            self.result.notes.append("BT 仅在同届有交手路径的队伍之间比较。")
        if "stages" in self.tables:
            for stage in self.rows("""SELECT stage,sum(wins) AS wins,sum(games) AS games
                          FROM stages WHERE league=? AND team=? GROUP BY stage ORDER BY stage""", tid):
                self.rate(stage["stage"] + " 小局胜率", stage["wins"], stage["games"])

    def player(self, player, team, hero):
        tid = self.entity("战队", team)[0] if team else None
        people = self.rows("""SELECT p.*,t.name FROM players p JOIN teams t USING(league,team)
                         WHERE league=? AND p.player=? COLLATE NOCASE AND (? IS NULL OR team=?)""",
                           player, tid, tid)
        if len(people) != 1:
            message = f"请核对{self.result.league}的选手名并指定所属战队，当前无法唯一匹配。"
            if not people:
                raise EntityNotFound(message, player)
            raise LookupProblem(message)
        p, = people
        self.fact(p["name"] + " · " + p["player"], p["main_lane"])
        self.rate("出场小局胜率（含巅峰）", p["wins"], p["games"])
        self.fact("普通局英雄池", p["pool_size"])
        hid = self.entity("英雄", hero)[0] if hero else None
        self.result.scope = PlayerReview(leagueId=self.league, topic="player", team=p["team"],
                                         player=p["player"], hero=hid)
        rows = self.rows("""SELECT m.*, h.name FROM mastery m JOIN heroes h USING(league,hero)
                        WHERE league=? AND m.team=? AND m.player=? AND (? IS NULL OR m.hero=?)
                        ORDER BY games DESC, m.hero, lane LIMIT 10""", p["team"], p["player"], hid, hid)
        for row in rows:
            label = row["name"] + " · " + row["lane"]
            self.rate(label + " 胜率", row["wins"], row["games"])
            if row.get("available") is not None:
                self.rate(label + " 有机会时选用", row["chosen"], row["available"])
        if not rows:
            self.result.notes.append("没有匹配的普通局个人英雄记录。")
        if self.draws is not None:
            self.fact(p["player"] + " 相对同队替换选手的校正差异（对数胜算）", _coefficient(p, "relative_to_peers"))
        self.result.notes.append("普通局按分路出场次数最多列十项，履历不能证明个人操作能力。")


def _coefficient(row, key):
    if row[key] is None:
        return None
    value = f"{row[key]:.3f}"
    if row.get("p05") is not None and row.get("p95") is not None:
        value += f"（重抽 5%–95% 分位 {row['p05']:.3f} 至 {row['p95']:.3f}）"
    return value


def query(call_id, league, topic, *, relative=None, anchor=None, draws=None, defer=False, **kwargs):
    try:
        with closing(connect()) as release:
            code, name, counts = _event(release, league, relative, anchor)
        requested = reports.Request(code, name, *counts[:2], draws or 0)
        if draws is not None:
            path = requested.find()
            if not path:
                if defer:
                    raise reports.BuildNeeded(requested)
                path = requested.prepare()
            sources = [(path, "full")]
        elif path := requested.single():
            # 已有单届报告也能回答普通问题，无需再生成跨届网页快照。
            sources = [(path, "full")]
        else:
            sources = _snapshots()
        last_error = None
        for path, kind in sources:
            if not path.is_file():
                continue
            try:
                with closing(connect(path)) as db:
                    tables = _validate(db, kind)
                    rows = db.execute("SELECT * FROM events WHERE league=?", (code,)).fetchall()
                    if len(rows) != 1 or name != rows[0]["name"] or tuple(counts[:2]) != (rows[0]["series"], rows[0]["games"]):
                        raise ValueError("所选赛事报告缺失或场局数不符")
                    report = Report(db, rows[0], counts[2], call_id, tables, draws=draws)
                    if kind == "web":
                        report.result.notes.append("当前使用精简快照。查询轮次、条件选择、赛段或校正表现时会按届补算。")
                    if draws:
                        from analytics import catalog
                        samples = catalog.check_report(db)["draws"]
                        report.result.notes.append(f"按系列赛重抽 {samples} 次。5%–95% 分位描述校正系数的波动，"
                                                   "不适用于原始胜率，也不能推断因果。样本不足时不报告区间。")
                    methods = {"event": report.overview, "hero": report.hero, "relations": report.relations,
                               "team": report.team, "player": report.player}
                    methods[topic](**kwargs)
                    scope = report.result.scope
                    if isinstance(scope, (TeamReview, PlayerReview)) and scope.team.startswith("series-"):
                        report.result.notes.append("战队 ID 缺失，统计仅限本场。")
                    return report.result
            except LookupProblem:
                raise
            except (OSError, sqlite3.Error, IndexError, KeyError, ValueError, TypeError) as exc:
                last_error = exc
        if last_error:
            raise LookupProblem("赛事分析来源、版本或场局数不匹配，请重新生成报告。") from last_error
        raise LookupProblem("缺少可核对的赛事分析，请稍后重试。")
    except LookupProblem:
        raise
    except (ImportError, OSError, sqlite3.Error, KeyError, ValueError, TypeError) as error:
        raise LookupProblem("本地赛事分析不可用，请检查数据版本与报告完整性。") from error
