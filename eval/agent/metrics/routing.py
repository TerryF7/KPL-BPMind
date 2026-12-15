"""从请求形态识别实际路径，不调用被测路由生成预期。"""


def evaluate(turn, obs):
    if not obs.calls:
        route = "local" if not obs.connected and obs.answered else None
        return {"route": route == turn.route, "authorization": route == turn.route}
    first = obs.calls[0]
    if not first.snapshot:
        route = "mixed" if len(obs.calls) == 3 and obs.calls[2].snapshot else "review"
    else:
        route = "agent" if first.tools else "direct"
    authorized = (sorted(first.tools) == sorted(turn.allowed) and first.required == turn.required
                  and all(not c.tools and not c.required for c in obs.calls[1:]))
    return {"route": route == turn.route, "authorization": authorized}
