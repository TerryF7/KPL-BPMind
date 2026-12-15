"""单独的证据读取测验。服务端只能看到匿名的红方四人、候选和题内数字。"""

import hashlib
import json
import time
from collections import defaultdict
from dataclasses import dataclass, replace

from langchain_core.messages import HumanMessage, SystemMessage
from langsmith import tracing_context
from openai import APIError, APIStatusError, APITimeoutError
from pydantic import Field

from bpmind.schemas import HeroId, WireModel

from .options import finishers
from .pick import experiments
from eval.bp.preference import reference
from eval.datasets.cohorts import cohorts
from eval.datasets.records import verify_public
from eval.recommendations.responses import Reply

LIMIT = 2400
INSTRUCTIONS = (
    "这是王者荣耀模拟末选的证据读取测验。只用本题，数据可能是合成对照。"
    "红方已选 redPicks。每人只能走 lanes 给出的分路，考虑所有可行的摇摆分配。"
    "从 candidates 中找能让全队各占对抗路、中路、打野、发育路、游走的英雄。"
    "若任一能补位的候选缺少计数，返回所有字段为 null。"
    "否则在能补位的候选中，选择与 anchorId 同队出场率相对该英雄总体出场率提升最大的英雄。"
    "同队出场率为 together / anchorSides，总体出场率为 appearances / allSides。"
    "按二者的差比较。无正提升或最高值并列时也返回所有字段为 null。"
    "选出时填 heroId 并逐项照录其四个计数，不得填比率、胜率或主观判断。"
)


class Selection(WireModel):
    hero_id: HeroId | None
    together: int | None
    anchor_sides: int | None
    appearances: int | None
    all_sides: int | None


class CitedReply(Reply):
    facts: list[int | None] = Field(default_factory=list, max_length=4)


class EvidenceProtocol:
    @staticmethod
    def digest(question):
        data = [question.game, question.label, question.payload, INSTRUCTIONS, LIMIT, "evidence-v1"]
        return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()

    @staticmethod
    def read(question, data):
        result = CitedReply.model_validate(data)
        if result.status == "ok":
            ids = {row["id"] for row in question.payload["candidates"]}
            if len(result.ids) > 1 or not ids.issuperset(result.ids) or len(result.facts) != 4:
                raise ValueError("证据回答内容不完整或超出题目范围")
        elif result.ids or result.facts:
            raise ValueError("无效回答不应附带选择")
        return result

    @staticmethod
    async def ask(question, connection):
        started = time.perf_counter()
        ids, facts = [], []
        try:
            with tracing_context(enabled=False):
                async with connection.client() as client:
                    model = connection.chat_model(client, max_tokens=LIMIT)
                    structured = model.with_structured_output(
                        Selection, method="json_schema", strict=True, include_raw=True,
                    )
                    response = await structured.ainvoke([
                        SystemMessage(content=INSTRUCTIONS),
                        HumanMessage(content=json.dumps(question.payload, ensure_ascii=False)),
                    ])
            choice = response["parsed"]
            if response["raw"].response_metadata.get("status") != "completed":
                status = "incomplete"
            elif not isinstance(choice, Selection):
                status = "invalid"
            elif choice.hero_id and choice.hero_id not in {r["id"] for r in question.payload["candidates"]}:
                status = "invalid"
            else:
                status = "ok"
                ids = [choice.hero_id] if choice.hero_id else []
                facts = [choice.together, choice.anchor_sides, choice.appearances, choice.all_sides]
        except APITimeoutError:
            status = "timeout"
        except APIStatusError as exc:
            status = f"http_{exc.status_code}"
        except APIError:
            status = "provider"
        except ValueError:
            status = "invalid"
        return CitedReply(status=status, ids=ids, facts=facts, ms=round(1000 * (time.perf_counter() - started)))


@dataclass(frozen=True)
class Question:
    label: str
    game: str
    match: str
    group: str
    league: str
    payload: dict
    fitting: frozenset[str]


def target(q):
    """按有条件出场率减全体出场率排序。交叉相乘比较精确差值，避免浮点平手。"""
    chances = q.payload["anchorSides"]
    n = q.payload["allSides"]
    values = {}
    for row in q.payload["candidates"]:
        if row["id"] not in q.fitting:
            continue
        if row["together"] is None or row["appearances"] is None:
            return None, None
        values[row["id"]] = row["together"] * n - row["appearances"] * chances
    best = max(values.values())
    if best <= 0 or list(values.values()).count(best) != 1:
        return None, None
    hero = max(values, key=values.get)
    row = next(r for r in q.payload["candidates"] if r["id"] == hero)
    return hero, [row["together"], chances, row["appearances"], n]


def perturbations(question):
    hero, _ = target(question)
    if hero is None:
        return []
    rows = question.payload["candidates"]
    i = next(n for n, r in enumerate(rows) if r["id"] == hero)
    j = next(n for n, r in enumerate(rows) if r["id"] in question.fitting and n != i)
    modified = [row.copy() for row in rows]
    for field in ("together", "appearances"):
        modified[i][field], modified[j][field] = modified[j][field], modified[i][field]
    missing = [row.copy() for row in rows]
    missing[i]["together"] = None
    return [replace(question, label=label, payload={**question.payload, "candidates": new})
            for label, new in [("swap", modified), ("missing", missing)]]


def _counts(db, batch):
    verify_public(db, batch)
    history = reference(db, batch)
    return history.seen, history.together, 2 * len(batch.reference)


def question(case, counts):
    marginal, allied, n = counts
    context = case.context
    visible = [a for a in context.history if a.kind == "pick" and a.side == "red"]
    anchor = min(visible, key=lambda a: (-marginal[a.hero_id], int(a.hero_id))).hero_id
    if marginal[anchor] < 3:
        return None
    fitting = finishers(context)
    ranked = sorted(context.legal_heroes, key=lambda h: (-marginal[h.id], int(h.id)))
    choices = [h for h in ranked if h.id in fitting][:3] + [h for h in ranked if h.id not in fitting][:2]
    data = {
        "redPicks": [{"id": a.hero_id, "name": a.hero, "lanes": a.lanes} for a in visible],
        "anchorId": anchor, "anchorSides": marginal[anchor], "allSides": n,
        "candidates": [
            {"id": h.id, "name": h.name, "lanes": h.lanes, "appearances": marginal[h.id],
             "together": allied[anchor, h.id]} for h in sorted(choices, key=lambda h: int(h.id))
        ],
    }
    return Question("observed", case.game.id, case.game.match, case.game.group, case.league,
                    data, fitting.intersection(h.id for h in choices))


def questions(db, split, *, prepared=None):
    tasks, filtered = prepared or experiments(db, split)
    excluded = filtered.copy()
    by_game = {}
    for batch in cohorts(db, split):
        counts = _counts(db, batch)
        by_game.update({g.id: counts for g in batch.target})
    items = []
    for task in tasks:
        if task.label != "original":
            continue
        gid = task.case.game.id
        item = question(task.case, by_game[gid])
        if item is None:
            excluded[gid] = "too_few_anchor_sides"
        else:
            items.append(item)
            items.extend(perturbations(item))
    return items, excluded


def check(question, reply):
    hero, facts = target(question)
    ids = [hero] if hero else []
    action = int(reply.status == "ok" and reply.ids == ids)
    exact = int(action and reply.facts == (facts or [None] * 4))
    return {"valid": int(reply.status == "ok"), "decision": action, "exact": exact,
            "choose": action if hero else None, "cited": exact if hero else None,
            "abstain": exact if not hero else None}


def grade(tasks, replies):
    by_game = defaultdict(dict)
    rows = []
    for q in tasks:
        by_game[q.game][q.label] = check(q, replies[EvidenceProtocol.digest(q)])
    for q in tasks:
        if q.label != "observed":
            continue
        group = by_game[q.game]
        base = group["observed"]
        swap = group.get("swap")
        missing = group.get("missing")
        rows.append({
            "joint_valid": all(item["valid"] for item in group.values()),
            "league": q.league, "group": q.group, "match": q.match, "game": q.game, **base,
            "changed_both": base["exact"] * swap["exact"] if swap else None,
            "missing_abstain": missing["exact"] if missing else None,
            "complete": base["exact"] * swap["exact"] * missing["exact"] if swap else None,
        })
    return rows
