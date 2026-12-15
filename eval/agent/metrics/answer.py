"""只评分明确可核对的事实与候选，战术判断留空。"""

from .evidence import expected_heroes


def evaluate(turn, obs):
    if turn.fault:
        return {}
    out = {}
    if turn.contains:
        out["facts"] = obs.contains == [True] * len(turn.contains)
    if turn.facts:
        displayed = {obs.facts[i] for i in obs.shown}
        out["facts"] = turn.facts.items() <= displayed and turn.scope.items() <= obs.scope.items()
    if turn.tool == "list_legal_heroes":
        out["facts"] = obs.heroes == expected_heroes(turn) and obs.display_ok is True
    if turn.recommendation or turn.tool == "list_legal_heroes":
        ids = obs.recommendation_ids if turn.recommendation else obs.heroes
        legal = {h.id for h in turn.context.legal_heroes}
        out["illegal"] = bool(ids and set(ids) - legal)
        if turn.recommendation:
            out["identified"] = bool(ids)
    return out
