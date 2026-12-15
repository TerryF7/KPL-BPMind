"""官网分路有效时优先使用，职业名不算分路。"""

from frontend.scripts.sync_heroes import catalog_lanes


def test_fallback_is_limited_to_missing_lanes_and_matching_identity():
    for hero, name, raw, expected in (
        ("138", "王维", "法师", ["中路"]),
        ("547", "卢雅那", "射手", ["发育路"]),
        ("549", "心魔六耳", "", ["打野", "对抗路"]),
    ):
        assert catalog_lanes(hero, name, raw) == {"lanes": expected, "laneSource": "manual"}
        assert catalog_lanes(hero, name, "游走/辅助") == {"lanes": ["游走"]}
        assert catalog_lanes(hero, "另一名英雄", None) == {"lanes": []}
