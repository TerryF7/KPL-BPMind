"""咨询级轨迹。进度和回放共用投影，不保存对话、工具参数、连接或模型内部状态。"""

import asyncio
import hashlib
import re
from contextlib import contextmanager
from contextvars import ContextVar
from time import perf_counter
from uuid import uuid4

from ..model.connection import CoachError

LIMITS = {"ms": 45_000, "steps": 48, "requests": 3, "tokens": 65_536}
_STATUSES = {"running", "ok", "failed", "partial", "blocked", "clarify", "cached", "retry", "cancelled", "timeout"}
_KINDS = {"plan", "context", "tool", "model", "answer"}
_current = ContextVar("bp_trace", default=None)


def elapsed(start):
    return round(1000 * (perf_counter() - start))


def _code(value):
    return value if isinstance(value, str) and re.fullmatch(r"[a-z][a-z0-9_-]{0,47}", value) else "unknown"


class Trace:
    def __init__(self, publish=None):
        self.id = uuid4().hex
        self.route = "unknown"
        self.start = perf_counter()
        self.steps = []
        self.status = "running"
        self.publish = publish
        self.requests = self.tokens = 0
        self.request_limit = LIMITS["requests"]
        self.duration = None
        self.deadline = None
        self.report_ms = 0

    def export(self):
        used = {"ms": self.duration if self.duration is not None else elapsed(self.start),
                "requests": self.requests, "steps": len(self.steps), "tokens": self.tokens}
        budget = {k: max(0, v - used[k]) for k, v in LIMITS.items()}
        budget["requests"] = max(0, self.request_limit - self.requests)
        budget["ms"] = max(0, LIMITS["ms"] - (used["ms"] - self.report_ms))
        if self.requests > sum(s["kind"] == "model" and s["tokens"] is not None for s in self.steps):
            budget["tokens"] = None
        return {"traceId": self.id, "route": self.route, "ms": used["ms"], "status": self.status,
                "steps": self.steps.copy(), "budget": budget}


@contextmanager
def tracing(publish=None):
    trace = Trace(publish)
    token = _current.set(trace)
    try:
        yield trace
    except asyncio.CancelledError:
        trace.status = "cancelled"
        raise
    except Exception as exc:
        timeout = isinstance(exc, TimeoutError) or getattr(exc, "status", None) == 504
        if trace.status != "blocked":
            trace.status = "timeout" if timeout else "failed"
        if len(trace.steps) < LIMITS["steps"] and (
            not trace.steps or trace.steps[-1]["status"] not in {"blocked", "failed", "timeout"}
        ):
            reason = {429: "budget", 503: "unavailable", 504: "deadline"}.get(getattr(exc, "status", None))
            record("answer", trace.status, kind="answer", reason=reason or "invalid_answer")
        raise
    else:
        if trace.status == "running":
            trace.status = "ok"
    finally:
        trace.duration = elapsed(trace.start)
        _current.reset(token)


def current():
    return _current.get()


@contextmanager
def report_wait():
    """仅暂停本地拟合期间的问答计时，恢复时保留原先剩余时间。"""
    trace = current()
    deadline = trace.deadline if trace else None
    if deadline is None or deadline.expired():
        yield
        return
    loop = asyncio.get_running_loop()
    start = loop.time()
    end = deadline.when()
    deadline.reschedule(None)
    try:
        yield
    finally:
        duration = loop.time() - start
        trace.report_ms += round(duration * 1000)
        if trace.deadline is deadline and not deadline.expired():
            deadline.reschedule(end + duration)


def route(name, *, max_requests=None):
    trace = current()
    if trace:
        trace.route = _code(name)
        if max_requests is not None:
            trace.request_limit = min(trace.request_limit, max_requests)
        record("route", "ok", kind="plan")


def record(step, status, *, kind="tool", ms=0, call_id=None, deps=(), refs=(), retry=0, reason=None, tokens=None):
    trace = current()
    if not trace or trace.duration is not None:
        return
    if len(trace.steps) >= LIMITS["steps"]:
        raise CoachError(429, "已达咨询步骤上限，请缩小查询范围。")
    row = dict(step=_code(step), status=status if status in _STATUSES else "failed",
               kind=kind if kind in _KINDS else "plan", ms=max(0, round(ms)), retry=int(retry),
               deps=[_code(d) for d in deps][:16], refs=[i for i in refs if type(i) is int and i >= 0][:64],
               tokens=tokens if type(tokens) is int and tokens >= 0 else None,
               reason=_code(reason) if reason else None,
               callId=hashlib.sha256(str(call_id).encode()).hexdigest()[:16] if call_id else None)
    trace.steps.append(row)
    if status in {"partial", "clarify", "blocked"} or (kind == "answer" and status == "failed"):
        trace.status = status
    if trace.publish:
        trace.publish({k: row[k] for k in ("step", "kind", "status")} | {"traceId": trace.id, "type": "progress"})


async def model_request(invoke, *, step="model"):
    """限制每轮请求和报告的用量。供应商不报用量时仍受请求数及单次输出上限约束。"""
    trace = current()
    if trace:
        if trace.requests >= trace.request_limit or trace.tokens >= LIMITS["tokens"]:
            raise CoachError(429, "咨询已达到模型预算，请缩短问题。")
        trace.requests += 1
    record(step, "running", kind="model")
    start = perf_counter()
    try:
        result = await invoke()
        msg = result.result[0] if hasattr(result, "result") else result
    except (TypeError, AttributeError, LookupError) as exc:
        # 兼容接口可能在 HTTP 200 中返回空 output 或缺失 message.content。
        record(step, "failed", kind="model", ms=elapsed(start), reason="invalid_format")
        raise ValueError("模型响应结构不完整。") from exc
    except BaseException as exc:
        status = "cancelled" if isinstance(exc, asyncio.CancelledError) else "failed"
        record(step, status, kind="model", ms=elapsed(start), reason="model_error")
        raise
    meta = getattr(msg, "usage_metadata", None)
    usage = meta.get("total_tokens") if isinstance(meta, dict) else None
    if trace and type(usage) is int and usage >= 0:
        trace.tokens += usage
    record(step, "ok", kind="model", ms=elapsed(start), tokens=usage)
    if trace and trace.tokens > LIMITS["tokens"]:
        raise CoachError(429, "本轮用量已超过模型预算，请缩短问题。")
    return result
