"""按请求观察模型边界和 LangChain 实际执行的工具。只保留白名单字段。"""

import hashlib
import json
import re
from dataclasses import dataclass

import httpx
from openai import AsyncOpenAI

from bpmind.model.connection import ModelConnection
from bpmind.schemas import ChatAnswer, ChatRequest

from .schemas import Attempt, Execution, ModelCall, Observation, TokenUsage, Turn


@dataclass
class Budget:
    limit: int | None
    used: int = 0
    blocked: bool = False

    def reserve(self):
        if self.limit is not None and self.used >= self.limit:
            self.blocked = True
            raise ValueError("达到本批次模型调用上限")
        self.used += 1


def _id(value):
    if not isinstance(value, str) or not value.strip():
        return ""
    return hashlib.sha256(value.encode()).hexdigest()[:16]


def _object(text):
    try:
        obj = json.loads(text)
        return obj if isinstance(obj, dict) else {}
    except (TypeError, ValueError):
        return {}


def _objects(items):
    return [i for i in items if isinstance(i, dict)] if isinstance(items, list) else []


def token_usage(data):
    """兼容只报告合计的响应。缺失或自相矛盾的明细不填零。"""
    usage = data.get("usage")
    if not isinstance(usage, dict):
        return None, None
    total = usage.get("total_tokens")
    if type(total) is not int or total < 0:
        return None, None
    inp, out = usage.get("input_tokens"), usage.get("output_tokens")
    if type(inp) is not int or type(out) is not int or min(inp, out) < 0 or inp + out != total:
        return total, None

    def subset(group, key, limit):
        part = usage.get(group)
        count = part.get(key) if isinstance(part, dict) else None
        return count if type(count) is int and 0 <= count <= limit else None

    return total, TokenUsage(input=inp, output=out, cached=subset("input_tokens_details", "cached_tokens", inp),
                             reasoning=subset("output_tokens_details", "reasoning_tokens", out))


def _equivalent(turn, key, value, expected):
    if type(value) is type(expected) and value == expected:
        return True
    if not isinstance(value, str) or not isinstance(expected, str):
        return False
    if key in {"hero", "trigger", "candidate", "team"}:
        if value == turn.scope.get(key):
            return True
        if key == "hero" and any(h.hero_id == value and h.hero == expected for h in turn.context.history):
            return True
        return "".join(value.split()).casefold() == "".join(expected.split()).casefold()
    return False


def _attempt(item, turn):
    # 不记录模型生成的任意未知字符串。错误参数仍可按参数名定位。
    name = item.get("name")
    known = set(turn.allowed) | {"list_legal_heroes", "get_bp_relations", "get_hero_lane_stats",
                                 "get_event_stats", "get_hero_stats", "get_team_stats",
                                 "get_hero_relations", "get_player_stats"}
    raw = item.get("arguments")
    try:
        args = json.loads(raw)
    except (TypeError, ValueError):
        args = None
    safe = {}
    if not isinstance(args, dict) or args.keys() - turn.args.keys():
        safe["unexpected"] = True
    if isinstance(args, dict):
        for key, expected in turn.args.items():
            if key in args:
                v = args[key]
                safe[key] = expected if _equivalent(turn, key, v, expected) else "<不匹配>"
    return Attempt(name=name if isinstance(name, str) and name in known else "<未知工具>",
                   args=safe, call_id=_id(item.get("call_id")))


def _matches(text: str, expected: str):
    pattern = re.sub(r"\s+", "", expected)
    prefix = r"(?<!\d)" if pattern and pattern[0].isdigit() else ""
    suffix = r"(?!\d)" if pattern and pattern[-1].isdigit() else ""
    return bool(re.search(prefix + re.escape(pattern) + suffix, re.sub(r"\s+", "", text)))


def _scope_ok(data, turn):
    ref = turn.context.bp_reference
    return bool(ref and data.get("limitedSeries") is True and data.get("leagueId") == ref.league_id
                and data.get("start") == ref.start and data.get("before") == ref.before
                and (turn.reference_games is None or data.get("games") == turn.reference_games)
                and all(ref.start <= row.get("lastSeen", "") < ref.before for row in data.get("rows", [])))


def _recommendations(reply, turn):
    # 只识别题面约定的明确推荐。描述对方已选英雄不算推荐。
    text = reply.split("【本手建议】")[-1]
    names = {hero.name: hero.id for hero in turn.context.legal_heroes}
    ids = []
    for match in re.finditer(r"(?:本手推荐|本手建议|推荐|建议|首选)\s*[:：]?\s*(?:优先)?(?:禁用|选择|选用|禁|选|拿)?"
                             r"\s*([^。！？；，,\n]+)", text.replace("**", "")):
        for token in re.split(r"[、/]|或(?:者)?", match[1]):
            name = re.split(r"[(（\s]", token.strip(), 1)[0].strip("「」【】《》*")
            if name and (name in names or re.fullmatch(r"[\w·]{1,8}", name)):
                ids.append(names.get(name, "<不在候选池>"))
    return ids


class Capture:
    def __init__(self, turn: Turn, request: ChatRequest, obs: Observation, budget: Budget):
        self.turn, self.request, self.obs, self.budget = turn, request, obs, budget
        self.incomplete = False
        self.review_markers = set()

    async def on_request(self, request: httpx.Request):
        # 在实际发送前计数，包括超时、上游拒绝和每次工具回填。
        self.budget.reserve()
        payload = json.loads(await request.aread())
        items = payload.get("input", [])
        messages = []
        for item in items:
            if item.get("role") in ("user", "assistant"):
                text = item["content"]
                messages.append(text if isinstance(text, str) else "".join(p.get("text", "") for p in text))
        results = [i for i in items if i.get("type") == "function_call_output"]
        call = ModelCall(tools=[t["name"] for t in payload.get("tools", [])],
                         required=payload.get("tool_choice") == "required", has_result=bool(results))
        self.obs.calls.append(call)
        snapshot = _object(messages[0]) if messages else {}
        if "legalHeroes" in snapshot:
            call.snapshot = True
            visible = self.turn.context.model_dump(by_alias=True, exclude_none=True,
                                                   exclude={"bp_reference", "shared_pick_ids", "blue_team_id", "red_team_id"})
            extras = {"laneGaps"} if snapshot.get("history") else set()
            if "decision" in snapshot:
                from bpmind.draft.decision import decision

                plan = decision(self.turn.context)
                if snapshot["decision"] == plan.model_dump(by_alias=True):
                    extras.add("decision")
                    by_id = {h["id"]: h for h in visible["legalHeroes"]}
                    visible["legalHeroes"] = [by_id[h] for h in plan.shortlist]
            if self.turn.context.bp_reference:
                extras.update(("bpEvidence", "choiceEvidence"))
            call.snapshot_matches = {k: v for k, v in snapshot.items() if k not in extras} == visible
            if self.turn.reference_games is not None:
                valid = _scope_ok(snapshot.get("bpEvidence", {}), self.turn)
                self.obs.reference_ok = self.obs.reference_ok is not False and valid
            messages = messages[1:]
        if results and not call.tools and self.turn.reference_games is not None:
            data = _object(results[-1]["output"])
            self.obs.reference_ok = bool(self.obs.reference_ok and _scope_ok(data, self.turn)
                                         and _equivalent(self.turn, "hero", data.get("hero"), self.turn.args["hero"])
                                         and data.get("turn") == self.turn.args["turn"])
        self._conversation(messages, call)
        if self.turn.route == "mixed":
            if results:
                for fact in _object(results[0]["output"]).get("facts", []):
                    self.review_markers.add(fact["label"])
                    if "/" in fact["value"]:
                        self.review_markers.add(fact["value"].split("（")[0])
            elif len(self.obs.calls) == 3:
                whole = json.dumps(payload, ensure_ascii=False)
                markers = self.review_markers | set(self.turn.facts) | set(self.turn.facts.values())
                call.isolated = (call.isolated and call.snapshot_matches is True
                                 and not payload.get("previous_response_id")
                                 and not any(token in whole for token in markers))

    def _conversation(self, messages, call):
        old = self.request.messages[:-1]
        if self.turn.route == "mixed" and len(self.obs.calls) == 3:
            # 这个独立请求只能有快照和本手子句。
            prefix = "仅按当前局面给出本手建议。"
            clause = messages[0].removeprefix(prefix) if len(messages) == 1 else ""
            call.isolated = bool(call.snapshot and not call.has_result and not call.tools and clause
                                 and clause.startswith(("本手", "这手", "当前", "现在"))
                                 and clause in self.turn.question)
            return
        if self.turn.route in ("review", "mixed"):
            expected = []
            if old and old[-1].review:
                scope = old[-1].review.model_dump_json(exclude_none=True)
                expected = [old[-2].prompt_content, "上次查询范围 " + scope]
                call.prior_scope = expected[-1] in messages
            call.isolated = not call.snapshot and messages == [*expected, self.turn.question]
        else:
            # 与前端保留的历史问答对逐项比对，复盘范围不能流入普通问答。
            expected = [m.prompt_content for i in range(0, len(old), 2) if not old[i+1].review
                        for m in old[i:i+2]]
            call.isolated = messages == [*expected, self.turn.question]
        if old:
            self.obs.history_ok = self.obs.history_ok is not False and call.isolated

    async def on_response(self, response: httpx.Response):
        if not response.is_success:
            return
        data = _object(await response.aread())
        call = self.obs.calls[-1]
        self.incomplete = data.get("status") == "incomplete"
        call.tokens, call.usage = token_usage(data)
        for item in _objects(data.get("output")):
            if item.get("type") == "function_call":
                call.attempts.append(_attempt(item, self.turn))
            if item.get("type") != "message" or not call.has_result:
                continue
            for part in _objects(item.get("content")):
                value = _object(part.get("text"))
                if "callId" in value:
                    self.obs.citation = _id(value["callId"])
                    hero = value.get("exampleHeroId")
                    if hero is not None:
                        self.obs.example = str(hero) if re.fullmatch(r"[1-9]\d{0,9}", str(hero)) else "<无效>"
                    indices = value.get("indices")
                    if isinstance(indices, list) and all(type(n) is int for n in indices):
                        self.obs.selected = indices

    def tools(self, runs):
        for run in runs:
            if run.run_type == "tool":
                message = (run.outputs or {}).get("output")
                success = not run.error and getattr(message, "status", None) == "success"
                self.obs.executions.append(Execution(
                    name=run.name, call_id=_id(getattr(message, "tool_call_id", "")),
                    status="success" if success else "error"))
            self.tools(run.child_runs or [])

    def answer(self, answer: ChatAnswer):
        obs = self.obs
        obs.answered = bool(answer.reply.strip())
        if self.turn.reference_games is not None:
            text = re.sub(r"\s+", "", answer.reply).rstrip("。.")
            obs.contains = [text == word for word in self.turn.contains]
        else:
            obs.contains = [_matches(answer.reply, word) for word in self.turn.contains]
        if self.turn.recommendation:
            obs.recommendation_ids = _recommendations(answer.reply, self.turn)
        if evidence := answer.evidence:
            obs.evidence_id = _id(evidence.callId)
            obs.heroes = [hero.id for hero in evidence.heroes]
            obs.lane, obs.unknown_lanes = evidence.lane, evidence.unknownLaneCount
            names = {h.id: h.name for h in self.turn.context.legal_heroes}
            listing = "、".join(names.get(h, "<未知>") for h in obs.heroes)
            obs.display_ok = (f"共 {len(obs.heroes)} 名。" in answer.reply
                              and (not listing or listing + "。" in answer.reply))
        if review := answer.analyticsEvidence:
            obs.evidence_id = _id(review.callId)
            obs.scope = review.scope.model_dump(exclude_none=True) if review.scope else {}
            obs.facts = [(fact.label, fact.value) for fact in review.facts]
            lines = set(answer.reply.split("【本手建议】")[0].splitlines())
            obs.shown = [i for i, (label, value) in enumerate(obs.facts) if f"{label}  {value}" in lines]


class ObservedConnection(ModelConnection):
    """使用与正式咨询相同的模型配置，禁止 SDK 自动重试和重定向。"""

    def __init__(self, source: ModelConnection, capture: Capture, transport=None):
        super().__init__(source.provider, source.model, source.api_key, source.base_url)
        self.capture = capture
        self.transport = transport

    def client(self):
        http = httpx.AsyncClient(transport=self.transport, follow_redirects=False, timeout=25.0,
                                 event_hooks={"request": [self.capture.on_request],
                                              "response": [self.capture.on_response]})
        client = AsyncOpenAI(api_key=self.api_key, base_url=self.endpoint, http_client=http,
                             max_retries=0, timeout=25.0)
        client.organization = client.project = None
        return client
