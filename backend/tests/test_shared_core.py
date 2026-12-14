"""防止领域规则反向依赖应用或离线建模依赖混入静态构建。"""

import ast
import sys
from pathlib import Path

from bpmind.schemas import BPReference
from kpl_core.competitions import EVALUATION_HOLDOUT, EVALUATION_LEAGUES, REFERENCE_LEAGUES, UNCERTAIN_POOLS

ROOT = Path(__file__).resolve().parents[2]


def _imports(path):
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            yield from (a.name.split(".")[0] for a in node.names)
        if isinstance(node, ast.ImportFrom) and not node.level:
            yield node.module.split(".")[0]


def test_dependency_direction():
    for path in (ROOT / "backend/kpl_core").rglob("*.py"):
        assert not set(_imports(path)) - sys.stdlib_module_names - {"kpl_core"}, path
    for path in (ROOT / "analytics").rglob("*.py"):
        if "tests" not in path.parts:
            assert "bpmind" not in _imports(path), path


def test_reference_and_evaluation_scopes_are_explicit():
    schema = BPReference.model_json_schema()["properties"]["leagueId"]
    assert tuple(schema["anyOf"][0]["enum"]) == REFERENCE_LEAGUES
    assert EVALUATION_HOLDOUT == "20260004"
    assert EVALUATION_LEAGUES == ("20260001", "20260003", EVALUATION_HOLDOUT)
    assert set(EVALUATION_LEAGUES) <= set(REFERENCE_LEAGUES)
    assert not set(REFERENCE_LEAGUES).intersection(league for league, _, _ in UNCERTAIN_POOLS)
