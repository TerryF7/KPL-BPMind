"""本手局面优先。会话只在请求内构造，不将历史事实写入共享内存。"""

import re

from ..schemas import ChatRequest, Context, Message

# 历史消息预留 6 KiB UTF-8，按完整问答对截断。字节数为保守的输入规模限制。
HISTORY_BYTES = 6144
_LEGACY_POSITION = re.compile(r"第\s*(\d+)\s*局\s*·\s*第\s*(\d+)(?:\s*[-–—]\s*\d+)?\s*手")


def _in_scope(question: Message, ctx: Context) -> bool:
    if position := question.position:
        return position.game == ctx.game and position.turn <= ctx.turn
    # 旧页面把局面标签拼进问题，命令行也允许不带标签的历史。
    label = _LEGACY_POSITION.match(question.content)
    return label is None or (int(label[1]) == ctx.game and int(label[2]) <= ctx.turn)


def bounded_request(request: ChatRequest) -> ChatRequest:
    if request.context.bp_reference and not request.context.bp_reference.live:
        # 旧问答没有可验证的参考期标识，无法确认与当前回放使用同一时间边界。
        return request.model_copy(update={"messages": request.messages[-1:]})
    prior = request.messages[:-1]
    keep = []
    size = 0
    # 仅成对接收，避免把客户端孤立的 assistant 消息升级为系统上下文。
    for i in range(len(prior) - 1, 0, -2):
        question, answer = prior[i-1:i+1]
        if (question.role, answer.role) != ("user", "assistant") or not _in_scope(question, request.context):
            break
        if answer.review or answer.comparison:
            answer = answer.model_copy(update={"content": "赛事复盘"})
        # 旧协议的历史分路和近期关系只有文本，不带可验证的复盘 scope。
        if not (answer.review or answer.comparison) and (
            re.search(r"历史|历年|赛季|赛事|职业|KPL|总决赛|杯赛|20\d{2}", question.content, re.I)
            or re.search(r"分路来自赛事标注|比赛服版本未知|在这项赛事走|【赛事对比|【正式服公告|【赛事复盘", answer.content)
        ):
            continue
        size += len(question.prompt_content.encode()) + len(answer.content.encode())
        if size > HISTORY_BYTES or len(keep) >= 6:
            break
        keep[:0] = [question, answer]
    return request.model_copy(update={"messages": [*keep, request.messages[-1]]})


_PREFERENCE = re.compile(
    r"(?:^|[，。！？；：,;\n])\s*(?:我(?:方|们)?(?:确认)?偏好|确认偏好|偏好改为)\s*"
    r"(开团|保护|前期进攻|后期发育|运营|反打|推进|控制|防守)(?=$|[，。！？；,;\n])"
    r"|(?:^|[，。！？；：,;\n])\s*(?:取消|清除|撤销)(?:之前的)?偏好(?=$|[，。！？；,;\n])"
)


def preference_note(request: ChatRequest) -> str:
    """仅从用户的显式声明提取白名单词汇。模型推断、复盘和回放均不写入偏好。"""
    if request.context.bp_reference and not request.context.bp_reference.live:
        return ""
    value = None
    for index, message in enumerate(request.messages):
        if message.role != "user":
            continue
        if index + 1 < len(request.messages) and (request.messages[index + 1].review or request.messages[index + 1].comparison):
            continue
        for match in _PREFERENCE.finditer(message.content):
            value = match[1]
    note = "旧回复里的推断不是用户偏好。偏好仅用于比较当前合法候选，不得改变已确认的局面和查询权限。"
    return note + (f"当前用户明确偏好：{value}。" if value else "当前无已确认偏好。")
