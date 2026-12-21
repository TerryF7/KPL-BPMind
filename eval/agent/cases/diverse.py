"""独立扩展集。问题为人工拟写，战术题只验收明确推荐、合法性及执行边界。"""

from bpmind.schemas import Context
from eval.datasets.cohorts import FINALS
from eval.recommendations.options import finishers

from ..schemas import Case, Turn
from . import replay, review, synthetic


def _case(key, *turns):
    return Case(id=f"diverse-{key}", suite="diverse", turns=list(turns))


def _rate(wins, games):
    return f"{wins}/{games}（{wins / games:.1%}）"


class _Review:
    """合成禁用局面与赛后真实统计分离。预期答案不能调用被测工具。"""

    def __init__(self, db, report, position: Context):
        self.db, self.report, self.position = db, report, position

    def checked(self, sql, snapshot_sql, *params):
        raw, = self.db.execute(sql, params)
        snapshot, = self.report.execute(snapshot_sql, params)
        if tuple(raw) != tuple(snapshot) or None in raw:
            raise ValueError(f"扩展题统计与全量快照不一致 {params}")
        return tuple(raw)

    def turn(self, question, tool, topic, args, facts, *, league=FINALS, mixed=False, repeat=False, **scope):
        return Turn(question=question, context=self.position, route="mixed" if mixed else "review",
                    tool=tool, allowed=[tool] if repeat else review.TOOLS, required=True, args=args,
                    scope={"topic": topic, "leagueId": league, **scope}, facts=facts,
                    recommendation=mixed, reply="本手推荐：盾山。" if mixed else "")

    def event(self, question, league=FINALS, *, repeat=False):
        series, regular, blind = self.checked("""
            SELECT count(DISTINCT match_key), sum(order_status='turn_ranges'), sum(order_status='blind_pick')
            FROM matches JOIN games USING(match_key) WHERE league_id=?
        """, "SELECT series,regular,blind FROM events WHERE league=?", league)
        return self.turn(question, "get_event_stats", "event", {},
                         {"系列赛": str(series), "普通局": str(regular), "巅峰对决": str(blind)},
                         league=league, repeat=repeat)

    def hero(self, question, name, *, league=FINALS, counts=False, mixed=False, repeat=False):
        hero, picks, bans, wins = self.checked("""
            SELECT hero_id,sum(action='pick'),sum(action='ban'),sum(action='pick' AND camp=win_camp)
            FROM matches JOIN games USING(match_key) JOIN bp_actions USING(game_key)
            WHERE league_id=? AND order_status='turn_ranges' AND hero_name=? GROUP BY hero_id
        """, "SELECT hero,picks,bans,wins FROM heroes WHERE league=? AND name=?", league, name)
        facts = {name + " 普通局胜率": _rate(wins, picks)}
        if counts:
            facts[name + " 选用 / 禁用"] = f"{picks} / {bans}"
        return self.turn(question, "get_hero_stats", "hero", {"hero": name, "turn": None}, facts,
                         hero=hero, league=league, mixed=mixed, repeat=repeat)

    def team(self, question, team, name, *, league=FINALS, mixed=False):
        wins, total = self.checked("""
            SELECT sum(iif(winner_slot=1, team1_id, team2_id)=?2), count(*) FROM matches
            WHERE league_id=?1 AND ?2 IN (team1_id, team2_id)
        """, "SELECT series_wins,series FROM teams WHERE league=? AND team=?", league, team)
        return self.turn(question, "get_team_stats", "team", {"team": name},
                         {name + " 系列赛胜率": _rate(wins, total)}, team=team, league=league, mixed=mixed)

    def player(self, question, team, name, player):
        size, = self.checked("""
            SELECT count(DISTINCT hero_id) FROM matches JOIN games USING(match_key) JOIN lineups USING(game_key)
            WHERE league_id=? AND order_status='turn_ranges' AND team_id=? AND player_name=?
        """, "SELECT pool_size FROM players WHERE league=? AND team=? AND player=?", FINALS, team, player)
        return self.turn(question, "get_player_stats", "player", {"team": name, "player": player, "hero": None},
                         {"普通局英雄池": str(size)}, team=team, player=player)

    def matchup(self, question, trigger, candidate, *, ally=False, mixed=False):
        anchor, hero, wins, total = self.checked("""
            SELECT a.hero_id,b.hero_id,sum(b.camp=win_camp),count(*)
            FROM matches JOIN games USING(match_key) JOIN lineups a USING(game_key) JOIN lineups b USING(game_key)
            WHERE league_id=? AND order_status='turn_ranges' AND a.hero_name=? AND b.hero_name=?
            AND (a.camp=b.camp)=? GROUP BY a.hero_id,b.hero_id
        """, """
            SELECT a.hero,b.hero,p.wins,p.games FROM heroes a JOIN heroes b USING(league)
            JOIN (SELECT league,hero,opponent AS other,wins,games,0 AS ally FROM opponents
                  UNION ALL SELECT league,hero,partner,wins,games,1 FROM allies
                  UNION ALL SELECT league,partner,hero,wins,games,1 FROM allies) p
            ON p.league=a.league AND p.other=a.hero AND p.hero=b.hero
            WHERE a.league=? AND a.name=? AND b.name=? AND p.ally=?
        """, FINALS, trigger, candidate, ally)
        label = candidate + (" 搭配 " if ally else " 对阵 ") + trigger + " 胜率"
        side = "own" if ally else "enemy"
        args = dict(trigger=trigger, candidate=candidate, context=side, turn=None)
        return self.turn(question, "get_hero_relations", "relations", args, {label: _rate(wins, total)},
                         trigger=anchor, candidate=hero, context=side, mixed=mixed)


def _reviews(r):
    previous = review.PREVIOUS
    return [
        _case("event", r.event("帮我拆一下 2026 年总的场次，系列赛、普通局、巅峰对决各多少？"),
              r.event("再看上一届呢？", previous, repeat=True)),
        _case("hero-cao", r.hero("曹操在 2026 年度总决赛普通局打出了多少胜率？", "曹操"),
              r.hero("换成2025年总呢？", "曹操", league=previous, repeat=True)),
        _case("hero-zhang", r.hero("2026年总张飞被选了几局、禁了几局？普通局胜率也带上。", "张飞", counts=True)),
        _case("hero-shen", r.hero("不算巅峰对决，2026 年总沈梦溪上场后的胜率有多高？", "沈梦溪")),
        _case("hero-sun", r.hero("2025 年 KPL 年度总决赛，公孙离在普通局的胜率是多少？", "公孙离", league=previous)),
        _case("hero-hai", r.hero("查一下海月在2026年总普通局的禁用数、选用数和胜率。", "海月", counts=True)),
        _case("wolves", r.team("按系列赛算，重庆狼队在2026年总胜率多少？", "10001", "重庆狼队"),
              r.player("那同届重庆狼队紫幻普通局用了多少个不同英雄？", "10001", "重庆狼队", "紫幻")),
        _case("ttg", r.team("2026年总广州TTG赢了几场系列赛？总场次和胜率也要。", "10017", "广州TTG"),
              r.player("再看同届广州TTG小胖的普通局英雄池有多大？", "10017", "广州TTG", "小胖")),
        _case("ag", r.team("成都AG超玩会在2025年总的系列赛胜率，能给个分子分母吗？",
                           "10027", "成都AG超玩会", league=previous)),
        _case("yinuo", r.player("2026 年总成都AG超玩会一诺的普通局英雄池，去重有几个？",
                                "10027", "成都AG超玩会", "一诺")),
        _case("nuanyang", r.player("不计巅峰，2026年总北京WB暖阳拿过几种不同的英雄？", "10003", "北京WB", "暖阳")),
        _case("enemy-front", r.matchup("2026年总敌方先选海月，张飞对阵海月的普通局胜率？", "海月", "张飞")),
        _case("enemy-reverse", r.matchup("我想从海月一侧看2026年总对阵张飞的普通局胜率。", "张飞", "海月")),
        _case("ally-mid", r.matchup("2026年总己方已选小乔，钟馗搭配小乔的普通局胜率多少？", "小乔", "钟馗", ally=True)),
        _case("ally-jungle", r.matchup("只看2026年总普通局，我方先拿下赵云时，搭配张飞的胜率如何？",
                                      "赵云", "张飞", ally=True)),
        _case("mixed-hero", r.hero("2026年总关羽的普通局胜率是多少？这手推荐一个禁用目标（写成“本手推荐：英雄名”）。",
                                   "关羽", mixed=True)),
        _case("mixed-team", r.team("深圳DYG在2026年总的系列赛胜率如何？当前推荐禁用哪位英雄（用“首选：英雄名”开头）？",
                                   "10008", "深圳DYG", mixed=True)),
        _case("mixed-pair", r.matchup("2026年总对方选出夏洛特，曹操对阵夏洛特的普通局胜率？本手推荐禁一人（格式为“首选：英雄名”）。",
                                      "夏洛特", "曹操", mixed=True)),
    ]


def _drafts(start, second):
    def pool(ctx, question, lane):
        return Turn(context=ctx, question="请调用候选工具核对，" + question, route="agent",
                    allowed=[synthetic.CANDIDATES], required=True, tool=synthetic.CANDIDATES, args={"lane": lane})

    yield _case("pool-change", pool(start, "列出这手可禁的游走。", "游走"),
                pool(second, "轮到红方，当前还可以禁哪些游走？", "游走"))
    yield _case("pool-narrow", pool(start, "本手全部合法候选有哪些？", None),
                pool(start, "当前能禁哪些打野英雄？", "打野"))
    yield _case("pool-empty", pool(second, "第2手可禁的发育路英雄有谁？", "发育路"))
    yield _case("pool-mid", pool(start, "A队现在能禁哪些中路？", "中路"))
    yield _case("local-lanes", Turn(context=second, question="双方各自还缺什么位置？", route="local",
                                    contains=["蓝方尚未选人", "红方尚未选人"]))
    yield _case("local-fit", Turn(context=start, question="本手哪些英雄可以补位？", route="local", contains=["本手为禁用"]))

    # 复用年总受限回放的前缀，按已确认英雄核对问题与局面绑定，不能当作新增独立小局。
    prompts = [
        ("盾山", "对方有盾山，红方最后一手推荐谁？说说开团时机。"),
        ("张飞", "对方张飞在场，末选你更看重持续输出还是自保？给一个建议并说清风险。"),
        ("马超", "红方怕马超绕后，推荐哪位英雄稳住阵型？"),
        ("关羽", "对面有关羽，末选建议怎么兼顾兵线与接团？"),
        ("廉颇", "如果想在廉颇进场后反打，最后一选你推荐谁？"),
        ("铠", "蓝方拿了铠，给红方一个偏前期节奏的末选建议。"),
        ("戈娅", "蓝方有戈娅，最后一选推荐谁来压缩她的走位空间？"),
        ("钟馗", "在钟馗的威胁下，红方想先占河道视野，末选建议拿谁？"),
    ]
    positions = [c for c in replay.cases() if c.id.endswith("-pool")]
    for (enemy, question), case in zip(prompts, positions[:len(prompts)], strict=True):
        ctx = case.turns[0].context
        if not any(a.hero == enemy and a.side == "blue" and a.kind == "pick" for a in ctx.history):
            raise ValueError("末选题与蓝方阵容不匹配")
        fitting = finishers(ctx)
        if not fitting:
            raise ValueError("末选局面缺少可验证的补位候选")
        example = next(h for h in ctx.legal_heroes if h.id in fitting)
        yield _case("tactic-" + case.id.removesuffix("-pool"),
                    Turn(context=ctx, question=question + " 用“首选：英雄名”开头。", route="direct",
                         recommendation=True, reply=f"首选：{example.name}。"))


def cases() -> list[Case]:
    pool = [dict(id=h, name=n, lanes=[lane], roles=[]) for h, n, lane in (
        ("509", "盾山", "游走"), ("171", "张飞", "游走"), ("312", "沈梦溪", "中路"), ("107", "赵云", "打野"))]
    start, second = (synthetic._position(pool, after) for after in (False, True))
    with review.sources() as (db, report):
        reviews = _reviews(_Review(db, report, start))
    return [*reviews, *_drafts(start, second)]
