"""短评选项。模型明确选择证据、动作及风险组合，解码时不猜测或补写缺失项。"""

from itertools import combinations

from ..schemas import PairReviewResult, PairRole

# 每个短语都能直接接在分路或“我方”之后。风险与应对成对选择。
_SETUPS = (
    "先手控制前排", "侧翼切入后排", "远程消耗压低血线", "清线后转河道", "探草占住入口",
    "留控保护后排", "带线牵制回防", "持续输出压制前排", "逼出关键保命技能", "拉开距离反打",
)
_DENIALS = (
    "减少后排被切入的机会", "限制对手远程消耗", "减少正面强开的威胁", "限制对方清线转线",
    "限制对方分带牵制", "限制对方持续输出", "减少野区入侵压力", "限制对方保护后排",
)
_FOLLOWS = (
    "跟进控制集火前排", "绕侧收割后排", "抢占河道视野", "掩护后排持续输出", "推线压塔",
    "控住入口争夺中立资源", "保留技能接应撤退", "转线形成局部人数优势", "卡住侧翼阻断支援",
)
_THREATS = (
    "先手强开后排", "侧翼绕后切入", "远程消耗压制走位", "入侵野区压缩发育", "带线牵制回防",
    "抢占河道草丛", "快速清线支援边路", "正面持续输出", "保护后排拖入持久战",
)
_COUNTERS = (
    "留控打断进场", "拉开距离反打", "抢先清线转线", "提前探草布控", "守住野区入口",
    "回防边线拖慢推进", "绕侧威胁输出位", "保护后排稳住阵型", "分散站位避开控制",
)
_RISKS = (
    "突进过深脱节｜等待队友靠近再进场", "后排缺少保护｜留控阻断切入", "兵线被压进塔｜先清兵再集结",
    "转线途中遭到埋伏｜绕开无视野草丛", "消耗后血线过低｜先回补再争资源",
    "关键控制落空｜拉开距离等技能恢复", "正面输出不足｜延长拉扯等待侧翼",
    "侧翼被包夹｜集中推进保留退路", "野区入口失守｜换侧发育避免硬接",
)


def enabled(model: str, effort: str | None) -> bool:
    return model == "qwen4-max" and effort == "none"


def _bases(prepared: PairReviewResult, role: PairRole) -> list[str]:
    choices = []
    for option in prepared.options:
        facts = [f.id for f in option.facts if f.role == role]
        required = [f for f in facts if f.endswith(("_fit", "_contest", "_last"))]
        optional = [f for f in facts if f not in required]
        for lane in option.lanes:
            for n in range(min(3 - len(required), len(optional)) + 1):
                for extra in combinations(optional, n):
                    choices.append("|".join([option.id, lane, *required, *extra]))
    return choices


def fields(prepared: PairReviewResult, role: PairRole) -> dict[str, list[str]]:
    ban = prepared.options[0]._ban
    result = {"basis": [*_bases(prepared, role), "弃权"]}
    if role == "lineup":
        result.update(setup=list(_DENIALS if ban else _SETUPS), follow=list(_FOLLOWS))
    else:
        result.update(enemy=list(prepared._enemies) if not ban and prepared._enemies else ["无"],
                      threat=list(_THREATS), counter=list(_COUNTERS))
    return {**result, "riskPlan": list(_RISKS)}


def constrain(schema: dict, menus: dict) -> None:
    for role, fields in menus.items():
        obj = schema["$defs"]["_" + role.title()] if len(menus) == 2 else schema
        obj["properties"] = {key: {"type": "string", "enum": values} for key, values in fields.items()}
        obj["required"] = list(fields)


def decode(data: dict, menus: dict) -> dict:
    combined = len(menus) == 2
    if combined and (not isinstance(data, dict) or data.keys() != menus.keys()):
        raise ValueError("评审角色不符")
    result = {}
    for role, fields in menus.items():
        item = data[role] if combined else data
        if (not isinstance(item, dict) or item.keys() != fields.keys()
                or any(item[key] not in values for key, values in fields.items())):
            raise ValueError("不在本手评审选项中")
        values = item.copy()
        basis = values.pop("basis")
        if basis == "弃权":
            values.update(optionId=None, focus=None, refs=[])
        else:
            option, lane, *refs = basis.split("|")
            values.update(optionId=option, focus=lane, refs=refs)
        if values.get("enemy") == "无":
            values["enemy"] = None
        values["risk"], values["response"] = values.pop("riskPlan").split("｜")
        result[role] = values
    return result if combined else next(iter(result.values()))
