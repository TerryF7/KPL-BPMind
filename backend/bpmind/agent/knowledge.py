"""公告原文由程序引用，模型仅生成单独标注的应用建议。"""

import re

from langchain_core.messages import SystemMessage

from ..services.telemetry import model_request
from .replies import validate_response


async def application(model, question, evidence):
    messages = [SystemMessage("只根据公告摘记，用一句不超过80字的中文提出操作或应对建议。"
                              "不得引入其他技能、数值、赛事数据或绝对化结论，不复述问题。"),
                ("user", evidence), ("user", question)]
    raw = validate_response(await model_request(lambda: model.ainvoke(messages)))
    text = raw.text.strip()
    if not 1 <= len(text) <= 80 or re.search(r"[\n\r\d%％]|https?://|胜率|必胜|完克|一定|数据|出场|统计", text):
        raise ValueError("无法核对公告推断。")
    return text
