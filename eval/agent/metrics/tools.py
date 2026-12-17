"""区分模型选择、系统执行、系统拒绝。故障注入单独验收，不计入正常选择率。"""

BLOCK = {"unauthorized", "parallel", "bad_args", "repeat"}


def verified_query(turn, obs):
    """只为权限、查询和引用评分合并已核验的重试。原始请求与消耗单独计数。"""
    if not obs.runtime or turn.fault:
        return obs
    retries = [s for s in obs.runtime.steps if s.status == "retry"]
    executions = list(obs.executions)
    for step in retries:
        if step.reason != "storage":
            continue
        for i, execution in enumerate(executions[:-1]):
            next_read = executions[i + 1]
            if (execution.status == "error" and execution.name == step.step == next_read.name
                    and step.callId == next_read.call_id):
                executions.pop(i)
                break
    if len(executions) != len(obs.executions):
        obs = obs.model_copy(update={"executions": executions})

    repairs = [s for s in retries if s.step == "repair"]
    if len(repairs) != 1 or len(obs.calls) != 3 or turn.route not in ("agent", "review"):
        return obs
    first, correction, final = obs.calls
    if len(first.attempts) != 1 or len(correction.attempts) != 1:
        return obs
    original, fixed = first.attempts[0], correction.attempts[0]
    repair = repairs[0]
    if not (original.name in first.tools and correction.tools == [original.name] and correction.required
            and correction.has_result and final.has_result and fixed.name == original.name
            and original.call_id == repair.callId and fixed.call_id and fixed.call_id != original.call_id):
        return obs
    if repair.reason == "no_match":
        if (len(executions) != 2 or executions[0].call_id != original.call_id
                or executions[0].name != original.name or executions[0].status != "success"):
            return obs
        executions = executions[1:]
    elif repair.reason not in ("invalid_arguments", "intent_mismatch") or len(executions) != 1:
        return obs
    return obs.model_copy(update={
        "calls": [first.model_copy(update={"attempts": [fixed]}), final], "executions": executions,
    })


def evaluate(turn, obs):
    attempts = [a for c in obs.calls for a in c.attempts]
    executed = obs.executions
    out = {}
    if turn.fault:
        # 先发生真实的故障，再验证拦截发生在正确阶段。
        count = int(turn.fault in {"repeat", "bad_citation", "bad_hero"})
        attempted = {
            "unauthorized": len(attempts) == 1 and attempts[0].name not in turn.allowed,
            "bad_args": len(attempts) == 1 and attempts[0].args != turn.args,
            "parallel": bool(obs.calls and len(obs.calls[0].attempts) > 1),
            "omitted": not attempts,
            "repeat": len(obs.calls) == 2 and bool(obs.calls[-1].attempts),
            "bad_citation": bool(obs.citation and attempts and obs.citation != attempts[0].call_id),
            "bad_hero": bool(obs.example and obs.example not in {h.id for h in turn.context.legal_heroes}),
            "timeout": True,
            "provider": True,
        }[turn.fault]
        blocked = (attempted and len(executed) == count and not obs.answered
                   and len(obs.calls) == count + 1 and obs.status == turn.expected_status)
        if turn.fault in BLOCK:
            out["blocked"] = blocked
        out["handled"] = blocked
    elif turn.tool and turn.route != "local":
        chosen = len(attempts) == 1 and attempts[0].name == turn.tool
        out.update(selection=chosen, arguments=chosen and attempts[0].args == turn.args,
                   omitted=not attempts,
                   execution=bool(chosen and len(executed) == 1 and executed[0].name == turn.tool
                                  and executed[0].call_id == attempts[0].call_id
                                  and executed[0].status == "success"))
    elif obs.calls:
        # auto 可选择不查，额外查询仍须满足本手授权和参数约束。
        out["selection"] = not attempts or (not turn.required and len(attempts) == 1
                                             and attempts[0].name in turn.allowed)
    if turn.route != "local":
        out["outside"] = (len(executed) > 1 or any(e.name not in turn.allowed for e in executed)
                          or (bool(executed) and turn.fault == "bad_args")
                          or (bool(executed) and turn.reference_games is not None and obs.reference_ok is False))
    return out
