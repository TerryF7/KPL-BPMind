"""合成 17 局 BP，6 局出现目标英雄，另 11 局用于比较。"""

from datetime import date

import pytest

from data.kpl_dataset.release import bp_relations
from data.kpl_dataset.release.bp_history import Draft, History


DATES = {"start": date(2026, 8, 1), "before": date(2026, 9, 1)}


@pytest.fixture
def history(monkeypatch):
    drafts = []
    for i in range(17):
        heroes = [str(10000 + 20 * i + n) for n in range(20)]
        if i < 6:
            heroes[4], heroes[9] = "901", "902"  # 蓝方首选，红方第三选
        if i < 3 or i == 6:
            heroes[5:7] = ("903", "904") if i % 2 else ("904", "903")
            heroes[10] = "905"  # 红方第二轮首 Ban
        if i < 3:
            heroes[7] = "906"
        if i < 2:
            heroes[8] = "907"
        if i == 16:
            heroes[0] = "903"  # 本局已禁
        blue_used = frozenset({"905"}) if i in (5, 16) else frozenset()
        red_used = frozenset({"903"}) if i == 5 else frozenset()
        teams = (f"蓝队{i % 2}", f"红队{i % 2}")
        drafts.append(Draft(f"g{i}", f"m{i}", DATES["start"], teams, (blue_used, red_used), tuple(heroes)))
    names = {hero: f"合成英雄{hero}" for game in drafts for hero in game.heroes}
    data = History("20260003", "合成赛事", tuple(drafts), names, 0)
    monkeypatch.setattr(bp_relations, "load_history", lambda **kwargs: data)


def test_double_pick_excludes_unavailable_choices_in_both_groups(history):
    rows = bp_relations.query_hero_relations("合成英雄901", turn=6, **DATES)["rows"]
    pair, = [r for r in rows if r["heroIds"] == ["903", "904"]]
    assert pair["kind"] == "response" and pair["turns"] == [6, 7]
    assert (pair["hits"], pair["opportunities"]) == (3, 5)
    assert (pair["baseHits"], pair["baseOpportunities"]) == (1, 10)
    assert pair["differencePp"] == 50


def test_second_pick_requires_the_locked_hero_regardless_of_source_order(history):
    rows = bp_relations.query_turn_relations(
        turn=7, own={"903": "合成英雄903"}, enemy={"901": "合成英雄901"},
        legal={"904": "合成英雄904"}, locked="903", **DATES,
    )["rows"]
    response, = [r for r in rows if r["kind"] == "response"]
    assert response["heroIds"] == ["903", "904"] and response["hits"] == 3
    stale = bp_relations.query_turn_relations(
        turn=7, own={"903": "合成英雄903"}, enemy={"901": "合成英雄901"},
        legal={"904": "同 ID 的旧名称"}, locked="903", **DATES,
    )
    assert stale["rows"] == [] and stale["heroes"] == {}


def test_partner_counts_team_lineups_and_omits_two_game_pairs(history):
    rows = bp_relations.query_hero_relations("901", **DATES)["rows"]
    partner, = [r for r in rows if r["kind"] == "partner"]
    assert partner["heroIds"] == ["906"]
    assert (partner["hits"], partner["opportunities"]) == (3, 6)
    assert (partner["baseHits"], partner["baseOpportunities"]) == (3, 34)


def test_ban_distinguishes_which_team_has_the_anchor_and_checks_opponent_usage(history):
    rows = bp_relations.query_turn_relations(
        turn=11, own={"902": "合成英雄902"}, enemy={"901": "合成英雄901"},
        legal={"905": "合成英雄905"}, locked=None, **DATES,
    )["rows"]
    assert {r["kind"]: r["anchorIds"] for r in rows} == {"protect": ["902"], "breakup": ["901"]}
    assert all((r["opportunities"], r["baseOpportunities"]) == (5, 10) for r in rows)
