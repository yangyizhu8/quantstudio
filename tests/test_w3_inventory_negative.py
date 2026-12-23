"""[SDD-SYNC: v1.3 SPEC-W3-DISPLAY-001] 对单一变异副本做静态反证。"""
import copy
import json
from pathlib import Path

import pytest

from scripts import check_three_end_parity_inventory as checker

ROOT = Path(__file__).resolve().parents[1]
APP = "quantstudio/web/app.py"
CLI = "quantstudio/delivery/readonly_cli.py"
GUI = "quantstudio/gui/tabs/task_tab.py"
API = "quantstudio/web/api/sync_diagnosis.py"
PAGE = "webapp/src/pages/TasksPage.vue"
SERVICE = "quantstudio/delivery/readonly_diagnosis.py"


class Candidate(checker.SourceReader):
    def __init__(self, path, old, new):
        super().__init__(ROOT, "worktree")
        self.path = path
        self.old = old
        self.new = new

    def read_text(self, path):
        text = super().read_text(path)
        if path == self.path:
            assert self.old in text
            text = text.replace(self.old, self.new)
        return text


def domain():
    inv = json.loads((ROOT / "config/three_end_parity_inventory.json").read_text(encoding="utf8"))
    return next(x for x in inv["domains"] if x["domain_id"] == "w3_watermark_and_tasks")


@pytest.mark.parametrize("path,old,new,reason", [
    (CLI, "diagnose(context_factory())", "dict()", "main -> diagnose"),
    (CLI, "describe(row)", "str(row)", "main -> describe"),
    (GUI, "self._request_diagnosis()", "self.mw.db_helper.get_watermarks()", "bypass get_watermarks"),
    (GUI, 'cell("session_max")', 'cell("db_max_raw")', "raw fallback"),
    (GUI, "item.setToolTip(tip)", "item.setToolTip('')", "item.setToolTip"),
    (API, "JSONResponse(view,", "JSONResponse({},", "GET /api/sync/diagnosis -> view"),
    (APP, 'frozenset({"/api/healthz"})', 'frozenset({"/api/healthz","/api/sync/diagnosis"})', "PUBLIC_PATHS"),
    (SERVICE, '"footnote_zh"', '"omitted"', "footnote_zh"),
    (SERVICE, 'projection["items"]', 'result["items"]', "diagnose_sync -> G2"),
    (PAGE, "row.cloud_g2.footnote_zh", "row.review", "missing footnote_zh"),
    (PAGE, "row.cloud_g2.raw_cloud_comparison", "row.review", "missing raw_cloud_comparison"),
    (PAGE, "await api.syncDiagnosis()", "null", "syncDiagnosis request"),
])
def test_inventory_mutants(path, old, new, reason):
    errors = checker._w3_check(Candidate(path, old, new), domain())
    assert any(reason in error for error in errors), errors


@pytest.mark.parametrize("field,value", [
    ("spec_id", None), ("behavior_test_refs", []), ("behavior_test_refs", ["tests/test_x.py::test_x"]),
    ("web_routes", ["GET /wrong"]), ("cli_scripts", ["unrelated"]), ("security_gates", []),
])
def test_inventory_identity(field, value):
    candidate = copy.deepcopy(domain())
    candidate[field] = value
    errors = checker._w3_check(checker.SourceReader(ROOT, "worktree"), candidate)
    assert any("inventory" in error for error in errors)


def test_exact_history_only():
    args = ["head", False, checker._BASE, checker._BLOB, {}]
    assert checker._history(*args)
    for i, other in enumerate(["worktree", True, "other", "other", domain()]):
        changed = list(args)
        changed[i] = other
        assert not checker._history(*changed)
