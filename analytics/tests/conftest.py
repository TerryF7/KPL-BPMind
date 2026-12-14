"""发布件回归使用应用固定的 SHA-256。"""

from contextlib import closing

import pytest

from analytics.events import events
from kpl_core.dataset import connect


@pytest.fixture(scope="session")
def tournaments():
    with closing(connect()) as db:
        return {e.id: e for e in events(db)}


@pytest.fixture(scope="session")
def finals(tournaments):
    return tournaments["20260004"]
