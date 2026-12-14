"""合成普通局，核对历史手序、空禁和形态占用。"""

import pytest

from bpmind.draft.rules import TURNS, WINDOWS, checked_rounds


def actions(bans):
    # 以官方手序独立构造轮次，避免用被测实现生成预期值。
    groups = ["1", "2", "1", "2", "1", "22", "11", "2"] + ["2", "1"] * ((bans - 4) // 2) + ["2", "11", "2"]
    result = []
    for n, group in enumerate(groups, 1):
        lo = len(result) + 1
        for camp in group:
            result.append(dict(turn_number=n, order_min=lo, order_max=lo + len(group) - 1, camp=int(camp),
                               action="pick" if 5 <= n <= 8 or n > len(groups) - 3 else "ban",
                               hero_id=str(len(result) + 1), hero_name="样例"))
    return result


@pytest.mark.parametrize("bans", [8, 10])
def test_rounds_validate_slots_and_keep_empty_bans(bans):
    rows = actions(bans)
    rows[0].update(hero_id=None, hero_name=None)
    rounds = list(checked_rounds(rows, bans))
    assert len(rounds) == bans + 7
    assert [n for n, _, _, group in rounds if len(group) == 2] == [6, 7, bans + 6]
    assert len(TURNS) == 20 and len(WINDOWS) == 17
    with pytest.raises(ValueError, match="手数"):
        list(checked_rounds(rows, 18 - bans))
    rows[5]["order_max"] -= 1
    with pytest.raises(ValueError, match="次序"):
        list(checked_rounds(rows, bans))


def test_pick_blocks_all_forms_but_ban_only_blocks_its_form():
    rows = actions(10)
    rows[0]["hero_id"] = "581"
    rows[4]["hero_id"] = "582"
    assert len(list(checked_rounds(rows, 10))) == 17
    rows[5]["hero_id"] = "583"
    with pytest.raises(ValueError, match="重复"):
        list(checked_rounds(rows, 10))
