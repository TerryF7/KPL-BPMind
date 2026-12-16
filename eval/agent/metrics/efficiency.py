"""缺失的 Token 不按零补齐。"""

from math import ceil


def evaluate(turn, obs):
    tokens = [call.tokens for call in obs.calls]
    metrics = {"calls": len(obs.calls) if obs.status != "interrupted" else None, "ms": obs.ms,
               "tokens": sum(tokens) if tokens and None not in tokens else None}
    if obs.calls and all(call.usage is not None for call in obs.calls):
        for field in ("input", "output", "cached", "reasoning"):
            values = [getattr(call.usage, field) for call in obs.calls]
            if None not in values:
                metrics[field + "_tokens"] = sum(values)
    return metrics


def percentile(values, q):
    return sorted(values)[ceil(len(values) * q) - 1]
