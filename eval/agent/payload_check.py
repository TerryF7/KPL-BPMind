"""离线比较候选查询的完整回填、简写回填和确定性本地生成。仅写入新目录。"""

import argparse
import asyncio
import csv
import json
from pathlib import Path

import httpx
from langsmith import tracing_context

from bpmind.model.connection import ModelConnection
from bpmind.schemas import ChatRequest, Message
from bpmind.services.coach import consult
from bpmind.services.routing import TOOL_REQUEST, plan_turn
from bpmind.tools.legal_heroes import Citation, Lookup, lookup, verified_answer
from kpl_core.dataset import VERSION

from .cases import replay, synthetic
from .mock import Simulator
from .schemas import Observation
from .trace import Budget, Capture, ObservedConnection


def encode(data):
    return json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def compact_result(payload):
    """只改传给模拟模型的工具回填，先用同一请求的局面逐字段还原并比对。"""
    messages = payload["input"]
    position = json.loads(next(m["content"] for m in messages if m.get("role") == "user"))
    catalog = {h["id"]: {"id": h["id"], "name": h["name"], "lanes": h["lanes"]}
               for h in position["legalHeroes"]}
    result, = (m for m in messages if m.get("type") == "function_call_output")
    original = json.loads(result["output"])
    if original["callId"] != result["call_id"]:
        raise ValueError("查询编号不匹配")
    ids = [h["id"] for h in original["heroes"]]
    lane = original["lane"]
    if ids != [k for k, h in catalog.items() if not lane or lane in h["lanes"]]:
        raise ValueError("候选集合或顺序不匹配")
    if original["unknownLaneCount"] != sum(not h["lanes"] for h in catalog.values()):
        raise ValueError("未知分路数不匹配")
    reduced = dict(original, heroes=[{"id": hid} for hid in ids])
    restored = dict(reduced, heroes=[catalog[h["id"]] for h in reduced["heroes"]])
    if restored != original:
        raise ValueError("无法从本轮快照无损还原证据")
    return result, encode(reduced).decode()


async def measure(turn, compact):
    # 显式要求工具，避免名单的本地快路径跳过对照请求。
    if turn.route == "local":
        turn = turn.model_copy(update={"question": TOOL_REQUEST + turn.question, "route": "agent",
                                      "allowed": ["list_legal_heroes"], "required": True})
    request = ChatRequest(context=turn.context, messages=[Message(role="user", content=turn.question)])
    capture = Capture(turn, request, Observation(case_id="diagnostic", turn=1, status="interrupted"), Budget(2))
    simulator = Simulator(turn)
    sizes = {}

    def respond(req):
        payload = json.loads(req.content)
        if encode(payload) != req.content:
            raise ValueError("SDK 序列化已变，需重新核查测量口径")
        if simulator.number == 0:
            sizes["first"] = len(req.content)
        else:
            result, reduced = compact_result(payload)
            if compact:
                result["output"] = reduced
            sizes["result"] = len(result["output"].encode())
            sizes["second"] = len(encode(payload))
            req = httpx.Request("POST", "https://offline.invalid", content=encode(payload))
        return simulator(req)

    source = ModelConnection("openai", "offline-script", "offline-only", "https://offline.invalid")
    with tracing_context(enabled=False):
        answer = await consult(request, lambda: ObservedConnection(source, capture, httpx.MockTransport(respond)))
    if simulator.number != 2 or not answer.evidence:
        raise ValueError("需要一次模型选工具与一次回填引用")
    return answer, sizes


def local(turn):
    policy = plan_turn(turn.context, turn.question)
    if policy.candidates != "required" or len(policy.requested_lanes) > 1:
        raise ValueError("不能把开放式问题按确定性名单处理")
    lane = policy.requested_lanes[0] if policy.requested_lanes else None
    evidence = lookup(turn.context, Lookup(lane=lane), "call_mock_1")
    sample = evidence.heroes[0].id if evidence.heroes else None
    return verified_answer(turn.context, evidence, Citation(callId=evidence.callId, exampleHeroId=sample))


async def check(turn):
    full, before = await measure(turn, False)
    reduced, after = await measure(turn, True)
    if before["first"] != after["first"] or not full == reduced == local(turn):
        raise ValueError("简写回填或本地生成改变了答复或证据")
    return {"heroes": len(full.evidence.heroes), "first": before["first"],
            "full": before["result"], "short": after["result"],
            "full_request": before["second"], "short_request": after["second"]}


def scenarios():
    for case in replay.cases():
        if not case.id.endswith("-pool"):
            continue
        turn, = case.turns
        yield "指定分路", case.id, turn
        yield "全部候选", case.id, turn.model_copy(update={"question": "本手能选哪些英雄？", "args": {"lane": None}})
    conversation = next(c for c in synthetic.cases() if c.id == "synthetic-change")
    for i, turn in enumerate(conversation.turns):
        if turn.tool == "list_legal_heroes":
            yield "合成边界", f"{conversation.id}-{i+1}", turn


async def verify(out):
    rows = [dict(group=group, case=key, **await check(turn)) for group, key, turn in scenarios()]
    lines = ["# 候选查询的请求体与本地生成对照", "",
             f"KPL-Dataset v{VERSION} 年总短窗的 35 个红方末选前缀，每局分别询问指定分路和全部候选。"
             "两种问法共用同一批局面。合成边界另测空名单、分路未知、双分路及禁用后局面，每轮独立提交。", "",
             "完整与简写组均调用咨询服务，模型由本机 MockTransport 模拟。简写组只在模拟传输端将工具结果的 "
             "heroes 元素替换为仅含 id 的对象，保留顺序、callId、lane 和 unknownLaneCount。"
             "逐项核对同一请求的 legalHeroes 能恢复原始证据，服务端仍保留完整证据。"
             "本地组由规则确定查询分路，调用相同查询和引用校验器，不请求模型。", "",
             "## 模拟模型的 UTF-8 字节数", "",
             "按组求和。回填只计函数结果字符串，第二次请求含转义、上下文与结构化输出约束。"
             "两次请求合计还含首次请求。首轮问题及提示固定，各组采用同一模拟调用编号。", "",
             "| 问法 | 样本 | 计量对象 | 完整 ↓ | 简写 ↓ | 减少 ↑ |",
             "|---|---:|---|---:|---:|---:|"]
    for group in dict.fromkeys(r["group"] for r in rows):
        sample = [r for r in rows if r["group"] == group]
        for name, cols in [("工具回填", ("full", "short")), ("第二次请求", ("full_request", "short_request")),
                           ("两次请求合计", ("full_request", "short_request"))]:
            a, b = [sum(r[key] + (r["first"] if name == "两次请求合计" else 0) for r in sample) for key in cols]
            lines.append(f"| {group} | {len(sample)} | {name} | {a:,} | {b:,} | {1-b/a:.2%} |")
    lines.extend(["", "## 结论与限制", "",
                  f"共 {len(rows)} 组同题对照，{sum(r['heroes']==0 for r in rows)} 个空结果。"
                  "全部通过逐字段还原检查，三种方式的最终名单、答复、分路、未知分路数量和调用编号一致。"
                  "完整与简写均为每题 2 次模拟模型请求。本地组每题 0 次，仅验证确定性名单生成，未更改产品路由。", "",
                  "建议明确的本手完整名单优先评估本地路径，保留原有许可判断和证据校验。"
                  "需要模型消歧时保留当前协议。简写只能减少部分请求字节，采用前需另测真实模型的引用正确率。"
                  "此处不含网络压缩、响应和请求头。字节数不能换算为 Token、价格或模型时延。"
                  "未获准调用真实模型，无法判定按任务复杂度分配不同模型的净收益。", "",
                  "[逐题明细](bytes.csv)。使用新输出目录复算。", "",
                  "`uv run --offline --locked python -m eval.agent.payload_check --output data/verification/agent-payload-repeat`", ""])
    out.mkdir(parents=True, exist_ok=False)
    with (out / "bytes.csv").open("x", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)
    (out / "report.md").write_text("\n".join(lines), encoding="utf-8")
    print(out / "report.md")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    asyncio.run(verify(parser.parse_args().output))
