from dataclasses import replace

import pytest

from analytics.teams.membership import divisions
from kpl_core.dataset import SHA256, VERSION

from eval.shared.files import dump, write_csv
from eval.winrate.divisions import evidence
from eval.winrate.schedule import schedule
from eval.winrate.turn_metrics import information, trajectory
from eval.winrate.verify import verify_manifest


def test_preregistration_missing_required_prediction_files(tmp_path):
    dump(tmp_path/"manifest.json", dict(version=VERSION, sha256=SHA256, files={}))
    with pytest.raises(ValueError, match="缺少必要文件"):
        verify_manifest(tmp_path)


def test_previous_group_must_precede_match_and_stay_in_league():
    source = divisions()
    game = next(g for w in schedule() if w.league == "20260001" and w.protocol == "history"
                for g in w.target if g.stage == "卡位赛")
    record = evidence(game, source)
    assert record["prior_stage"] == "常规赛第二轮"
    assert abs(record["gap"]) == 1
    assert record["published"] < game.day
    assert evidence(replace(game, stage="常规赛第一轮"), source) is None
    assert evidence(replace(game, league="20250001"), source) is None
    delayed = {k:(v[0],game.day,v[2]) for k,v in source.items()}
    assert evidence(game, delayed) is None
    assert evidence(replace(game, teams=(replace(game.teams[0], known=False), game.teams[1])), source) is None


def test_exported_paths_keep_game_order_and_reconcile_final_value(tmp_path):
    # 合成的 17 轮轨迹只用于覆盖汇总接口和局序字段，不参与正式指标。
    games = []
    for i in (1, 2, 3):
        values = [dict(protocol="history", split="replication", league="mock", match=str((i+1)//2),
                       game=str(i), turn=j, bans=10, number=i, outcome=int(i%2), pre=.5,
                       before=.55, after=.54 if j == 17 else .55, post=.54)
                  for j in range(1, 18)]
        games.append(trajectory(values))
        values[-1]["after"] = .6
        with pytest.raises(ValueError, match="不连续"):
            trajectory(values)
    write_csv(tmp_path/"paths.csv", games)
    info = information(tmp_path, 100)
    assert {r["sample"]: r["games"] for r in info if r["model"] == "post"} == {
        "all": 3, "first": 1, "later": 2}
    assert all(r["base"] == "start" for r in info if r["model"] == "post")

def test_action_brier_uses_games_and_keeps_uncovered_actions():
    from eval.winrate.review import actions

    def step(game, diff):
        return dict(protocol="history", split="replication", match=game[0], game=game,
                    kind="double", role_brier=1., joint_brier=1.+diff)
    rows = [step("a1",.1), step("a1",.3), step("a2",-.2), step("b1",-.3)]
    item, = actions(rows, 50)
    assert (item["turns"], item["games"], item["series"]) == (4, 3, 2)
    assert item["delta"] == pytest.approx(-.1)
    with pytest.raises(ValueError, match="重复"):
        list(actions(rows + rows[:1], 50))
