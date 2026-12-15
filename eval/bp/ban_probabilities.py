"""以开局时固定的英雄对询问禁用概率，用真实集合核对消耗信息的增量。"""

import hashlib
import json
import math
import time
from dataclasses import dataclass
from statistics import fmean
from typing import Annotated

from langchain_core.messages import HumanMessage, SystemMessage
from langsmith import tracing_context
from openai import APIError, APIStatusError, APITimeoutError
from pydantic import Field

from bpmind.schemas import WireModel

from . import ban_set
from eval.bp.structure import states
from eval.datasets import audit
from eval.datasets.cohorts import cohorts
from eval.datasets.records import hero_names
from eval.recommendations.responses import Reply, recorded
from eval.shared.estimates import interval

LIMIT = 2400
PROMPT = (
    "预测王者荣耀职业比赛开局时的整局禁用偏好。camp 是我方阵营。所有英雄对均独立作答。"
    "逐对假设我方本局五个禁用里恰好有二者之一，估计被我方禁的是左边英雄的概率。"
    "prior 是仅按我方阵营近期禁用统计给出的左边基础概率，单位为百分数。"
    "若给出 exclusive，该侧英雄我方在本系列赛中已用过，只有对手还能选，另一名双方均可选。"
    "没有给出时该信息未知。请结合信息和不确定性判断。只按原顺序返回对应的整数百分数，"
    "每对一个，取值从 0 到 100，各对概率无需合计为 100。"
)
ARMS = ("prior", "context")
Percent = Annotated[int, Field(ge=0, le=100)]


class Beliefs(WireModel):
    probabilities: list[Percent]


class Response(Reply):
    input_tokens: int | None = Field(default=None, ge=0)
    output_tokens: int | None = Field(default=None, ge=0)
    probabilities: list[Percent] = Field(default_factory=list)


@dataclass(frozen=True)
class Trial:
    key: tuple
    label: str
    payload: dict


class Protocol:
    @staticmethod
    def digest(t):
        body = [t.key, t.label, t.payload, PROMPT, LIMIT, Beliefs.model_json_schema(), "ban-probability-1"]
        return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()

    @staticmethod
    def read(t, data):
        r = Response.model_validate(data)
        expected = len(t.payload["pairs"]) if r.status == "ok" else 0
        if r.ids or len(r.probabilities) != expected:
            raise ValueError("概率条数与对照不一致")
        return r

    @staticmethod
    async def ask(t, connection):
        start = time.perf_counter()
        numbers, usage = [], {}
        try:
            with tracing_context(enabled=False):
                async with connection.client() as client:
                    model = connection.chat_model(client, max_tokens=LIMIT)
                    bound = model.with_structured_output(Beliefs, method="json_schema", strict=True, include_raw=True)
                    result = await bound.ainvoke([SystemMessage(content=PROMPT),
                                                  HumanMessage(content=json.dumps(t.payload, ensure_ascii=False))])
            raw, parsed = result["raw"], result["parsed"]
            usage = raw.usage_metadata or {}
            if raw.response_metadata.get("status") != "completed":
                status = "incomplete"
            elif not isinstance(parsed, Beliefs) or len(parsed.probabilities) != len(t.payload["pairs"]):
                status = "invalid"
            else:
                status, numbers = "ok", parsed.probabilities
        except APITimeoutError:
            status = "timeout"
        except APIStatusError as exc:
            status = f"http_{exc.status_code}"
        except APIError:
            status = "provider"
        except ValueError:
            status = "invalid"
        return Response(status=status, ids=[], probabilities=numbers, ms=round(1000*(time.perf_counter()-start)),
                        input_tokens=usage.get("input_tokens"), output_tokens=usage.get("output_tokens"))


def seed(*args):
    return hashlib.sha256(json.dumps(args).encode()).digest()


def match(weights, unavailable, spent, key):
    """只读开局前的两方消耗和参考权重，取不重复、基础禁用相近的英雄对。"""
    active = weights.keys() - unavailable
    shared = active - spent
    pairs = []
    for a in sorted(active & spent, key=lambda h: (-weights[h], int(h))):
        if not shared:
            break
        b = min(shared, key=lambda h: (abs(math.log(weights[h]/weights[a])), int(h)))
        shared.remove(b)
        pairs.append((a, b) if seed(key, a, b)[0] % 2 else (b, a))
    return sorted(pairs, key=lambda ab: seed("pair", key, ab))


def probability(weights, a, b):
    return weights[a] / (weights[a]+weights[b])


def prompt(pairs, weights, spent, names, side, arm):
    rows = []
    for a, b in pairs:
        r = {"left": names[a], "right": names[b], "prior": round(100*probability(weights, a, b), 2)}
        if arm == "context":
            r["exclusive"] = "left" if a in spent else "right"
        rows.append(r)
    return {"camp": ("蓝方", "红方")[side], "pairs": rows}


def plans(db, split):
    batches = cohorts(db, split)
    audit.verify_evidence(db, batches)
    items, labels, skipped = [], {}, {}
    for batch in batches:
        base, beta = ban_set.fit(db, batch)
        names = hero_names(db, [g.id for g in batch.reference])
        for g, played, used in states(db, batch):
            if g.number == 1:
                continue
            for s in (0, 1):
                key = g.id, s
                pairs = match(base[s], used[1-s], used[s], key)
                if not pairs:
                    skipped[key] = "no_pair"
                    continue
                for arm in sorted(ARMS, key=lambda label: seed("arm", key, label)):
                    items.append(Trial(key, arm, prompt(pairs, base[s], used[s], names, s, arm)))
                # 真实禁用只在本地构造事后标签，所有候选对均已固定。
                model = ban_set.predict(base[s], used[1-s], used[s], beta)
                record = {"match": g.match, "league": batch.league, "window": batch.key, "group": g.group,
                          "pairs": len(pairs), "both": 0, "targets": []}
                for i, (a, b) in enumerate(pairs):
                    left, right = a in played.bans[s], b in played.bans[s]
                    if left != right:
                        q = [probability(model[k].weights, a, b) for k in ("frequency", "depletion")]
                        record["targets"].append((i, int(left), *q))
                    else:
                        record["both"] += int(left)
                labels[key] = record
    return items, labels, skipped


def summary(rows):
    counts = {k: sum(r[k] for r in rows) for k in ("pairs", "both", "scorable")}
    counts["neither"] = counts["pairs"] - counts["both"] - counts["scorable"]
    result = {"sides": len(rows), **counts}
    for field in ("frequency", "depletion", "rule_gain", "prior", "context", "gain", "over_rule",
                  "prior_valid", "context_valid", "valid_gain"):
        result[field] = interval((r["match"], r.get(field)) for r in rows)
    return result


def grade(tasks, labels, replies=None):
    answers = {k: {} for k in labels}
    if replies is not None:
        for t in tasks:
            answers[t.key][t.label] = replies[Protocol.digest(t)]
    rows = []
    for key, example in labels.items():
        row = {k: v for k, v in example.items() if k != "targets"}
        targets = example["targets"]
        row["scorable"] = len(targets)
        if targets:
            row["frequency"] = fmean((p-y)**2 for _, y, p, _ in targets)
            row["depletion"] = fmean((q-y)**2 for _, y, _, q in targets)
            row["rule_gain"] = row["frequency"] - row["depletion"]
        if replies is not None:
            for label in ARMS:
                reply = answers[key][label]
                valid = reply.status == "ok"
                row[label+"_valid"] = int(valid)
                if targets:
                    row[label] = fmean(((reply.probabilities[i]/100 if valid else p)-y)**2
                                       for i, y, p, _ in targets)
            if targets:
                row["gain"] = row["prior"] - row["context"]
                row["over_rule"] = row["depletion"] - row["context"]
                if row["prior_valid"] and row["context_valid"]:
                    row["valid_gain"] = row["gain"]
        rows.append({"game": key[0], "camp": key[1], **row})
    return {"overall": summary(rows), "sides": rows,
            **{"by_"+key: {v: summary([r for r in rows if r[key] == v]) for v in sorted({r[key] for r in rows})}
               for key in ("league", "group")}}


def evaluate(db, split, run=None, *, directory=None):
    tasks, labels, skipped = plans(db, split)
    replies = recorded(tasks, run, Protocol, directory=directory) if run is not None else None
    return {"excluded": len(skipped), **grade(tasks, labels, replies)}
