"""双日复查必须按整场隔离，原开发集与年度总决赛的时间切分不得变化。"""

from collections import Counter
from contextlib import closing
from datetime import date

import pytest

from kpl_core.dataset import connect

from eval.datasets import cohorts as calendar
from eval.datasets.records import roster_coverage


def test_replication_calendar_disjoint_and_short():
    with closing(connect()) as db:
        primary = calendar.cohorts(db)
        extra = calendar.cohorts(db, "replication")
        assert [sum(len(c.target) for c in primary if c.split == s)
                for s in ("development", "finals")] == [129, 35]
        assert len(extra) == 8 and all(c.split == "replication" for c in extra)
        assert sum(sum(roster_coverage(db, b)) for b in extra) == 660
        seen = {g.match for b in primary for g in b.reference + b.target}
        for b in extra:
            refs = {g.start[:10] for g in b.reference}
            days = {g.start[:10] for g in b.target}
            assert len(refs) == 2 and len(days) == 1 and max(refs) < min(days)
            assert (date.fromisoformat(max(days)) - date.fromisoformat(min(refs))).days <= 4
            matches = {g.match for g in b.reference + b.target}
            assert not matches & seen
            seen.update(matches)
        assert Counter(g.group for c in extra for g in c.target) == {"S": 30, "A": 31, "B": 10, "编号组": 24}


def test_replication_calendar_rejects_overlap_even_if_membership_is_valid(monkeypatch):
    old = calendar.table

    def duplicated(name):
        data = old(name)
        return data + data[:1] if name == "replication.csv" else data

    monkeypatch.setattr(calendar, "table", duplicated)
    with closing(connect()) as db:
        with pytest.raises(ValueError, match="重复进入窗口"):
            calendar.cohorts(db, "replication")
        with pytest.raises(ValueError, match="未知"):
            calendar.cohorts(db, "typo")
