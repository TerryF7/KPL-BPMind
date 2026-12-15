"""合成回放只使用可见前缀、赛前分路和已知跨局消耗。"""

from types import SimpleNamespace

from analytics.events import Turn
from bpmind.schemas import BPReference, Context, Hero
from kpl_core.rules import TURNS, WINDOWS

from eval.recommendations.strategy import occupied_lanes, positions


def replay_positions(first_pick="5"):
    catalog = {str(i): Hero(id=str(i), name=f"英雄{i}", roles=[], lanes=["中路"]) for i in range(1, 23)}
    sample = dict(league="2026", name="合成", games=1, counts={h: {"中路": 1} for h in catalog})
    ref = BPReference(decisionDate="2026-10-02")
    turns = []
    for n, window in enumerate(WINDOWS, 1):
        side, kind = TURNS[window[0] - 1]
        heroes = (first_pick,) if n == 5 else tuple(map(str, window))
        turns.append(Turn(n, side - 1, kind, heroes))
    teams = (SimpleNamespace(id="100", spent={"21"}), SimpleNamespace(id="200", spent={"22"}))
    game = SimpleNamespace(id="1", match="1", number=2, turns=turns, pool_known=True, teams=teams)
    return {ctx.turn: (ctx, target) for ctx, target in positions(game, 5, "200", ref, sample, catalog)}


def test_replay_uses_current_prefix_and_respects_spent_side():
    rows = replay_positions()
    assert list(rows) == [1, 2, 3, 4, 5, 11, 12, 13, 14, 15, 16]
    ban, pick = rows[1][0], rows[5][0]
    assert ban.team == pick.team == "B"
    assert {h.id for h in ban.legal_heroes} == set(map(str, range(1, 22)))
    assert {h.id for h in pick.legal_heroes} == set(map(str, range(5, 21))) | {"22"}
    if "shared_pick_ids" in Context.model_fields:
        assert set(pick.shared_pick_ids) == set(map(str, range(5, 21)))
    assert [a.hero_id for a in rows[11][0].history] == list(map(str, range(1, 11)))


def test_unseen_target_never_changes_its_own_context_or_gets_future_lanes():
    original = replay_positions()
    changed = replay_positions("999")
    assert original[5][0] == changed[5][0]
    assert changed[5][1] == "999"
    assert changed[11][0].history[4].lanes is None


def test_ban_audit_only_counts_lanes_filled_in_all_best_enemy_assignments():
    ctx = replay_positions()[11][0]
    assert occupied_lanes(ctx) is None
    for turn, counts in [(5, {"游走": 8, "打野": 8}), (8, {"中路": 5}), (9, {"发育路": 5})]:
        ctx.history[turn - 1].lanes = list(counts)
        ctx.lane_sample["counts"][str(turn)] = counts
    assert occupied_lanes(ctx) == {"中路", "发育路"}
    ctx.lane_sample["counts"]["5"]["打野"] = 1
    assert occupied_lanes(ctx) == {"中路", "发育路", "游走"}
