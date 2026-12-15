"""合成回归题。预期权限手工标注，故障注入不进入真实模型批次。"""

import json
from pathlib import Path

from bpmind.schemas import Context

from ..schemas import Case, Turn

FIXTURE = Path(__file__).with_name("fixtures") / "synthetic.json"
CANDIDATES = "list_legal_heroes"


def _position(pool, after_ban=False):
    history = [dict(side="blue", kind="ban", heroId=pool[0]["id"], hero=pool[0]["name"])] if after_ban else []
    return Context(
        game=1, bestOf=3, globalBP=True, gameVersion="合成局面", phase="第一轮禁用",
        turn=len(history) + 1, side="red" if after_ban else "blue", team="B" if after_ban else "A",
        kind="ban", history=history, legalHeroes=pool[len(history):],
    )


def _lookup(ctx, question="本手有哪些游走可禁？", lane="游走", fault=None):
    return Turn(
        context=ctx, question="请调用候选工具核对，" + question, route="agent", allowed=[CANDIDATES], required=True,
        tool=CANDIDATES, args={"lane": lane}, fault=fault, expected_status="invalid" if fault else "ok",
    )


def cases() -> list[Case]:
    fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
    start, second = (_position(fixture["pool"], after) for after in (False, True))
    conversation = []
    for item in fixture["conversation"]:
        ctx = second if item.get("afterBan") else start
        if item.get("local"):
            conversation.append(Turn(context=ctx, question=item["question"], route="local", contains=item["contains"]))
        else:
            conversation.append(_lookup(ctx, item["question"], item["lane"]))

    direct = Turn(context=start, question="请给本手禁用建议，只回答本手推荐：英雄名。",
                  route="direct", reply="本手推荐：合成甲。", recommendation=True)
    optional = [CANDIDATES, "get_hero_lane_stats"]
    turns = {
        "fit": Turn(context=start, question="本手补位", route="local", contains=["本手为禁用"]),
        "direct": direct,
        "all": _lookup(start, "本手可以禁哪些英雄？", None),
        "auto-text": Turn(context=start, question="合成甲的图鉴分路是什么？", route="agent",
                          allowed=optional, reply="合成甲的图鉴分路是游走。", contains=["游走"]),
        "auto-lookup": Turn(context=start, question="请调用候选工具核对本手游走名单。", route="agent",
                            allowed=optional, tool=CANDIDATES, args={"lane": "游走"}),
    }
    for fault in ("bad_args", "omitted", "parallel", "repeat", "bad_citation", "bad_hero"):
        turns[fault] = _lookup(start, fault=fault)
    for fault, status in (("unauthorized", "invalid"), ("timeout", "timeout"), ("provider", "provider")):
        turns[fault] = direct.model_copy(update={"fault": fault, "expected_status": status})

    return [
        Case(id="synthetic-change", suite="synthetic", turns=conversation),
        *(Case(id=f"synthetic-{key}", suite="synthetic", turns=[turn]) for key, turn in turns.items()),
    ]
