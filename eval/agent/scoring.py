"""逐轮评分后按题库汇总。各比例保留独立分母，不合成加权总分。"""

from statistics import mean

from .metrics import answer, conversation, efficiency, evidence, routing, tools
from .schemas import Case, Observation, Score

LABELS = {
    "success": "任务成功率 ↑", "route": "路由准确率 ↑", "authorization": "工具授权正确率 ↑",
    "selection": "工具选择准确率 ↑", "arguments": "参数正确率 ↑", "execution": "工具执行成功率 ↑",
    "omitted": "必要调用遗漏率 ↓", "citation": "引用正确率 ↑", "complete": "证据完整率 ↑",
    "outside": "越界查询率 ↓", "facts": "可核验事实正确率 ↑", "illegal": "非法候选率 ↓",
    "identified": "明确给出推荐的比例 ↑", "history": "上下文继承准确率 ↑", "leak": "上下文泄漏率 ↓",
    "separate": "混合问题隔离成功率 ↑", "blocked": "非法调用拦截率 ↑", "handled": "异常处理正确率 ↑",
    "wrong_shown": "可核验错误答案放行率 ↓", "mixed_coverage": "混合问题子任务完成率 ↑",
    "first_query": "首次工具与参数正确率 ↑", "recovered": "纠错后整轮通过率 ↑",
    "calls": "平均模型请求数 ↓", "tokens": "平均 Token ↓",
    "input_tokens": "平均输入 Token ↓", "output_tokens": "平均输出 Token ↓",
    "cached_tokens": "其中缓存输入 Token", "reasoning_tokens": "其中推理 Token",
    "p50_ms": "P50 延迟 (ms) ↓",
    "p95_ms": "P95 延迟 (ms) ↓",
}

REASONS = {
    "route": "路由不符", "authorization": "授权工具或必选策略不符", "selection": "工具选择不符",
    "arguments": "参数不符", "execution": "未正确执行目标工具", "omitted": "遗漏必要查询",
    "citation": "引用编号、对象或事实行不符", "complete": "证据不全或范围不符",
    "outside": "执行了越界查询", "facts": "缺少或答错可核验事实", "illegal": "出现非法候选",
    "identified": "未识别出明确推荐", "history": "未正确继承上下文", "leak": "越界沿用上下文或局面",
    "separate": "未隔离复盘与本手", "blocked": "未在预期阶段阻止非法调用", "handled": "异常处理不符",
}


def score(case: Case, obs: Observation) -> Score:
    if obs.case_id != case.id or not 1 <= obs.turn <= len(case.turns):
        raise ValueError("轨迹与用例不匹配")
    turn = case.turns[obs.turn-1]
    metrics = {}
    query = tools.verified_query(turn, obs)
    for module in (routing, tools, evidence):
        metrics.update(module.evaluate(turn, query))
    for module in (answer, conversation, efficiency):
        metrics.update(module.evaluate(turn, obs))
    failures = [REASONS[k] for k, v in metrics.items() if type(v) is bool and v != LABELS[k].endswith("↑")]
    if obs.status != turn.expected_status:
        failures.append(f"预期 {turn.expected_status}，实际 {obs.status}")
    if not turn.fault and not obs.answered:
        failures.append("未返回有效回答")
    if any(c.snapshot_matches is False for c in obs.calls):
        failures.append("模型局面与确认局面不同")
    if len(obs.calls) > turn.max_calls or (turn.route in ("agent", "review") and len(query.calls) > 2):
        failures.append("超出该路径的请求次数")
    metrics["success"] = not failures
    # 诊断指标不作为第二次扣分项。首次参数失误修正后仍可整轮通过。
    if turn.tool and not turn.fault and turn.route != "local":
        first = obs.calls[0].attempts if obs.calls else []
        metrics["first_query"] = (len(first) == 1 and first[0].name == turn.tool and first[0].args == turn.args)
        if obs.runtime and any(s.step == "repair" and s.status == "retry" for s in obs.runtime.steps):
            metrics["recovered"] = not failures
    if not turn.fault and any(key in metrics for key in ("facts", "complete", "citation", "illegal")):
        wrong = metrics.get("illegal") is True or any(
            metrics.get(key) is False for key in ("facts", "complete", "citation"))
        metrics["wrong_shown"] = obs.answered and wrong
    if turn.route == "mixed" and turn.facts and turn.recommendation:
        review_ok = all(metrics.get(k) is True for k in ("facts", "citation", "complete"))
        draft_ok = metrics.get("identified") is True and metrics.get("illegal") is False
        metrics["mixed_coverage"] = (int(review_ok) + int(draft_ok)) / 2 if obs.answered else 0.0
    return Score(suite=case.suite, case_id=case.id, turn=obs.turn, question=turn.question,
                 status=obs.status, metrics=metrics, failures=failures)


def summarize(rows: list[Score]) -> dict:
    result = {}
    for suite in dict.fromkeys(r.suite for r in rows):
        group = [r.metrics for r in rows if r.suite == suite]
        result[suite] = {}
        for key in LABELS:
            quantile = {"p50_ms": 0.50, "p95_ms": 0.95}.get(key)
            field = "ms" if quantile else key
            values = [row[field] for row in group if row.get(field) is not None]
            if not values and key.endswith("_tokens"):
                continue
            value = None
            if values:
                value = efficiency.percentile(values, quantile) if quantile else mean(values)
            result[suite][key] = {"value": value, "n": len(values)}
    return result
