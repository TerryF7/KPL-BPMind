"""缺失的 Token 不按零补齐。"""

from math import ceil


def evaluate(turn, obs):
    tokens = [call.tokens for call in obs.calls]
    return {"calls": len(obs.calls) if obs.status != "interrupted" else None, "ms": obs.ms,
            "tokens": sum(tokens) if tokens and None not in tokens else None}


def percentile(values, q):
    return sorted(values)[ceil(len(values) * q) - 1]
