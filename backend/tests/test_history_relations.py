"""合成 17 局 BP，6 局出现目标英雄，另 11 局用于比较。"""

from datetime import date, timedelta
from unittest.mock import Mock

import pytest

from bpmind.history import relations
from bpmind.history.drafts import Draft, History


DATES = {"start": date(2026, 8, 1), "before": date(2026, 9, 1)}
ROLLING = dict(start=DATES["before"] - timedelta(days=90), before=DATES["before"], across_leagues=True)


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
    monkeypatch.setattr(relations, "load_history", lambda **kwargs: data)
    return data


@pytest.fixture
def rolling_history(history, monkeypatch, tmp_path):
    load = Mock(return_value=history)
    resolve = Mock(return_value=tmp_path / "release")
    monkeypatch.setattr(relations, "load_history", load)
    monkeypatch.setattr(relations, "resolve_database", resolve)
    yield load, resolve
    relations._rolling_history.cache_clear()


def test_rolling_history_reused_across_queries_but_evidence_is_independent(rolling_history, tmp_path):
    load, resolve = rolling_history
    first = relations.query_hero_relations("901", turn=6, **ROLLING)
    first["heroes"].clear()
    first["rows"].clear()
    result = relations.query_turn_relations(
        turn=7, own={"903": "合成英雄903"}, enemy={"901": "合成英雄901"},
        legal={"904": "合成英雄904"}, locked="903", **ROLLING,
    )
    assert result["heroes"]["904"] == "合成英雄904"
    assert any(row["heroIds"] == ["903", "904"] for row in result["rows"])
    load.assert_called_once_with(database=resolve.return_value, **ROLLING)
    assert resolve.call_count == 2

    resolve.return_value = tmp_path / "fallback"
    relations.query_hero_relations("901", turn=6, **ROLLING)
    relations.query_hero_relations("901", turn=6, **dict(ROLLING, start=DATES["before"] - timedelta(days=180)))
    tomorrow = dict(ROLLING, start=ROLLING["start"] + timedelta(days=1), before=ROLLING["before"] + timedelta(days=1))
    relations.query_hero_relations("901", turn=6, **tomorrow)
    assert load.call_count == 4


def test_explicit_scopes_bypass_rolling_history_and_failed_reads_are_retried(rolling_history):
    load, resolve = rolling_history
    load.side_effect = OSError("暂不可用")
    with pytest.raises(OSError):
        relations.query_hero_relations("901", **ROLLING)
    load.side_effect = None
    assert relations.query_hero_relations("901", **ROLLING)["rows"]
    for options in (dict(database=resolve.return_value), dict(league_id="20260003"),
                    dict(match_ids=()), dict(across_leagues=False), DATES):
        load.reset_mock()
        for _ in range(2):
            relations.query_hero_relations("901", turn=6, **(ROLLING | options))
        assert load.call_count == 2


def test_missing_hero_is_distinct_from_insufficient_samples(history):
    known = relations.query_hero_relations("合成英雄901", turn=1, **DATES)
    missing = relations.query_hero_relations("合成英雄999", turn=1, **DATES)
    assert known["rows"] == missing["rows"] == []
    assert known["matchedHero"] is True and missing["matchedHero"] is False


def test_double_pick_excludes_unavailable_choices_in_both_groups(history):
    rows = relations.query_hero_relations("合成英雄901", turn=6, **DATES)["rows"]
    pair, = [r for r in rows if r["heroIds"] == ["903", "904"]]
    assert pair["kind"] == "response" and pair["turns"] == [6, 7]
    assert (pair["hits"], pair["opportunities"]) == (3, 5)
    assert (pair["baseHits"], pair["baseOpportunities"]) == (1, 10)
    assert pair["differencePp"] == 50


def test_second_pick_requires_the_locked_hero_regardless_of_source_order(history):
    rows = relations.query_turn_relations(
        turn=7, own={"903": "合成英雄903"}, enemy={"901": "合成英雄901"},
        legal={"904": "合成英雄904"}, locked="903", **DATES,
    )["rows"]
    response, = [r for r in rows if r["kind"] == "response"]
    assert response["heroIds"] == ["903", "904"] and response["hits"] == 3
    stale = relations.query_turn_relations(
        turn=7, own={"903": "合成英雄903"}, enemy={"901": "合成英雄901"},
        legal={"904": "同 ID 的旧名称"}, locked="903", **DATES,
    )
    assert stale["rows"] == [] and stale["heroes"] == {}


def test_partner_counts_team_lineups_and_omits_two_game_pairs(history):
    rows = relations.query_hero_relations("901", **DATES)["rows"]
    partner, = [r for r in rows if r["kind"] == "partner"]
    assert partner["heroIds"] == ["906"]
    assert (partner["hits"], partner["opportunities"]) == (3, 6)
    assert (partner["baseHits"], partner["baseOpportunities"]) == (3, 34)


def test_ban_distinguishes_which_team_has_the_anchor_and_checks_opponent_usage(history):
    rows = relations.query_turn_relations(
        turn=11, own={"902": "合成英雄902"}, enemy={"901": "合成英雄901"},
        legal={"905": "合成英雄905"}, locked=None, **DATES,
    )["rows"]
    assert {r["kind"]: r["anchorIds"] for r in rows} == {"protect": ["902"], "breakup": ["901"]}
    assert all((r["opportunities"], r["baseOpportunities"]) == (5, 10) for r in rows)


def test_ban_of_spent_yuanliu_form_is_not_a_tactical_response():
    # 合成第二轮禁用。蓝方前局用过坦克，红方禁辅助不会减少蓝方的可选英雄。
    heroes = tuple(str(100 + n) if n != 10 else "585" for n in range(20))
    used = (frozenset({"581", "582", "583", "584", "585"}), frozenset())
    game = Draft("g", "m", DATES["start"], ("A", "B"), used, heroes)
    ban = relations._opportunity(game, (11,))
    assert "585" in ban.unavailable and not ban.selected
    assert "585" in relations._opportunity(game, (12,)).unavailable


def test_trust_is_anchored_at_decision_not_end_of_narrow_replay(history):
    report = relations.query_hero_relations("901", **DATES, decision=date(2026, 12, 1))
    assert report["rows"]
    assert all(row["evidenceTier"] == "B" and row["latestMatchDaysAgo"] == 122 for row in report["rows"])
    with pytest.raises(ValueError):
        relations.query_hero_relations("901", **DATES, decision=date(2027, 8, 2))
