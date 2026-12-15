"""区分模型选择、系统执行、系统拒绝。故障注入单独验收，不计入正常选择率。"""

BLOCK = {"unauthorized", "parallel", "bad_args", "repeat"}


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
