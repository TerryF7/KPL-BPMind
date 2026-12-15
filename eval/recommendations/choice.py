"""独立的 A/B/C 冻结实验。默认只查输入，--live 才调用工作台并写入新批次。"""

import argparse
import asyncio
import hashlib
import json
import time
from contextlib import closing
from statistics import mean

from bpmind.model.prompts import CHOICE_GUIDANCE, model_snapshot
from bpmind.schemas import BPReference, Hero
from bpmind.services.analysis import AnalysisRequest, CoachError, analyze
from kpl_core.dataset import SHA256, connect

from . import double, pick
from .scenarios import Scenario, Task, _context, valid_list
from eval.bp.structure import LANES, lane_reference, states
from eval.datasets.audit import verify_evidence
from eval.datasets.cohorts import cohorts
from eval.datasets.records import hero_names, verify_public
from eval.recommendations import responses


def prepare(db, split):
    batches = cohorts(db, split)
    verify_evidence(db, batches)
    scopes, actual, history = {}, {}, []
    for batch in batches:
        verify_public(db, batch)
        cutoff = batch.target[0].start[:10]
        scope = BPReference(decisionDate=cutoff, leagueId=batch.league,
                            start=batch.reference[0].start[:10], before=cutoff,
                            matchIds=sorted({g.match for g in batch.reference}))
        counts, _ = lane_reference(db, batch)
        names = hero_names(db, [g.id for g in batch.reference])
        catalog = {h: Hero(id=h, name=names[h], roles=[], lanes=[lane for lane in LANES if counts[h][lane]])
                   for h in sorted(counts, key=int)}
        for game, _, used in states(db, batch):
            scopes[game.id] = scope
            # 红方末选是唯一确定的第 20 手。双选内部仅按 ID 稳定排列。
            prefix = [row[0] for row in db.execute("""
                SELECT hero_id FROM bp_actions WHERE game_id=? AND order_max<20 ORDER BY turn_number,hero_id
            """, (game.id,))]
            if len(prefix) != 19:
                raise ValueError("历史前缀不完整")
            context = _context(db, game, prefix, used, catalog)
            history.append(Task("historical", Scenario(game, batch.league, context,
                                {h.id: counts[h.id].total() for h in context.legal_heroes})))
            actual[game.id], = db.execute("""
                SELECT hero_id FROM bp_actions WHERE game_id=? AND order_min=20 AND order_max=20
            """, (game.id,)).fetchone()
    picks, _ = pick.experiments(db, split)
    doubles, edges, _ = double.plans(db, split)
    return scopes, picks, doubles, edges, history, actual


class Observation(responses.Reply):
    tokens: int | None = None
    relations: bool = False
    choice: bool = False


class Frozen:
    def __init__(self, arm, scopes):
        if arm not in ("A", "B", "C"):
            raise ValueError("实验组无效")
        self.arm, self.scopes = arm, scopes

    def context(self, task):
        ctx = task.case.context
        scope = self.scopes[task.case.game.id]
        if ctx.bp_reference or scope.live or not scope.match_ids or task.case.game.match in scope.match_ids:
            raise ValueError("模拟题与冻结参考集冲突")
        return ctx if self.arm == "A" else ctx.model_copy(update={"bp_reference": scope})

    def digest(self, task):
        data = ["choice-v1", SHA256, self.arm, responses.key(task), CHOICE_GUIDANCE,
                self.scopes[task.case.game.id].model_dump()]
        return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()

    def read(self, task, data):
        answer = Observation.model_validate(data)
        if (answer.status == "ok" and not valid_list(answer.ids, task.case.frequency)
                or answer.status != "ok" and answer.ids
                or answer.choice and self.arm != "C" or answer.relations and self.arm == "A"):
            raise ValueError("实验答卷超出候选池或证据范围")
        return answer

    async def ask(self, task, connection):
        request = AnalysisRequest(context=self.context(task), recommendations=True, winEstimate=False)
        usage = {}
        start = time.monotonic()
        try:
            reply = await analyze(request, connection, include_choice=self.arm == "C", usage=usage)
            status, ids = "ok", [r.hero_id for r in reply.recommendations]
        except CoachError as exc:
            status, ids = ("timeout" if exc.status == 504 else "invalid"), []
        return Observation(status=status, ids=ids, ms=round(1000 * (time.monotonic() - start)), **usage)


async def audit(scopes, historical, actual):
    """只做参考边界、输入投影和数值偏好复算，不把统计模型当作助手答卷。"""
    from analytics.decisions import Position
    from analytics.events import events
    from analytics.models.choice import Choice

    # 独立从赛事分析的普通局对象复算。选择样本只由已审计的参考系列赛决定。
    with closing(connect()) as db:
        games = {league: next(events(db, league)).drafts for league in {s.league_id for s in scopes.values()}}
    models = {}
    covered = hits = role_hits = 0
    for task in historical:
        ctx = Frozen("C", scopes).context(task)
        snapshot = await model_snapshot(ctx, include_choice=True)
        ref = ctx.bp_reference
        if "bpReference" in snapshot or task.case.game.id in json.dumps(snapshot):
            raise ValueError("模型输入含内部标识")
        evidence = snapshot.get("choiceEvidence")
        if evidence:
            key = ref.league_id, tuple(ref.match_ids)
            if key not in models:
                reference = [g for g in games[ref.league_id] if g.match in ref.match_ids]
                if any(not g.timed or not ref.start <= g.day <= g.end[:10] < ref.before for g in reference):
                    raise ValueError("独立复算的参考期越界")
                models[key] = Choice(reference), len(reference)
            model, size = models[key]
            pool = task.case.frequency.keys() & model.index.keys()
            own, enemy = [tuple(h.hero_id for h in ctx.history if h.kind == "pick" and h.side == side)
                          for side in ("red", "blue")]
            pos = Position("", "", 1, 17, "pick", 10, own, enemy, frozenset(model.index.keys() - pool))
            scores = model.predict(pos)

            def ranking(field):
                return sorted(pool, key=lambda h: (-scores[field][model.index[h]], h))

            ids = [r["heroId"] for r in evidence["rows"]]
            if (evidence["before"] != ref.before or evidence["start"] != ref.start
                    or evidence["games"] != size or ids != ranking("context")[:8]
                    or any(abs(r[field] - scores[field][model.index[r["heroId"]]]) > 0.00000051
                           for r in evidence["rows"] for field in ("turn", "role", "context"))):
                raise ValueError("偏好证据越界或与独立复算不一致")
            covered += 1
            hits += actual[task.case.game.id] in ids[:3]
            role_hits += actual[task.case.game.id] in ranking("role")[:3]
    return {"historical": len(historical), "coverage": covered, "role_hit3": role_hits, "choice_only_hit3": hits,
            "actual_in_pool": sum(actual[t.case.game.id] in t.case.frequency for t in historical)}


def summary(picks, doubles, edges, historical, actual, first, second):
    p = pick.grade(picks, first)
    d = double.grade(doubles, edges, first, second)
    replies = [*first.values(), *second.values()]
    latency = [r.ms for r in replies if r.ms is not None]
    tokens = [r.tokens for r in replies if r.tokens is not None]
    return dict(valid=sum(r.status == "ok" for r in replies), calls=len(replies),
                finish=[sum(r["first"] for r in p), len(p)],
                switched=[sum(r["switch_both"] or 0 for r in p), sum(r["switch_both"] is not None for r in p)],
                double=[sum(r["completed"] for r in d), len(d)],
                historical_hit3=[sum(actual[t.case.game.id] in first[responses.key(t)].ids[:3]
                                     for t in historical), len(historical)],
                choice_inputs=sum(r.choice for r in replies), relation_inputs=sum(r.relations for r in replies),
                mean_ms=mean(latency) if latency else None, mean_tokens=mean(tokens) if tokens else None)


async def run(args):
    with closing(connect()) as db:
        scopes, picks, doubles, edges, historical, actual = prepare(db, args.split)
    tasks = picks + doubles + historical
    if not args.run:
        return dict(split=args.split, per_arm=len(tasks), max_followups=len(doubles),
                    **await audit(scopes, historical, actual))
    model, remaining, results = None, args.limit, {}
    for arm in ("A", "B", "C"):
        protocol = Frozen(arm, scopes)
        first, second = {}, {}
        for stage in (1, 2):
            group = tasks if stage == 1 else list(double.next_tasks(doubles, edges, first).values())
            if not group:
                continue
            path = responses.journal_path(f"choice-{args.run}-{args.split}-{arm}-{stage}")
            if args.live:
                if remaining == 0:
                    return results
                info, answers = await responses.collect(group, path, live=True, limit=remaining,
                                                       protocol=protocol, expected_model=model)
                model = info["model"]
                if remaining is not None:
                    remaining -= info["new"]
                if len(answers) < len(group):
                    results[arm] = info
                    return results
            else:
                model, answers = responses.read_batch(group, path, protocol, expected_model=model)
            target = first if stage == 1 else second
            target.update({responses.key(t): answers[protocol.digest(t)] for t in group})
        results[arm] = summary(picks, doubles, edges, historical, actual, first, second)
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--split", choices=["development", "replication", "finals"], default="development")
    parser.add_argument("--run")
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--limit", type=int)
    args = parser.parse_args()
    if args.live and not args.run:
        parser.error("调用模型必须指定新批次 --run")
    print(json.dumps(asyncio.run(run(args)), ensure_ascii=False, indent=2))
