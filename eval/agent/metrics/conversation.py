"""上下文继承、复盘隔离和局面更新。"""


def evaluate(turn, obs):
    out = {}
    multi = obs.turn > 1 and turn.route != "local"
    if multi:
        out["history"] = (obs.history_ok is True and turn.scope.items() <= obs.scope.items()
                          and all(c.snapshot_matches is not False for c in obs.calls))
    if multi or turn.route == "mixed":
        out["leak"] = any(not c.isolated or c.snapshot_matches is False for c in obs.calls)
    if turn.route == "mixed":
        out["separate"] = len(obs.calls) == 3 and obs.calls[-1].isolated
    return out
