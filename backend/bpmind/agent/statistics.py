"""按本轮工具记录生成统计回答。模型的自由文本不能增加数字或战术结论。"""

import json
import re

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from ..history.temporal import label
from ..schemas import ChatAnswer
from ..tools.bp_relations import starts
from ..services.telemetry import record
from .bindings import BPTurn, TOOLS


def _lanes(data, args, suggested):
    if any(data.get(key) != (value.strip() if value else None) for key, value in args.items()):
        raise ValueError("分路查询条件不符。")
    rows = data["rows"]
    if not rows:
        return "该范围没有匹配记录。", []
    hero = data["hero"]
    league = data["league"]
    lines = [f"{hero} · {league or '已收录赛事'}"]
    if data["start"] or data["end"]:
        lines.append(f"开赛日从 {data['start'] or '最早记录'} 至 {data['end'] or '最新记录'}。")
    for row in rows:
        lane, count = row["position_name"], row["appearances"]
        repeated = row["repeated_lane_appearances"]
        if not lane:
            lines.append(f"分路缺失 {count} 次，不计入占比。")
            continue
        # 仅允许简答逐字匹配唯一、完整、无重复的统计；其余情况展示分母和缺失标注。
        if league and len(rows) == 1 and not repeated and count == row["total_appearances"]:
            short = f"{hero}在这项赛事走{lane} {count} 次。"
            if suggested == short:
                return short, [0]
        total = row["known_appearances"]
        line = f"{lane} {count} 次，占已知分路的 {count}/{total}（{count / total:.1%}）。"
        if repeated:
            line += f"其中 {repeated} 次同队有重复分路标注。"
        lines.append(line)
    lines.append("分路来自赛事标注，不能据此确定实际走线。")
    return "\n".join(lines), list(range(len(rows)))


_KINDS = {"partner": "同队搭配", "response": "对方亮出后选用", "breakup": "对方亮出后禁用", "protect": "己方亮出后禁用"}


def _relations(data, args, ref, question):
    games, rows = data["games"], data["rows"]
    if not games:
        return "指定范围没有可核对的比赛记录。", []
    if not rows and not data.get("league"):
        return "指定范围内暂无足够的搭配样本。", []
    if (not ref or data["start"] not in {d.isoformat() for d in starts(ref)} or data["before"] != ref.cutoff.isoformat()
            or (ref.league_id and data["leagueId"] != ref.league_id)
            or data["limitedSeries"] != bool(ref.match_ids)
            or data["hero"] != args["hero"].strip() or data["turn"] != args["turn"]):
        raise ValueError("关系查询范围不符。")
    # 关系引用的第 0 行为查询范围与样本总数，随后按工具输出顺序记录明细。
    if re.search(r"只(?:回答|说|报)[^。！？]*样本[^。！？]*(?:几|多少)局", question):
        return f"{games}局。", [0]
    subset = "指定系列赛" if data["limitedSeries"] else "参考期"
    lines = [f"{data['league']} · {subset} {games} 局（{data['start']} 起，{data['before']} 前）。"]
    if not rows:
        lines.append("没有达到展示条件的关系样本。")
    for row in rows:
        anchor = "、".join(data["heroes"][i] for i in row["anchorIds"])
        heroes = "、".join(data["heroes"][i] for i in row["heroIds"])
        window = "第 " + "、".join(map(str, row["turns"])) + " 手" if row["turns"] else ""
        base = "全部单方阵容" if row["kind"] == "partner" else "同窗口无该前提"
        lines.append(f"{anchor} · {window}{_KINDS[row['kind']]}{heroes} "
                     f"{row['hits']}/{row['opportunities']}，{base} {row['baseHits']}/{row['baseOpportunities']}。{label(row)}")
    if data.get("truncated"):
        lines.append("仅展示部分关系。")
    lines.append("比赛服版本未知。频率差异不能证明克制或胜率收益。")
    return "\n".join(lines), list(range(len(rows) + 1))


def statistics_answer(turn: BPTurn, messages, suggested: str) -> ChatAnswer:
    request, result = messages[-3:-1]
    if (not isinstance(request, AIMessage) or len(request.tool_calls) != 1
            or not isinstance(result, ToolMessage) or result.status != "success"
            or not result.tool_call_id or not isinstance(result.content, str)):
        raise ValueError("缺少本次统计查询。")
    call, = request.tool_calls
    if call["name"] != result.name or call["id"] != result.tool_call_id:
        raise ValueError("统计引用与查询不符。")
    spec = turn.require_tool(result.name)
    args = spec.arguments.model_validate(call["args"]).model_dump()
    data = json.loads(result.content)
    if not isinstance(data, dict):
        raise ValueError("统计结果格式无效。")
    if "error" in data:
        record("statistics", "partial", kind="answer", call_id=result.tool_call_id, reason="missing_data")
        return ChatAnswer(reply="当前统计数据暂不可用，请稍后重试。")
    try:
        if spec is TOOLS["lanes"]:
            reply, refs = _lanes(data, args, suggested)
        elif spec is TOOLS["relations"]:
            question = next((m.text for m in reversed(messages[:-3]) if isinstance(m, HumanMessage)), "")
            reply, refs = _relations(data, args, turn.position.bp_reference, question)
        else:
            raise ValueError("未授权的统计工具。")
    except (KeyError, IndexError, TypeError, ZeroDivisionError) as exc:
        raise ValueError("统计结果格式无效。") from exc
    record("statistics", "ok", kind="answer", call_id=result.tool_call_id, refs=refs)
    return ChatAnswer(reply=reply)
