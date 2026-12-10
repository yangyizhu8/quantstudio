"""PD-2026-0018 元测试：deploy 固件的 source 必须取第一跳产物（禁裸策略源码）。

两跳链路：第一跳 convert_source（source_import）注入 _QS_ORDER_SPLIT_EXT 等订单包装块；
第二跳 run_deploy（ptrade_deploy/transformer）注入 GUARD / PERSIST / MOUNT。
固件若把裸策略源码喂给 run_deploy，只覆盖第二跳 ⇒ 只在第一跳落地的改动被系统性漏检
（PD-0018 F1/F2、PD-0019 的 context.portfolio 代理均在第一跳）。
"""
from pathlib import Path

TESTS = Path(__file__).resolve().parents[1] / "tests"

# 白名单：历史固件（刻意只测第二跳——被测对象是 deploy 阶段注入/门禁，不含第一跳注入块）。
# 新增固件不得再入此名单。
_LEGACY_RAW_SOURCE = {
    "test_deploy_cli.py", "test_deploy_closedloop.py", "test_deploy_contract_getorder.py",
    "test_deploy_equiv.py", "test_deploy_gates.py", "test_deploy_gates_unknown.py",
    "test_deploy_guard_context.py", "test_deploy_gui.py", "test_deploy_mixedform.py",
    "test_deploy_nested_gate.py", "test_deploy_opendir_button.py", "test_deploy_pd0017.py",
    "test_deploy_pipeline.py", "test_deploy_quickmode.py", "test_deploy_rundaily.py",
    "test_deploy_statepath.py", "test_deploy_vault.py",
}

# 语义豁免类别（OI-17 裁定）：刻意以裸源码测第二跳严格输入闸门/边界拦截的负向单测；
# 严禁塞入 _LEGACY_RAW_SOURCE，且同文件内正向用例仍须经第一跳 convert_source 构造（不得搭车豁免）。
_INTENTIONAL_RAW_INPUT_GATE_TESTS: dict[str, str] = {
    "test_deploy_strict_gate.py": (
        "负向拦截用例（test_strict_gate_rejects_source_outside_roots 传越界裸源 outside/x.py、"
        "test_strict_gate_rejects_missing_gen_sidecar 与 test_compat_only_audits_never_relaxes 段② "
        "删除 .gen.json）必须刻意绕过 convert_source 以测 P0_preflight 输入闸门；"
        "同文件内正向 isolated 用例已由 convert_source 走两跳链路。"
    ),
}

_HOP1_MARKERS = ("convert_source(", "SourceConverter(", "run_import(")


def _deploy_fixtures():
    for p in sorted(TESTS.glob("test_deploy_*.py")):
        src = p.read_text(encoding="utf-8", errors="replace")
        if "run_deploy(" in src:
            yield p.name, src


def test_intentional_raw_input_gate_registry_valid():
    assert _INTENTIONAL_RAW_INPUT_GATE_TESTS, "_INTENTIONAL_RAW_INPUT_GATE_TESTS 不能为空"
    overlap = set(_INTENTIONAL_RAW_INPUT_GATE_TESTS) & _LEGACY_RAW_SOURCE
    assert not overlap, f"语义豁免类别与历史名单存在重叠：{sorted(overlap)}"
    assert "test_deploy_strict_gate.py" in _INTENTIONAL_RAW_INPUT_GATE_TESTS
    assert "test_deploy_strict_gate.py" not in _LEGACY_RAW_SOURCE
    for fname, reason in _INTENTIONAL_RAW_INPUT_GATE_TESTS.items():
        assert isinstance(reason, str) and reason.strip(), f"{fname} 缺少非空豁免理由"
        assert (TESTS / fname).is_file(), f"登记文件不存在：{fname}"


def test_fixture_covers_two_hop_pipeline():
    offenders = [
        n for n, s in _deploy_fixtures()
        if n not in _LEGACY_RAW_SOURCE
        and n not in _INTENTIONAL_RAW_INPUT_GATE_TESTS
        and not any(k in s for k in _HOP1_MARKERS)
    ]
    assert not offenders, (
        "以下 deploy 固件未覆盖第一跳（PD-2026-0018 两跳盲区）：" + ", ".join(offenders)
        + " —— fixture 内须先用 convert_source 产出第一跳产物再 run_deploy；"
          "若确属刻意测裸源负向拦截闸门，须在 _INTENTIONAL_RAW_INPUT_GATE_TESTS 登记非空理由并独立审核。")


def test_pd0018_fixture_is_two_hop():
    src = (TESTS / "test_deploy_f1f2f3_guard.py").read_text(encoding="utf-8")
    assert "convert_source(" in src, "PD-0018 fixture 未调用第一跳 convert_source"
    assert "run_deploy(" in src, "PD-0018 fixture 未调用第二跳 run_deploy"
