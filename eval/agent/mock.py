"""仅替换模型的 HTTP 响应。候选、赛事事实与调用编号都取自本轮真实工具输出。"""

import json

import httpx

from .schemas import Turn


def _call(name, arguments, number):
    return {
        "type": "function_call", "id": f"fc_{number}", "name": name,
        "call_id": f"call_mock_{number}", "arguments": json.dumps(arguments, ensure_ascii=False),
    }


def _message(content):
    text = content if isinstance(content, str) else json.dumps(content, ensure_ascii=False)
    return {
        "type": "message", "id": "msg_mock", "status": "completed", "role": "assistant",
        "content": [{"type": "output_text", "text": text, "annotations": []}],
    }


def _result(item):
    # 缺少报告或实体未找到时，工具返回自然语言错误，复盘仍需提交空引用。
    try:
        result = json.loads(item["output"])
    except json.JSONDecodeError:
        return {}
    return result if isinstance(result, dict) else {}


class Simulator:
    """每次咨询创建一个实例。脚本不会根据实际开放的工具调整首次选择。"""

    def __init__(self, turn: Turn):
        self.turn = turn
        self.number = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.number += 1
        if self.turn.fault == "timeout":
            raise httpx.ReadTimeout("模拟模型超时", request=request)
        if self.turn.fault == "provider":
            return httpx.Response(429, json={"error": {"message": "模拟限流"}})
        payload = json.loads(request.content)
        return httpx.Response(200, json={
            "id": f"resp_mock_{self.number}", "object": "response", "created_at": 0,
            "status": "completed", "model": payload["model"], "output": self._output(payload),
            "parallel_tool_calls": False, "tool_choice": payload.get("tool_choice", "auto"),
            "tools": payload.get("tools", []), "text": payload.get("text", {"format": {"type": "text"}}),
        })

    def _output(self, payload):
        turn = self.turn
        if self.number == 1:
            if turn.fault == "unauthorized":
                return [_call("list_legal_heroes", {"lane": "游走"}, 1)]
            if turn.fault == "omitted":
                return [_message("未查询候选。")]
            if turn.tool is None:
                return [_message(turn.reply)]
            if turn.fault == "parallel":
                return [_call(turn.tool, turn.args, n) for n in (1, 2)]
            args = {"lane": "中路"} if turn.fault == "bad_args" else turn.args
            return [_call(turn.tool, args, 1)]

        if self.number == 3 and turn.route == "mixed":
            return [_message(turn.reply)]
        results = [part for part in payload["input"] if part.get("type") == "function_call_output"]
        if self.number == 2 and payload.get("tools") and results:
            if _result(results[0]).get("error") in ("invalid_arguments", "no_match", "intent_mismatch"):
                return [_call(turn.tool, turn.args, 2)]
        if self.number not in (2, 3) or len(results) != self.number - 1:
            raise AssertionError("模拟模型收到未预期的额外请求")
        if turn.fault == "repeat":
            return [_call(turn.tool, turn.args, 2)]

        item = results[-1]
        result = _result(item)
        call_id = "wrong_call_id" if turn.fault == "bad_citation" else item["call_id"]
        if turn.tool == "list_legal_heroes":
            heroes = result.get("heroes", [])
            hero = heroes[0]["id"] if heroes else None
            return [_message({"callId": call_id, "exampleHeroId": "999" if turn.fault == "bad_hero" else hero})]
        if turn.route in ("review", "mixed"):
            rows = [i for i, fact in enumerate(result.get("facts", [])) if fact["label"] in turn.facts]
            return [_message({"callId": call_id, "indices": rows[:8]})]
        if turn.tool == "get_bp_relations":
            return [_message(f'{result["games"]}局。' if "games" in result else "缺少数据。")]
        return [_message(turn.reply)]
