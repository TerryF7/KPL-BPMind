"""本地 NDJSON。每轮只发送进度和一个经过服务端校验的终止帧。"""

import asyncio
import json

from .coach import CoachError, consult
from .telemetry import LIMITS, tracing


async def chat_frames(payload, connect):
    queue = asyncio.Queue(maxsize=LIMITS["steps"] + 1)
    loop = asyncio.get_running_loop()

    def publish(frame):
        # LangGraph 的同步节点可能运行在工作线程，所有帧均按提交顺序回到同一事件循环。
        loop.call_soon_threadsafe(queue.put_nowait, frame)

    async def run():
        try:
            with tracing(publish) as trace:
                answer = await consult(payload, connect)
            frame = {"type": "answer", "answer": answer.model_dump(exclude_unset=True, by_alias=True)}
        except CoachError as exc:
            frame = {"type": "error", "detail": str(exc)}
        except Exception:
            frame = {"type": "error", "detail": "本次咨询未能完成，请重试。"}
        publish({**frame, "traceId": trace.id, "trace": trace.export()})

    task = asyncio.create_task(run())
    try:
        while True:
            try:
                item = await asyncio.wait_for(queue.get(), timeout=15)
            except TimeoutError:
                # 长时间本地重抽期间维持连接，不重复发送工具或模型步骤。
                yield "\n"
                continue
            yield json.dumps(item, ensure_ascii=False, separators=(",", ":")) + "\n"
            if item["type"] != "progress":
                break
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
