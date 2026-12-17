"""正式服公告摘记，按补丁和技能检索。只记录该次调整，不能推定后续版本或比赛服。"""

import re
from dataclasses import dataclass
from datetime import date, datetime
from zoneinfo import ZoneInfo


@dataclass(frozen=True)
class Patch:
    season: str
    effective: date
    url: str
    entries: dict[str, dict[str, str]]


PATCHES = (
    Patch("S41", date(2025, 9, 25), "https://www.taptap.cn/moment/719665013786150083", {
        "盾山": {
            "被动": "托举或炮台状态下可以蓄力远程普攻，对范围内目标造成减速。",
            "一技能": "可托举队友并提供护盾与加速，由队友操控移动。也能进驻己方塔或任一方的塔基。",
            "二技能": "冲锋可把首个碰到的敌方英雄抛回，落地造成范围眩晕。托举期间不会把敌人抛回。",
            "三技能": "砸盾时短暂获得霸体并击退、减速敌人。随后盾牌前移，能击飞敌人并拦截飞行物。",
        },
        "关羽": {"被动": "冲锋普攻的攻击力部分可以暴击，额外伤害改为基础值加额外攻击力加成。"},
        "元歌": {"被动": "新增定时获取碎片的效果，不同时段命中英雄产生的碎片数量也有调整。"},
        "张飞": {"三技能": "护盾由仅按最大生命计算改为基础值、技能等级和额外生命共同决定。"},
    }),
    Patch("S43", date(2026, 4, 1), "https://www.taptap.cn/moment/788128512505544743", {
        "嫦娥": {"被动": "强化普攻可储存两次。", "一技能": "能量球加快起步，对小兵造成全额伤害，命中英雄不再给予强化普攻。"},
        "沈梦溪": {"三技能": "分裂炸弹数量随技能等级增加，单枚分裂炸弹的作用范围缩小。"},
        "程咬金": {"一技能": "大招持续期间跳跃落地可短暂击飞目标，并附加与敌方英雄最大生命有关的伤害。"},
        "廉颇": {"三技能": "第三次锤击新增按目标最大生命计算的撞击伤害。"},
        "元歌": {"被动": "普攻击中英雄触发碎片与回复的概率从固定值改为随英雄等级成长。"},
    }),
)


def retrieve(context, question):
    text = re.sub(r"\s+", "", question).replace("大招", "三技能")
    if not re.search(r"技能|被动|版本公告|更新公告|版本改动|英雄调整", text):
        return None
    seasons = set(re.findall(r"(?i)S\d{1,3}(?!\d)", text.upper()))
    heroes = {hero for patch in PATCHES for hero in patch.entries if hero in text}
    if not seasons and not heroes:
        return None
    if not seasons:
        seasons = set(re.findall(r"S\d{1,3}(?!\d)", context.game_version.upper()))
    if len(seasons) != 1 or len(heroes) != 1:
        return "请指定一个赛季和一名已收录的英雄，例如「S41 盾山二技能有什么调整？」。"
    cutoff = datetime.now(ZoneInfo("Asia/Shanghai")).date()
    if context.bp_reference:
        cutoff = min(cutoff, context.bp_reference.cutoff)
    patch = next((p for p in PATCHES if p.season in seasons and p.effective < cutoff), None)
    hero, = heroes
    if not patch or hero not in patch.entries:
        return "该赛季或决策日期前没有可核对的对应公告。"
    skills = set(re.findall(r"[一二三]技能|被动", text.translate(str.maketrans("123", "一二三"))))
    entries = patch.entries[hero]
    rows = [f"{name} · {line}" for name, line in entries.items() if not skills or name in skills]
    if not rows:
        return "该次公告未收录所问技能的变动。"
    if skills - entries.keys():
        rows.append("未收录：" + "、".join(sorted(skills - entries.keys())))
    return "\n".join([f"【正式服公告 · {patch.season} · {patch.effective} · {hero}】", *rows,
                      "仅适用于该次正式服更新，比赛服版本需另行确认。", patch.url])
