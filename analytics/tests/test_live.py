"""本地 Web 胜率对接。只验证推理一致性，不能据此评估预测精度。"""

from datetime import date

import pytest
from scipy.special import expit

from analytics.models.live import CALIBRATION, _history, model_for
from analytics.models.strength import Fixture


def test_live_history_covers_2019_and_excludes_future_results():
    games, last, cutoff = _history(date(2020, 3, 25))
    assert {g.league[:4] for g in games} == {"2019", "2020"}
    assert all(g.timed and not g.blind and g.end[:10] < "2020-03-25" for g in games)
    assert all(0 < (cutoff - date.fromisoformat(g.day)).days <= 365 for g in games)
    assert last.end == max(g.end for g in games)


@pytest.fixture(scope="module")
def live():
    return model_for(date(2026, 12, 15))


def test_live_snapshot_uses_history_calibration_and_public_picks(live, finals):
    assert live.last_day == date(2026, 11, 14)
    game = next(g for g in finals.drafts if g.number == 1 and sum(len(t.heroes) for t in g.turns) == 20)
    history = tuple(h for turn in game.turns for h in turn.heroes)
    teams = tuple(s.id for s in game.teams)
    score = lambda n: live.predict(history[:n], teams, ((), ()))
    for n in range(5, 21):
        prob, reason = score(n)
        assert 0 < prob < 1 and "计入双方战队实力" in reason
        assert score(n) == (prob, reason)
        if n < 19:
            assert "模拟后续禁选" in reason
    assert "末手枚举" in score(19)[1]
    assert "已锁阵" in score(20)[1]
    fixture = Fixture("2026", teams, ((), ()), (None, None))
    base = CALIBRATION.pre(live.strength.project([fixture]).probability)[0]
    blue, red = [sum(live.rollout.effects[h] for h in s.picks) for s in game.teams]
    assert score(20)[0] == pytest.approx(expit(base + blue - red))


def test_unknown_opponent_does_not_imply_a_non_kpl_strength_gap(live):
    # Synthetic first pick. One named team alone must not get the league bonus.
    prefix = ("101", "102", "103", "104", "105")
    def estimate(teams):
        return live.predict(prefix, teams, ((), ()))
    assert estimate(("10020", None)) == estimate((None, None)) == estimate(("10020", "999999"))
    assert estimate(("10020", "10027"))[0] != estimate(("10027", "10020"))[0]
