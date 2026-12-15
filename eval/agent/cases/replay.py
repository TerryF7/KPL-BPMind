"""年总红方末选前的咨询题。前缀取自真实比赛，问题由模板构造。"""

from contextlib import closing

from bpmind.schemas import BPReference, Hero
from kpl_core import dataset

from eval.bp.structure import LANES, lane_reference, states
from eval.datasets.audit import verify_evidence
from eval.datasets.cohorts import cohorts
from eval.datasets.records import hero_names
from eval.recommendations.options import finishers
from eval.recommendations.scenarios import _context

from ..schemas import Case, Turn


def _fit(context):
    # 用独立的最大匹配法判定能否补位，区分资料不足、分路冲突和确实无解。
    options = finishers(context)
    if options is None:
        missing = any(not h.lanes for h in context.history if h.kind == "pick" and h.side == context.side)
        return ["分路资料不足" if missing else "图鉴分路冲突"]
    if not options:
        return ["本手没有能填入空位的英雄"]
    return [f"有 {len(options)} 名英雄可补齐五路", *(h.name for h in context.legal_heroes if h.id in options)]


def _questions(db, batch):
    cutoff = batch.target[0].start[:10]
    scope = BPReference(decisionDate=cutoff, leagueId=batch.league, before=cutoff,
                        start=batch.reference[0].start[:10], matchIds=sorted({g.match for g in batch.reference}))
    counts, _ = lane_reference(db, batch)  # 同时校验参考期公开战报
    names = hero_names(db, [g.id for g in batch.reference])
    catalog = {h: Hero(id=h, name=names[h], roles=[], lanes=[lane for lane in LANES if counts[h][lane]])
               for h in sorted(counts, key=int)}
    games = len(batch.reference)
    # 每场首局蓝方标作 A，之后换边时仍指同一支战队。
    team_a = {g.match: g.blue for g in batch.target if g.number == 1}
    for game, _, used in states(db, batch):
        # 双选内部只按 ID 排列。参考期出现过的英雄构成评估池，不能据此推断比赛服全量图鉴。
        prefix = [r[0] for r in db.execute("""
            SELECT hero_id FROM bp_actions WHERE game_id=? AND order_max < 20 ORDER BY turn_number, hero_id
        """, (game.id,))]
        if len(prefix) != 19 or not all(prefix) or game.match in scope.match_ids:
            raise ValueError("年总回放前缀不完整或参考范围重叠")
        position = _context(db, game, prefix, used, catalog).model_copy(update={
            "team": "A" if game.red == team_a[game.match] else "B",
            "bp_reference": scope, "game_version": "回放，分路取自参考期，比赛服版本未知",
        })
        anchor = next(h.hero for h in position.history if h.kind == "pick")
        lane = LANES[(game.number - 1) % len(LANES)]
        yield Case(id=f"replay-{game.id}-pool", suite="replay", turns=[
            Turn(question=f"本手能选哪些{lane}？", context=position, route="agent",
                 allowed=["list_legal_heroes"], required=True, tool="list_legal_heroes", args={"lane": lane})])
        yield Case(id=f"replay-{game.id}-fit", suite="replay", turns=[
            Turn(question="本手谁能补位？", context=position, route="local", contains=_fit(position))])
        yield Case(id=f"replay-{game.id}-relations", suite="replay", turns=[
            Turn(question=f"请查历史比赛中{anchor}的搭配，不限手次。只回答查询的参考样本共几局，用数字加“局”。",
                 context=position, route="agent", allowed=["get_bp_relations"], tool="get_bp_relations",
                 args={"hero": anchor, "turn": None}, reference_games=games,
                 contains=[f"{games}局"], reply=f"{games}局。")])


def cases() -> list[Case]:
    cache = dataset.RELEASE / dataset.ASSET
    dataset.check(cache)
    with closing(dataset.connect(cache)) as db:
        batch, = cohorts(db, "finals")
        verify_evidence(db, [batch])
        return list(_questions(db, batch))
