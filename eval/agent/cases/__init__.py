"""仅加载所选题库。离线故障注入没有对应的真实模型题。"""

from importlib import import_module

from ..schemas import Case

# all 是历次同题对照的固定题组。扩展集显式选择，避免改变历史批次的题面摘要。
SUITES = ("synthetic", "review", "replay")
AVAILABLE_SUITES = (*SUITES, "diverse")


def load(suite: str, mode: str) -> list[Case]:
    names = SUITES if suite == "all" else (suite,)
    result = []
    for name in names:
        if name not in AVAILABLE_SUITES:
            raise ValueError("未知题库")
        for case in import_module(f"{__name__}.{name}").cases():
            if case.suite != name:
                raise ValueError("用例与题库不匹配")
            if mode == "live" and any(t.fault for t in case.turns):
                continue
            result.append(case)
    if not result or len({c.id for c in result}) != len(result):
        raise ValueError("题库为空或用例 ID 重复")
    return result
