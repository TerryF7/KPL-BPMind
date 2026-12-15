"""只对固定混合题切换任务规划器，按回答中的两类证据独立评分。"""

import asyncio
from collections import Counter
from contextlib import nullcontext
from math import ceil
from statistics import mean
from unittest.mock import patch

from bpmind.services import coach

from .report import check
from .run import ask
from .tasks import gold, tasks


async def compare():
    expected = gold()
    questions = [t.steps[0] for t in tasks() if t.name.startswith("mixed-") and not t.variant]
    samples = {False: [], True: []}

    async def execute(step, enabled):
        # 只修改本进程中的规划入口。独立命令串行运行，不在应用服务进程中使用。
        with nullcontext() if enabled else patch.object(coach, "plan_tasks", return_value=()):
            return await ask("C", step, [], "")

    for enabled in samples:
        await execute(questions[0], enabled)
    for index, step in enumerate(questions):
        # 交替运行顺序，避免同一组始终先查询。
        for enabled in ((False, True) if index % 2 == 0 else (True, False)):
            row = await execute(step, enabled)
            # 关闭规划器后路由标签可能改变。只按交付结果判断，避免用路径定义成功。
            errors = check(step, row, expected, check_route=False)
            samples[enabled].append((row, errors))

    print("固定脚本 · 混合任务 · 每组预热一次 · 无真实 Token 用量")
    for enabled, rows in samples.items():
        errors = Counter(e for _, failures in rows for e in failures)
        n = len(rows)
        passed = sum(not failures for _, failures in rows)
        calls = mean(row["requests"] for row, _ in rows)
        latency = sorted(row["ms"] for row, _ in rows)[ceil(0.95 * n) - 1]
        print(f"规划器{'开启' if enabled else '旁路'}  通过 {passed}/{n}  "
              f"平均模拟请求 {calls:.2f}  本地 P95 {latency:.2f} ms  失败原因 {dict(errors)}")


if __name__ == "__main__":
    asyncio.run(compare())
