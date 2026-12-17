"""用已评估的连接配置调整自适应分流，保留显式单、双路请求。"""

from ..model.connection import PROVIDER_URLS

FLASH = "deepseek-v4.1-flash-1214"
DOUBLE_STARTS = (6, 8, 18)


def prefer_combined(turn, model, endpoint):
    return model == FLASH and endpoint == PROVIDER_URLS["qwen"] and turn not in DOUBLE_STARTS


def apply_profile(route, connection):
    if (route.strategy == "adaptive" and route.execution == "dual"
            and prefer_combined(route.turn, getattr(connection, "model", ""), getattr(connection, "endpoint", ""))):
        return route.model_copy(update={"execution": "single", "reason": "当前模型在非双选起手合并评审，降低意见缺失风险。"})
    return route
