"""结构化引用、完整候选与复盘事实按当轮证据核对。"""


def expected_heroes(turn):
    lane = turn.args.get("lane")
    return [h.id for h in turn.context.legal_heroes if lane is None or lane in h.lanes]


def evaluate(turn, obs):
    if turn.fault or not turn.tool:
        return {}
    if turn.reference_games is not None:
        return {"complete": obs.reference_ok is True and len(obs.calls) == 2 and obs.calls[1].has_result}
    linked = bool(len(obs.executions) == 1 and obs.evidence_id and
                  obs.executions[0].call_id == obs.evidence_id == obs.citation)
    if turn.tool == "list_legal_heroes":
        ids = expected_heroes(turn)
        citation = {} if turn.route == "local" else {
            "citation": linked and (obs.example in ids if ids else obs.example is None)}
        return {
            **citation,
            "complete": (bool(obs.evidence_id) and obs.heroes == ids and obs.lane == turn.args.get("lane")
                         and obs.unknown_lanes == sum(not h.lanes for h in turn.context.legal_heroes)),
        }
    if turn.facts:
        selected = obs.selected or []
        shown = {obs.facts[i][0] for i in obs.shown}
        return {
            "citation": linked and bool(selected) and set(selected) <= set(obs.shown),
            "complete": turn.facts.keys() <= shown and turn.scope.items() <= obs.scope.items(),
        }
    return {}
