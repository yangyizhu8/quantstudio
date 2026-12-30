# -*- coding: utf-8 -*-
"""SPEC-CONV-EDGE-002/003 QMT static fixtures and D-30 pre-fix counterexamples."""
from __future__ import annotations

import ast
import builtins
import datetime as dt
import hashlib
import json
import ntpath
import os
import types
from pathlib import Path

import pytest

from quantstudio.strategy_compiler import orchestrator
from quantstudio.strategy_compiler.source_import_qmt import convert_source_qmt
from tests.item172_c2_p0._helpers import (
    assert_line_contains,
    assert_synthetic_smoke,
    feature_version_parse,
    load_fixture,
    make_synthetic_result,
    read_repo_line,
    read_repo_text,
    repo_path,
)

FIXTURE = "qmt_static_anchors.json"
SOURCE_QMT = "quantstudio/strategy_compiler/source_import_qmt.py"
TEMPLATE = "quantstudio/strategy_compiler/templates/qmt_daily.py.j2"


def _extract_string_const(rel: str, const_name: str) -> str:
    tree = ast.parse(read_repo_text(rel))
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Assign)
            and len(node.targets) == 1
            and isinstance(node.targets[0], ast.Name)
            and node.targets[0].id == const_name
        ):
            if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                return node.value.value
    raise AssertionError(f"{const_name} not found in {rel}")


def _extract_d30_parts():
    header = _extract_string_const(SOURCE_QMT, "_QS_QMT_MODULE_HEADER")
    htree = ast.parse(header)
    const_src = const_val = func_src = None
    for node in htree.body:
        if (
            isinstance(node, ast.Assign)
            and isinstance(node.targets[0], ast.Name)
            and node.targets[0].id == "_QS_QMT_INSTR_SNAP_PATH"
        ):
            const_src = ast.get_source_segment(header, node)
            const_val = node.value.value
        if isinstance(node, ast.FunctionDef) and node.name == "_qs_snapshot_load":
            func_src = ast.get_source_segment(header, node)
    assert const_src and func_src
    return header, const_src, const_val, func_src


def test_qmt_py36_oracle_and_static_anchors():
    data = load_fixture(FIXTURE)
    assert_synthetic_smoke(data)
    for check in data["line_checks"]:
        if "equals" in check:
            actual = read_repo_line(check["path"], check["line"])
            assert actual == check["equals"], (check, actual)
        else:
            assert_line_contains(check["path"], check["line"], check["contains"])
    template = read_repo_text(TEMPLATE)
    for forbidden in data["template_forbidden"]:
        assert forbidden not in template
    assert "get_divid_factors" not in read_repo_text(SOURCE_QMT)
    assert "get_divid_factors" not in template

    # Independent Python grammar oracle for built-in 3.6.8 (and 3.5 track).
    ok36, _ = feature_version_parse("x = f'{1}'\n", (3, 6))
    assert ok36 is True
    ok36_walrus, _ = feature_version_parse("if (n := 1):\n    pass\n", (3, 6))
    assert ok36_walrus is False
    ok36_match, _ = feature_version_parse("match x:\n    case 1:\n        pass\n", (3, 6))
    assert ok36_match is False
    ok35_fstring, _ = feature_version_parse("x = f'{1}'\n", (3, 5))
    assert ok35_fstring is False
    ok36_async, _ = feature_version_parse("async def f():\n    pass\n", (3, 6))
    assert ok36_async is True
    synthetic = make_synthetic_result(
        qmt_python="3.6.8",
        template_first_line="#coding:gbk",
        template_external_io=False,
        get_divid_factors_unconsumed=True,
    )
    assert_synthetic_smoke(synthetic)


def test_qmt_gbk_write_fail_closed_and_success(tmp_path: Path):
    bad_path = tmp_path / "bad_qmt.py"
    with pytest.raises(orchestrator.StrategyPipelineError):
        orchestrator._write_qmt_product("#coding:gbk\nx = '\U0001f600'\n", bad_path)
    assert bad_path.exists() is False
    good_path = tmp_path / "good_qmt.py"
    code = "#coding:gbk\nx = '中文'\n"
    orchestrator._write_qmt_product(code, good_path)
    assert good_path.read_bytes() == code.encode("gbk")
    assert good_path.read_bytes().decode("gbk") == code
    assert good_path.read_bytes().splitlines()[0] == b"#coding:gbk"
    synthetic = make_synthetic_result(
        gbk_fail_closed_raised=True,
        partial_file_written=False,
        gbk_success_roundtrip=True,
    )
    assert_synthetic_smoke(synthetic)


def test_qmt_converted_product_first_line_gbk_and_d30_current_gap(tmp_path: Path):
    source = tmp_path / "item172_qmt_probe.py"
    source.write_text(
        "# coding: utf-8\n"
        "def initialize(context):\n"
        "    g.done = False\n\n"
        "def handle_data(context, data):\n"
        "    order_target_value('510300.SS', 10000)\n",
        encoding="utf-8",
    )
    result = convert_source_qmt(source, strategy_id="item172_qmt_probe", verbose=False)
    assert result.converted_code.splitlines()[0] == "#coding:gbk"
    result.converted_code.encode("gbk")
    assert "_QS_QMT_INSTR_SNAP_PATH" in result.converted_code
    assert "open(_QS_QMT_INSTR_SNAP_PATH" in result.converted_code
    # D-30 imports os/json/hashlib into the QMT product for external snapshot IO.
    assert "import os" in result.converted_code
    synthetic = make_synthetic_result(
        converted_first_line="#coding:gbk",
        converted_gbk_encodable=True,
        injected_d30_absolute_path=True,
        injected_d30_open_absolute_path=True,
        gap="GAP-CONV-05",
    )
    assert_synthetic_smoke(synthetic)


def test_qmt_contextinfo_docs_and_stub_gap_declared():
    assert_line_contains(
        "docs/qmt/inner-api/02-使用须知.md", 24, "ContextInfo"
    )
    assert_line_contains(
        "docs/qmt/inner-api/06-系统函数.md", 8, "重置到上一根bar的结束状态"
    )
    assert_line_contains(
        "tests/qmt_stub.py", 606, "ContextInfo 会随着 bar 的切换而重置到上一根 bar 的结束状态"
    )
    assert_line_contains(
        "tests/qmt_stub.py", 608, "跨 bar 持久化同一 ContextInfo 对象"
    )
    from tests.qmt_stub import QmtStubContext

    store = types.SimpleNamespace(
        universe=["510300.SH"],
        dates=[dt.date(2026, 1, 5), dt.date(2026, 1, 6)],
    )
    ctx = QmtStubContext(store, account=object(), barpos=0)
    ctx.custom_flag = 123
    ctx.barpos = 1
    ctx.bar_date = store.dates[1]
    # Explicit current counterexample: stub persists across bar, platform doc
    # says ContextInfo resets to the previous bar's end state.
    assert getattr(ctx, "custom_flag", None) == 123
    assert "跨 bar 持久化" in QmtStubContext.__doc__
    assert "重置到上一根 bar 的结束状态" in QmtStubContext.__doc__
    synthetic = make_synthetic_result(
        case="contextinfo_stub_vs_platform",
        platform_doc_resets=True,
        stub_persists_custom_attr=True,
        declared_gap=True,
    )
    assert_synthetic_smoke(synthetic)


def test_d30_source_line_2761_absolute_path_and_mock_open(monkeypatch):
    data = load_fixture(FIXTURE)
    assert_synthetic_smoke(data)
    line = read_repo_line(SOURCE_QMT, data["d30"]["line"])
    assert "_QS_QMT_INSTR_SNAP_PATH" in line
    assert "miniQMT策略实盘" in line
    assert data["d30"]["expected_suffix"] in line

    header, const_src, const_val, func_src = _extract_d30_parts()
    assert ntpath.isabs(const_val)
    assert const_val.endswith(data["d30"]["expected_suffix"])
    assert "open(_QS_QMT_INSTR_SNAP_PATH" in header

    called: dict = {}
    fake_bytes = json.dumps(
        {"enabled": True, "records": {"510300.SH": {"high_limit": 9.9}}}
    ).encode("utf-8")

    class _FakeFile:
        def __init__(self, path, mode="r", *args, **kwargs):
            called["path"] = str(path)
            called["mode"] = mode

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return fake_bytes

    monkeypatch.setattr(builtins, "open", _FakeFile)
    fake_os = types.SimpleNamespace(
        path=types.SimpleNamespace(
            exists=lambda p: True, basename=os.path.basename
        )
    )
    ns = {
        "os": fake_os,
        "hashlib": hashlib,
        "json": json,
        "_QS_QMT_ONCE": {},
        "_QS_QMT_SNAP_STATE": None,
    }
    exec(const_src, ns)
    exec(func_src, ns)
    st = ns["_qs_snapshot_load"]()
    assert st["state"] == "loaded"
    assert st["n"] == 1
    assert called.get("path") == const_val
    assert called.get("mode") == "rb"
    synthetic = make_synthetic_result(
        case="d30_pre_fix_mock",
        absolute_path=const_val,
        open_called=True,
        snapshot_state=st["state"],
        snapshot_records=st["n"],
    )
    assert_synthetic_smoke(synthetic)


@pytest.mark.xfail(
    strict=True,
    reason=(
        "GAP-CONV-05/AC-CONV-EDGE-03: D-30 source_import_qmt.py:2761 injects "
        "absolute snapshot path; must embedded-constant or explicitly disable in C3"
    ),
)
def test_gap_conv_05_d30_requires_embedded_or_disabled_path():
    """strict xfail: GAP-CONV-05 / AC-CONV-EDGE-03.

    source_import_qmt.py:2761 currently injects the absolute path
    D:\\miniQMT策略实盘\\QuantStudio\\output\\qmt_snapshot\\instrument_snapshot.json
    into every QMT product. QMT built-in forbids external path loading / file
    IO; C3 must replace it with an embedded constant or explicit disable.
    """
    _header, _const_src, const_val, _func_src = _extract_d30_parts()
    synthetic = make_synthetic_result(
        gap="GAP-CONV-05", absolute=ntpath.isabs(const_val), path=const_val
    )
    assert_synthetic_smoke(synthetic)
    assert not ntpath.isabs(const_val), (
        "GAP-CONV-05: D-30 still uses an absolute external snapshot path"
    )


@pytest.mark.xfail(
    strict=True,
    reason=(
        "GAP-CONV-05/AC-CONV-EDGE-03: D-30 MODULE_HEADER still imports os and "
        "opens absolute snapshot path at runtime; QMT built-in forbids external file IO"
    ),
)
def test_gap_conv_05_d30_requires_no_external_file_io():
    """strict xfail: GAP-CONV-05 / AC-CONV-EDGE-03 external file IO."""
    header, _const_src, _const_val, _func_src = _extract_d30_parts()
    synthetic = make_synthetic_result(
        gap="GAP-CONV-05",
        has_open_snapshot="open(_QS_QMT_INSTR_SNAP_PATH" in header,
        has_os_import="import os" in header,
    )
    assert_synthetic_smoke(synthetic)
    assert "open(_QS_QMT_INSTR_SNAP_PATH" not in header, (
        "GAP-CONV-05: D-30 snapshot loader still performs external file IO"
    )


def _extract_status_flags():
    ext = _extract_string_const(SOURCE_QMT, "_QS_QMT_STOCK_INFO_EXT")
    tree = ast.parse(ext)
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name == "_qs_status_flags":
            return ast.get_source_segment(ext, node)
    raise AssertionError("_qs_status_flags not found in _QS_QMT_STOCK_INFO_EXT")


def test_qmt_status_flags_halt_st_delist_boundary():
    fn_src = _extract_status_flags()
    ns = {
        "_qs_pick_ctx": lambda C: C,
        "_qs_instr_detail": lambda code, C: getattr(C, "_detail", None),
    }
    exec(fn_src, ns)
    status_flags = ns["_qs_status_flags"]

    st_halt = types.SimpleNamespace(
        _detail={
            "InstrumentName": "*ST测试",
            "InstrumentStatus": 1,
            "ExpireDate": 99999999,
        }
    )
    flags, ok = status_flags("510300.SH", st_halt)
    assert ok is True
    assert flags == {"ST": True, "HALT": True, "DELISTING": False}

    missing_status = types.SimpleNamespace(_detail={"InstrumentName": "测试"})
    flags_missing, ok_missing = status_flags("510300.SH", missing_status)
    assert (flags_missing, ok_missing) == ({}, False)

    normal = types.SimpleNamespace(
        _detail={
            "InstrumentName": "测试",
            "InstrumentStatus": 0,
            "ExpireDate": 99999999,
        }
    )
    flags_normal, ok_normal = status_flags("510300.SH", normal)
    assert ok_normal is True
    assert flags_normal == {"ST": False, "HALT": False, "DELISTING": False}

    delisted = types.SimpleNamespace(
        _detail={
            "InstrumentName": "测试",
            "InstrumentStatus": 0,
            "ExpireDate": 20200101,
        }
    )
    flags_delisted, ok_delisted = status_flags("510300.SH", delisted)
    assert ok_delisted is True
    assert flags_delisted["DELISTING"] is True

    synthetic = make_synthetic_result(
        case="halt_st_delist_static_extract",
        halt_missing_fail_closed=True,
        st_flag=True,
        halt_flag=True,
        delisting_flag=True,
    )
    assert_synthetic_smoke(synthetic)
