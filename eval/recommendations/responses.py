"""脱敏调用工作台分析入口。仅落盘局面摘要、英雄 ID、状态和耗时。"""

import asyncio
import hashlib
import json
import re
import time
from collections import Counter
from pathlib import Path
from tempfile import NamedTemporaryFile

from openai import APIStatusError
from pydantic import BaseModel, ConfigDict, Field

from bpmind.model import store as model_store, prompts
from bpmind.model.connection import CoachError
from bpmind.schemas import HeroId
from bpmind.tools.preference import enabled
from bpmind.services import analysis

from eval.recommendations.scenarios import valid_list

OUTPUT = Path(__file__).resolve().parents[2] / "data" / "assessment"


class Reply(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    status: str = Field(pattern=r"^(ok|incomplete|timeout|provider|invalid|interrupted|http_[0-9]{3})$")
    ids: list[HeroId] = Field(max_length=5)
    ms: int | None = Field(ge=0)


def key(task):
    payload = [task.label, task.case.game.id, task.case.context.model_dump(by_alias=True),
               analysis.INSTRUCTIONS, prompts.RELATION_GUIDANCE, prompts.CHOICE_GUIDANCE, prompts.DETAIL_INSTRUCTIONS,
               prompts.phase_guidance(task.case.context), prompts.PROMPT_VERSION, enabled()]
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def journal_path(name, directory=None):
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", name):
        raise ValueError("批次名只支持字母、数字、下划线和连字符")
    return (OUTPUT if directory is None else directory) / f"responses-{name}.json"


async def answer(context, connection):
    if context.bp_reference is not None:
        raise ValueError("模拟题不允许调用额外历史数据")
    request = analysis.AnalysisRequest(context=context, recommendations=True, winEstimate=False)
    start = time.perf_counter()
    try:
        output = await analysis.analyze(request, connection)
        ids = [r.hero_id for r in output.recommendations]
        status = "ok" if ids else "invalid"
    except CoachError as exc:
        # 不记录异常正文、服务地址、请求内容或自由文本。
        ids = []
        if isinstance(exc.__cause__, APIStatusError):
            status = f"http_{exc.__cause__.status_code}"
        elif exc.status == 504:
            status = "timeout"
        elif "未完成" in str(exc):
            status = "incomplete"
        elif "调用" in str(exc) or "分析失败" in str(exc):
            status = "provider"
        else:
            status = "invalid"
    return Reply(status=status, ids=ids, ms=round(1000 * (time.perf_counter() - start)))


def _write(path, model, fingerprint, replies):
    data = {"model": model, "plan": fingerprint, "responses": {k: r.model_dump() for k, r in replies.items()}}
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as out:
        json.dump(data, out, ensure_ascii=False)
    Path(out.name).replace(path)


class Workbench:
    digest = staticmethod(key)

    @staticmethod
    def read(task, data):
        reply = Reply.model_validate(data)
        if (reply.status == "ok" and not valid_list(reply.ids, task.case.frequency, task.case.context)
                or reply.status != "ok" and reply.ids):
            raise ValueError("缓存中的回答与候选或状态不符")
        return reply

    @staticmethod
    async def ask(task, connection):
        return await answer(task.case.context, connection)


def _prepare(tasks, path, protocol, expected_model):
    plan = {protocol.digest(task): task for task in tasks}
    if not plan or len(plan) != len(tasks):
        raise ValueError("题目为空或重复")
    fingerprint = hashlib.sha256("".join(sorted(plan)).encode()).hexdigest()
    replies = {}
    model = None
    if path.exists():
        cache = json.loads(path.read_text(encoding="utf-8"))
        if (not isinstance(cache, dict) or not isinstance(cache.get("model"), str)
                or not isinstance(cache.get("responses"), dict) or "plan" not in cache):
            raise ValueError(f"批次文件格式错误 {path.name}")
        if cache["plan"] != fingerprint or not plan.keys() >= cache["responses"].keys():
            raise ValueError("批次局面或提示已改变，请换用新批次")
        model = cache["model"]
        if expected_model is not None and model != expected_model:
            raise ValueError("两阶段记录的模型不同")
        replies = {k: protocol.read(plan[k], data) for k, data in cache["responses"].items()}

    return plan, fingerprint, model, replies


def read_batch(tasks, path, protocol=Workbench, *, expected_model=None):
    """离线只接受与计划相符的完整批次。"""
    plan, _, model, replies = _prepare(tasks, path, protocol, expected_model)
    missing = len(plan) - len(replies)
    if missing:
        raise ValueError(f"{path.name} 缺少 {missing} 条回答，离线模式不发起调用")
    return model, replies


def recorded(tasks, run, protocol=Workbench, *, directory=None):
    return read_batch(tasks, journal_path(run, directory), protocol)[1]


async def collect(tasks, path, *, live=False, limit=None, jobs=4, protocol=Workbench,
                  expected_model=None):
    """同一批次只补缺失请求，已记录的失败不能重抽。"""
    if not live:
        raise ValueError("离线模式不发起调用，读取答卷请用 recorded")
    if not 1 <= jobs <= 8 or (limit is not None and limit < 1):
        raise ValueError("并发数必须在 1–8 之间，请求数必须为正")
    plan, fingerprint, model, replies = _prepare(tasks, path, protocol, expected_model)
    added = [k for k in plan if k not in replies][:limit]
    if added:
        connection = model_store.current().connection
        if any(v is not None and connection.model != v for v in (model, expected_model)):
            raise ValueError("本机模型已改变，请换用新批次")
        model = connection.model
        semaphore = asyncio.Semaphore(jobs)

        async def request(k):
            async with semaphore:
                # 发送前占位。程序中断时也保留已尝试请求，避免重抽后掩盖失败。
                replies[k] = Reply(status="interrupted", ids=[], ms=None)
                _write(path, model, fingerprint, replies)
                reply = await protocol.ask(plan[k], connection)
                replies[k] = reply
                _write(path, model, fingerprint, replies)

        await asyncio.gather(*(request(k) for k in added))
    metadata = {
        "model": model, "scheduled": len(tasks), "completed": len(replies), "new": len(added),
        "status": dict(Counter(r.status for r in replies.values())),
    }
    return metadata, replies
