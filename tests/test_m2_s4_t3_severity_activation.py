# -*- coding: utf-8 -*-
"""RFP-M2-005 (M2-S4 / OI-06 / T3) 修复分级与响应机制激活专项测试（T3-01..T3-12）。"""
from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
POLICY_PATH = REPO_ROOT / "config" / "t3_severity_policy.json"
ROLLBACK_SCRIPT = REPO_ROOT / "scripts" / "check_rollback_action.py"
TRACKER_SCRIPT = REPO_ROOT / "scripts" / "t3_sla_tracker.py"
LEDGER_PATH = REPO_ROOT / "docs" / "t3-severity-activation-ledger.md"
PARITY_SCRIPT = REPO_ROOT / "scripts" / "check_three_end_parity_inventory.py"


def _load_tracker():
    assert TRACKER_SCRIPT.is_file(), f"缺少 SLA 跟踪脚本: {TRACKER_SCRIPT}"
    spec = importlib.util.spec_from_file_location("t3_sla_tracker", TRACKER_SCRIPT)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["t3_sla_tracker"] = mod
    spec.loader.exec_module(mod)
    return mod


def _run_rollback(*args: str, cwd: Path | None = None) -> tuple[int, dict]:
    assert ROLLBACK_SCRIPT.is_file(), f"缺少 C3 检查脚本: {ROLLBACK_SCRIPT}"
    proc = subprocess.run(
        [sys.executable, str(ROLLBACK_SCRIPT), *args, "--json"],
        cwd=str(cwd or REPO_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    payload = json.loads(proc.stdout) if proc.stdout.strip() else {}
    return proc.returncode, payload


def _git(repo: Path, *args: str) -> str:
    res = subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    return res.stdout.strip()


def _init_temp_git_repo(tmp_path: Path, initial_files: dict[str, str]) -> tuple[Path, str]:
    repo = tmp_path / "repo"
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init")
    _git(repo, "config", "user.name", "T3 Tester")
    _git(repo, "config", "user.email", "t3@example.com")
    _git(repo, "config", "core.autocrlf", "false")
    for rel, content in initial_files.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(content.encode("utf-8"))
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "init baseline")
    base_sha = _git(repo, "rev-parse", "HEAD")
    return repo, base_sha


def test_t3_01_policy_completeness_and_tier_split():
    """T3-01: policy 配置完整性与 C1 分档加载。"""
    assert POLICY_PATH.is_file(), f"缺少策略配置文件: {POLICY_PATH}"
    policy = json.loads(POLICY_PATH.read_text(encoding="utf-8"))
    assert policy["version"] == "T3-v1.0"
    assert policy["status"] == "ACTIVE"
    assert policy["adopted_scheme"] == "B"
    assert policy["clock_start_rule"] == "C1-2"
    assert policy["clock_window_rule"] == "C2-1"

    levels = policy["levels"]
    assert levels["P0"] == {
        "response_minutes": 15,
        "fix_hours": 4,
        "stage1_rollback_target_minutes": 30,
        "auth_short_wait_minutes": 30,
        "three_end_backfill_hours": 12,
    }
    assert levels["P1"] == {
        "response_minutes": 60,
        "fix_hours": 12,
        "auth_short_wait_minutes": 240,
        "three_end_backfill_hours": 24,
    }
    assert levels["P2"] == {
        "response_minutes": 240,
        "fix_hours": 72,
        "auth_short_wait_minutes": 240,
        "three_end_backfill_hours": {
            "tier_a_state_machine": 72,
            "tier_bc_display_other": 168,
        },
    }
    assert levels["P3"] == {
        "response_minutes": 1440,
        "fix_hours": 168,
        "auth_short_wait_minutes": 1440,
        "three_end_backfill_hours": 336,
    }

    assert policy["c1_2_confirm_limit_minutes"] == 120
    assert policy["c2_1_workday_window"] == {"start": "09:00", "end": "22:00"}
    assert policy["p0_continuous_market_window"] == {"start": "09:15", "end": "15:15"}
    assert policy["n13_reminder_interval_minutes"] == 240
    assert len(policy["forbidden_vague_words"]) == 8
    assert "N/A（机制未生效" in policy["forbidden_active_placeholders"]
    assert "机制未生效" in policy["forbidden_active_placeholders"]
    assert policy["forbidden_bare_zero_columns"] == ["响应耗时", "修复耗时"]
    assert len(policy["c3_protected_modules"]) == 7
    assert "quantstudio/delivery/import_kernel.py" in policy["c3_protected_modules"]


def test_t3_02_c3_1_command_blacklist():
    """T3-02: C3-1 黑名单回退命令拦截（M4 严守设计 L90，全量拦截 git restore），常规命令放行。"""
    bad_cmds = [
        "git reset --hard HEAD",
        "git reset --soft HEAD~1",
        "git revert abcdef12",
        "git checkout -- quantstudio/delivery/import_kernel.py",
        "git restore docs/README.md",
        "git restore --staged docs/a.md",
        "git restore -S docs/a.md",
        "git clean -fd",
        "git branch -f main HEAD~1",
        "git push --force origin main",
        "git push -f",
    ]
    for cmd in bad_cmds:
        rc, res = _run_rollback("--command", cmd)
        assert rc == 2, f"应拦截命令 {cmd}，实际返回 {rc}: {res}"
        assert "C3-1" in res["matched_rules"]

    safe_cmds = [
        "git status --porcelain",
        "git diff --stat",
        "git checkout -b feat/new-branch",
        "pytest tests/test_m2_s4_t3_severity_activation.py",
    ]
    for cmd in safe_cmds:
        rc, res = _run_rollback("--command", cmd)
        assert rc == 0, f"常规命令误杀 {cmd}: {res}"
        assert res["matched_rules"] == []


def test_t3_03_c3_2_effective_code_shrinkage(tmp_path: Path):
    """T3-03: C3-2 单文件有效代码异常收缩拦截，纯注释空行清理不误报。"""
    effective_lines = "\n".join(f"x_{i} = {i} + 1" for i in range(60)) + "\n"
    comment_lines = "\n".join(f"# comment {i}" if i % 2 == 0 else "" for i in range(70)) + "\n"
    repo, base_sha = _init_temp_git_repo(
        tmp_path,
        {
            "mod_code.py": "def keep_me():\n    return 1\n" + effective_lines,
            "mod_comments.py": comment_lines + "def stay():\n    return 2\n",
        },
    )

    # 1) 删除 60 行有效代码，仅加 2 行 -> 命中 C3-2
    (repo / "mod_code.py").write_bytes(b"def keep_me():\n    return 1\na = 1\nb = 2\n")
    _git(repo, "add", "mod_code.py")
    _git(repo, "commit", "-m", "shrink effective code")
    shrink_sha = _git(repo, "rev-parse", "HEAD")

    rc, res = _run_rollback("--repo", str(repo), "--base", base_sha, "--head", shrink_sha)
    assert rc == 2, res
    assert "C3-2" in res["matched_rules"]

    # 2) 仅删除 70 行注释与空行，不改动有效代码 -> exit 0
    (repo / "mod_comments.py").write_bytes(b"def stay():\n    return 2\n")
    _git(repo, "add", "mod_comments.py")
    _git(repo, "commit", "-m", "clean comments only")
    clean_sha = _git(repo, "rev-parse", "HEAD")

    rc2, res2 = _run_rollback("--repo", str(repo), "--base", shrink_sha, "--head", clean_sha)
    assert rc2 == 0, res2
    assert res2["matched_rules"] == []


def test_t3_04_c3_3_public_symbol_or_subcommand_disappeared(tmp_path: Path):
    """T3-04: C3-3 非同名公开符号与子命令移除拦截（M3），私有清理与同名签名扩展不误报。"""
    src = (
        "def public_api(x):\n"
        "    return x + 1\n\n"
        "class FooService:\n"
        "    pass\n\n"
        "def _private_helper():\n"
        "    return 0\n\n"
        "def build_cli(sub):\n"
        '    sub.add_parser("deploy")\n'
    )
    repo, base_sha = _init_temp_git_repo(tmp_path, {"pkg/api.py": src})

    # 1) 删除公开符号与 deploy 子命令
    (repo / "pkg/api.py").write_bytes(b"def _private_helper():\n    return 0\n\ndef build_cli(sub):\n    pass\n")
    _git(repo, "add", "pkg/api.py")
    _git(repo, "commit", "-m", "remove public api")
    bad_sha = _git(repo, "rev-parse", "HEAD")

    rc, res = _run_rollback("--repo", str(repo), "--base", base_sha, "--head", bad_sha)
    assert rc == 2, res
    assert "C3-3" in res["matched_rules"]

    # 2) M3 反证：删公开 foo、同时新增无关公开 bar -> 不得数量抵消，必须命中 C3-3
    repo_m3, base_m3 = _init_temp_git_repo(
        tmp_path / "m3",
        {"pkg/mod.py": "def foo(a):\n    return a\n"},
    )
    (repo_m3 / "pkg/mod.py").write_bytes(b"def bar(b):\n    return b\n")
    _git(repo_m3, "add", "pkg/mod.py")
    _git(repo_m3, "commit", "-m", "replace foo with bar")
    head_m3 = _git(repo_m3, "rev-parse", "HEAD")
    rc_m3, res_m3 = _run_rollback("--repo", str(repo_m3), "--base", base_m3, "--head", head_m3)
    assert rc_m3 == 2, res_m3
    assert "C3-3" in res_m3["matched_rules"]

    # 3) 仅移除私有 _private_helper 并保留同名 public_api 扩展签名 -> 放行
    repo2, base2 = _init_temp_git_repo(tmp_path / "r2", {"pkg/api.py": src})
    src_kept = (
        "def public_api(x, y=0):\n"
        "    return x + y + 1\n\n"
        "class FooService:\n"
        "    pass\n\n"
        "def build_cli(sub):\n"
        '    sub.add_parser("deploy")\n'
    )
    (repo2 / "pkg/api.py").write_bytes(src_kept.encode("utf-8"))
    _git(repo2, "add", "pkg/api.py")
    _git(repo2, "commit", "-m", "drop private helper and extend public_api")
    ok_sha = _git(repo2, "rev-parse", "HEAD")

    rc2, res2 = _run_rollback("--repo", str(repo2), "--base", base2, "--head", ok_sha)
    assert rc2 == 0, res2
    assert res2["matched_rules"] == []


def test_t3_05_c3_4_protected_module_validation_downgrade(tmp_path: Path):
    """T3-05: C3-4 受保护模块校验/仲裁逻辑降级拦截（N1 含直删 raise 与改 return）。"""
    target_rel = "quantstudio/web/services/ptrade_deploy_svc.py"
    before = (
        "def _arbitrate(lock_scope, job):\n"
        "    if not lock_scope:\n"
        '        raise ValueError("missing lock")\n'
        "    return True\n"
    )
    repo, base_sha = _init_temp_git_repo(tmp_path, {target_rel: before})

    # 1) 将 raise 降级为 pass 并注释原 raise
    after_pass = (
        "def _arbitrate(lock_scope, job):\n"
        "    if not lock_scope:\n"
        "        pass\n"
        '        # raise ValueError("missing lock")\n'
        "    return True\n"
    )
    (repo / target_rel).write_bytes(after_pass.encode("utf-8"))
    _git(repo, "add", target_rel)
    _git(repo, "commit", "-m", "bypass lock validation")
    bad_sha = _git(repo, "rev-parse", "HEAD")
    rc, res = _run_rollback("--repo", str(repo), "--base", base_sha, "--head", bad_sha)
    assert rc == 2, res
    assert "C3-4" in res["matched_rules"]

    # 2) N1：直接删除 raise 行或改为 return True -> 均必拦
    repo_n1, base_n1 = _init_temp_git_repo(tmp_path / "n1", {target_rel: before})
    (repo_n1 / target_rel).write_bytes(
        b"def _arbitrate(lock_scope, job):\n    if not lock_scope:\n        return True\n    return True\n"
    )
    _git(repo_n1, "add", target_rel)
    _git(repo_n1, "commit", "-m", "replace raise with return True")
    sha_n1 = _git(repo_n1, "rev-parse", "HEAD")
    rc_n1, res_n1 = _run_rollback("--repo", str(repo_n1), "--base", base_n1, "--head", sha_n1)
    assert rc_n1 == 2, res_n1
    assert "C3-4" in res_n1["matched_rules"]

    # 3) 等价替换升级校验异常（raise ValueError -> raise RuntimeError）-> 放行
    repo_ok, base_ok = _init_temp_git_repo(tmp_path / "ok_guard", {target_rel: before})
    (repo_ok / target_rel).write_bytes(
        b'def _arbitrate(lock_scope, job):\n    if not lock_scope:\n        raise RuntimeError("strict lock")\n    return True\n'
    )
    _git(repo_ok, "add", target_rel)
    _git(repo_ok, "commit", "-m", "upgrade exception type")
    sha_ok = _git(repo_ok, "rev-parse", "HEAD")
    rc_ok, res_ok = _run_rollback("--repo", str(repo_ok), "--base", base_ok, "--head", sha_ok)
    assert rc_ok == 0, res_ok
    assert res_ok["matched_rules"] == []


def test_t3_06_incremental_feature_patch_allowed(tmp_path: Path):
    """T3-06: 常规增量补丁与测试追加零误杀放行。"""
    repo, base_sha = _init_temp_git_repo(
        tmp_path,
        {
            "quantstudio/delivery/verify.py": "def verify_item(x):\n    assert x is not None\n    return True\n",
            "tests/test_verify.py": "def test_ok():\n    assert True\n",
        },
    )
    (repo / "quantstudio/delivery/verify.py").write_bytes(
        b"def verify_item(x):\n    assert x is not None\n    return True\n\n"
        b"def verify_extra(y):\n    if y < 0:\n        raise ValueError('neg')\n    return y\n"
    )
    (repo / "tests/test_verify.py").write_bytes(
        b"def test_ok():\n    assert True\n\n"
        b"def test_extra_raises():\n    assert 1 + 1 == 2\n"
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "incremental guard and test")
    head_sha = _git(repo, "rev-parse", "HEAD")

    rc, res = _run_rollback("--repo", str(repo), "--base", base_sha, "--head", head_sha)
    assert rc == 0, res
    assert res["matched_rules"] == []


def test_t3_07_c1_2_and_c2_1_cross_window_standard_case():
    """T3-07: C1-2 (120m 上限回拨) + C2-1 (21:30 P0 240m -> 次工作日 12:30)。"""
    tracker = _load_tracker()

    # 1) T3 §3.2 标准算例：工作日 2026-12-16 21:30 起算，P0 240m -> 次工作日 12:30
    deadline = tracker.compute_deadline("2026-12-16T21:30:00+08:00", 240, level="P0")
    assert deadline == "2026-12-17T12:30:00+08:00"

    # 跨周末场景：周五 21:30 -> 下周一 12:30
    deadline_fri = tracker.compute_deadline("2026-12-18T21:30:00+08:00", 240, level="P0")
    assert deadline_fri == "2026-12-21T12:30:00+08:00"

    # 2) M1：确认延迟 120m59s (7259s > 7200s) 必须回拨；121m 同理；120m00s 不回拨
    ev_120m59s = tracker.evaluate_event({
        "event_id": "T3-C12-SEC",
        "level": "P2",
        "reported_at": "2026-12-16T10:00:00+08:00",
        "triaged_at": "2026-12-16T12:00:59+08:00",
        "first_response_at": "2026-12-16T12:10:00+08:00",
        "fixed_at": "2026-12-16T13:00:00+08:00",
    })
    assert ev_120m59s["triage_delay_seconds"] == 7259
    assert ev_120m59s["triage_delay_minutes"] == 120
    assert ev_120m59s["c1_2_fallback_to_reported"] is True
    assert ev_120m59s["sla_clock_start"] == "2026-12-16T10:00:00+08:00"
    assert ev_120m59s["response_minutes"] == 130
    assert ev_120m59s["fix_minutes"] == 180

    # 确认延迟 121m (>120m) 同样回拨
    ev_late = tracker.evaluate_event({
        "event_id": "T3-C12-LATE",
        "level": "P2",
        "reported_at": "2026-12-16T10:00:00+08:00",
        "triaged_at": "2026-12-16T12:01:00+08:00",
        "first_response_at": "2026-12-16T12:10:00+08:00",
        "fixed_at": "2026-12-16T13:00:00+08:00",
    })
    assert ev_late["triage_delay_minutes"] == 121
    assert ev_late["c1_2_fallback_to_reported"] is True
    assert ev_late["sla_clock_start"] == "2026-12-16T10:00:00+08:00"
    assert ev_late["response_minutes"] == 130
    assert ev_late["fix_minutes"] == 180

    # 确认延迟刚好 120m00s (7200s <= 7200s) 不回拨
    ev_ok = tracker.evaluate_event({
        "event_id": "T3-C12-OK",
        "level": "P2",
        "reported_at": "2026-12-16T10:00:00+08:00",
        "triaged_at": "2026-12-16T12:00:00+08:00",
        "first_response_at": "2026-12-16T12:10:00+08:00",
        "fixed_at": "2026-12-16T13:00:00+08:00",
    })
    assert ev_ok["triage_delay_seconds"] == 7200
    assert ev_ok["triage_delay_minutes"] == 120
    assert ev_ok["c1_2_fallback_to_reported"] is False
    assert ev_ok["sla_clock_start"] == "2026-12-16T12:00:00+08:00"
    assert ev_ok["response_minutes"] == 10
    assert ev_ok["fix_minutes"] == 60


def test_t3_08_p0_two_stage_deduction_and_market_continuous(tmp_path: Path):
    """T3-08: P0 两段制段 1 扣除（C2 + M2）与盘中连续计费判别性验证（N2）。"""
    tracker = _load_tracker()

    # 1) 段 1 耗时 40m（含段 1 挂起 15m -> 净段 1 = 25m <= 30m），
    #    段 2 自 stage2_started_at 起算 220m，不扣减 P0 240m 额度 -> ON_TIME
    base_two_stage = {
        "event_id": "T3-P0-TWO-STAGE",
        "level": "P0",
        "reported_at": "2026-12-16T09:30:00+08:00",
        "triaged_at": "2026-12-16T09:35:00+08:00",
        "first_response_at": "2026-12-16T09:40:00+08:00",
        "stage1_rollback": {
            "started_at": "2026-12-16T09:40:00+08:00",
            "completed_at": "2026-12-16T10:20:00+08:00",
            "auth_waits": [
                {
                    "requested_at": "2026-12-16T09:45:00+08:00",
                    "resolved_at": "2026-12-16T10:00:00+08:00",
                    "label": "s1-auth",
                }
            ],
        },
        "stage2_started_at": "2026-12-16T10:20:00+08:00",
        "fixed_at": "2026-12-16T14:00:00+08:00",
    }
    ev = tracker.evaluate_event(base_two_stage)
    assert ev["stage1_rollback_minutes"] == 25
    assert ev["stage1_on_time"] is True
    assert ev["fix_minutes"] == 220
    assert ev["in_p0_market_window"] is True
    assert ev["market_window_minutes"] >= 220
    assert ev["sla_status"] == "ON_TIME"

    # M2：存在 stage1_rollback 但省略 stage2_started_at 时，仍须自动自 stage1.completed_at 起算（220m 而非 265m）
    no_s2 = dict(base_two_stage)
    no_s2.pop("stage2_started_at")
    ev_m2 = tracker.evaluate_event(no_s2)
    assert ev_m2["fix_clock_start"] == "2026-12-16T10:20:00+08:00"
    assert ev_m2["fix_minutes"] == 220
    assert ev_m2["sla_status"] == "ON_TIME"

    # 若显式传入早于 stage1.completed_at 的 stage2_started_at 则 fail-closed 报错
    bad_s2 = dict(base_two_stage, stage2_started_at="2026-12-16T10:00:00+08:00")
    with pytest.raises(ValueError):
        tracker.evaluate_event(bad_s2)

    # 2) N2 判别性测试：构造窄工作窗 (13:00-22:00)，在 09:15 盘中起始对比 P0 vs P1
    custom_policy = json.loads(POLICY_PATH.read_text(encoding="utf-8"))
    custom_policy["c2_1_workday_window"] = {"start": "13:00", "end": "22:00"}
    narrow_policy_path = tmp_path / "narrow_policy.json"
    narrow_policy_path.write_text(json.dumps(custom_policy), encoding="utf-8")

    # P0 命中 p0_continuous_market_window (09:15-15:15)，优先按连续分钟计 -> 11:15
    dl_p0 = tracker.compute_deadline(
        "2026-12-16T09:15:00+08:00", 120, level="P0", policy_path=narrow_policy_path
    )
    assert dl_p0 == "2026-12-16T11:15:00+08:00"
    # P1 不享 P0 盘中连续窗，必须等到工作窗 13:00 起算 -> 15:00
    dl_p1 = tracker.compute_deadline(
        "2026-12-16T09:15:00+08:00", 120, level="P1", policy_path=narrow_policy_path
    )
    assert dl_p1 == "2026-12-16T15:00:00+08:00"

    # urgent_window=True 下夜间连续计时（不截断于 22:00）
    dl_urgent = tracker.compute_deadline(
        "2026-12-16T21:30:00+08:00", 240, level="P0", urgent_window=True
    )
    assert dl_urgent == "2026-12-17T01:30:00+08:00"


def test_t3_09_n13_auth_suspend_long_upgrade_and_4h_reminders():
    """T3-09: N13 授权挂起三列分离、LONG_SUSPEND 升级、重叠合并与恰满 4h 边界（N2）。"""
    tracker = _load_tracker()

    # 1) P0 挂起 45m (>30m 阈值)
    ev_p0 = tracker.evaluate_event({
        "event_id": "T3-N13-P0",
        "level": "P0",
        "reported_at": "2026-12-16T10:00:00+08:00",
        "triaged_at": "2026-12-16T10:05:00+08:00",
        "auth_waits": [
            {
                "requested_at": "2026-12-16T10:05:00+08:00",
                "resolved_at": "2026-12-16T10:50:00+08:00",
                "label": "D-P0",
            }
        ],
        "first_response_at": "2026-12-16T10:55:00+08:00",
        "fixed_at": "2026-12-16T11:30:00+08:00",
    })
    assert ev_p0["wait_state"] == "LONG_SUSPEND_AWAITING_AUTH"
    assert ev_p0["suspended_minutes"] == 45
    assert ev_p0["response_minutes"] == 5
    assert ev_p0["fix_minutes"] == 40
    assert ev_p0["sla_status"] == "ON_TIME"

    # 2) N2：重叠 auth_waits 归并后不重复发提醒（总 300m 仅 1 条 #1）
    ev_p1 = tracker.evaluate_event({
        "event_id": "T3-N13-P1",
        "level": "P1",
        "reported_at": "2026-12-16T10:00:00+08:00",
        "triaged_at": "2026-12-16T10:10:00+08:00",
        "auth_waits": [
            {
                "requested_at": "2026-12-16T10:10:00+08:00",
                "resolved_at": "2026-12-16T15:10:00+08:00",
                "label": "D-P1-A",
            },
            {
                "requested_at": "2026-12-16T11:00:00+08:00",
                "resolved_at": "2026-12-16T15:00:00+08:00",
                "label": "D-P1-OVERLAP",
            },
        ],
        "first_response_at": "2026-12-16T15:20:00+08:00",
        "fixed_at": "2026-12-16T16:10:00+08:00",
    })
    assert ev_p1["wait_state"] == "LONG_SUSPEND_AWAITING_AUTH"
    assert ev_p1["suspended_minutes"] == 300
    assert ev_p1["response_minutes"] == 10
    assert ev_p1["fix_minutes"] == 60
    assert ev_p1["reminders"] == ["AUTH_REMINDER #1 @ 2026-12-16 14:10"]

    # 3) N2：恰满 240m（含端点）触发 #1，239m 零触发
    ev_exact = tracker.evaluate_event({
        "event_id": "T3-N13-EXACT-4H",
        "level": "P1",
        "reported_at": "2026-12-16T10:00:00+08:00",
        "triaged_at": "2026-12-16T10:00:00+08:00",
        "auth_waits": [
            {
                "requested_at": "2026-12-16T10:00:00+08:00",
                "resolved_at": "2026-12-16T14:00:00+08:00",
                "label": "exact-4h",
            }
        ],
        "first_response_at": "2026-12-16T14:05:00+08:00",
        "fixed_at": "2026-12-16T14:30:00+08:00",
    })
    assert ev_exact["suspended_minutes"] == 240
    assert ev_exact["reminders"] == ["AUTH_REMINDER #1 @ 2026-12-16 14:00"]

    ev_239 = tracker.evaluate_event({
        "event_id": "T3-N13-239M",
        "level": "P1",
        "reported_at": "2026-12-16T10:00:00+08:00",
        "triaged_at": "2026-12-16T10:00:00+08:00",
        "auth_waits": [
            {
                "requested_at": "2026-12-16T10:00:00+08:00",
                "resolved_at": "2026-12-16T13:59:00+08:00",
                "label": "just-under-4h",
            }
        ],
        "first_response_at": "2026-12-16T14:05:00+08:00",
        "fixed_at": "2026-12-16T14:30:00+08:00",
    })
    assert ev_239["suspended_minutes"] == 239
    assert ev_239["reminders"] == []


def test_t3_10_c5_p2_p3_thresholds_and_first_real_event():
    """T3-10: C5 P2/P3 补充挂起阈值验证与首条实录 T3-20261216-001 实算。"""
    tracker = _load_tracker()

    # 首条实录 T3-20261216-001（RFP-M2-004 test_d2_04b 裁定）
    real_ev = tracker.evaluate_event({
        "event_id": "T3-20261216-001",
        "level": "P2",
        "reported_at": "2026-12-16T15:15:57+08:00",
        "triaged_at": "2026-12-16T15:27:00+08:00",
        "auth_waits": [
            {
                "requested_at": "2026-12-16T15:27:00+08:00",
                "resolved_at": "2026-12-16T15:50:00+08:00",
                "label": "D-test_d2_04b",
            }
        ],
        "first_response_at": "2026-12-16T15:52:00+08:00",
        "fixed_at": "2026-12-16T16:32:16+08:00",
    })
    assert real_ev["triage_delay_minutes"] == 11
    assert real_ev["response_minutes"] == 2
    assert real_ev["fix_minutes"] == 42
    assert real_ev["suspended_minutes"] == 23
    assert real_ev["stage1_rollback_minutes"] is None
    assert real_ev["wait_state"] == "SHORT_WAIT_AUTH"
    assert real_ev["sla_status"] == "ON_TIME"

    # P2 挂起 250m (>240m 补充阈值) 升级
    p2_long = tracker.evaluate_event({
        "event_id": "T3-P2-LONG",
        "level": "P2",
        "reported_at": "2026-12-16T09:00:00+08:00",
        "triaged_at": "2026-12-16T09:10:00+08:00",
        "auth_waits": [
            {
                "requested_at": "2026-12-16T09:10:00+08:00",
                "resolved_at": "2026-12-16T13:20:00+08:00",
                "label": "D-P2",
            }
        ],
        "first_response_at": "2026-12-16T13:25:00+08:00",
        "fixed_at": "2026-12-16T14:00:00+08:00",
    })
    assert p2_long["wait_state"] == "LONG_SUSPEND_AWAITING_AUTH"
    assert p2_long["reminders"] == ["AUTH_REMINDER #1 @ 2026-12-16 13:10"]

    # P3 挂起 1450m (>1440m 补充阈值) 升级
    p3_long = tracker.evaluate_event({
        "event_id": "T3-P3-LONG",
        "level": "P3",
        "reported_at": "2026-12-16T09:00:00+08:00",
        "triaged_at": "2026-12-16T09:10:00+08:00",
        "auth_waits": [
            {
                "requested_at": "2026-12-16T09:10:00+08:00",
                "resolved_at": "2026-12-17T09:20:00+08:00",
                "label": "D-P3",
            }
        ],
        "first_response_at": "2026-12-17T09:30:00+08:00",
        "fixed_at": "2026-12-17T10:00:00+08:00",
    })
    assert p3_long["wait_state"] == "LONG_SUSPEND_AWAITING_AUTH"
    assert len(p3_long["reminders"]) == 6


def test_t3_11_ledger_schema_and_forbidden_word_placeholder_guard():
    """T3-11: 激活台账 Schema（含 C3 等待用户授权专列）与占位/禁词扫检。"""
    tracker = _load_tracker()
    assert LEDGER_PATH.is_file(), f"缺少激活台账: {LEDGER_PATH}"
    md_text = LEDGER_PATH.read_text(encoding="utf-8")
    report = tracker.validate_ledger_markdown(md_text, str(POLICY_PATH))
    assert report["ok"] is True, report
    assert "等待用户授权" in report["headers"]
    assert len(report["headers"]) == 10
    assert report["row_count"] >= 1
    assert "T3-20261216-001" in md_text
    assert "ON_TIME（已由 scripts/t3_sla_tracker.py 实算复核通过）" in md_text

    # 正向（R2）：真实无授权等待记录 0m / 0 分钟 必须放行，不误杀
    zero_wait_ok = tracker.validate_ledger_row(
        {
            "事件ID": "OK-ZERO-WAIT",
            "级别": "P2",
            "关联任务与摘要": "真实无授权等待记录",
            "上报→分级确认耗时": "5m",
            "响应耗时": "2m",
            "段1回退耗时(P0)": "N/A（非 P0）",
            "修复耗时": "10m",
            "累计挂起时长": "0m（无授权等待）",
            "等待用户授权": "无",
            "SLA 状态": "ON_TIME",
        },
        str(POLICY_PATH),
    )
    assert zero_wait_ok["ok"] is True, zero_wait_ok

    # 反证：遇到模糊禁词、未生效占位符、执行列裸 0m 或前后矛盾零挂起必拒
    vague = "尽" + "快"
    bad_vague = tracker.validate_ledger_row(
        {
            "事件ID": "BAD-1",
            "级别": "P2",
            "关联任务与摘要": f"测试{vague}处理",
            "上报→分级确认耗时": "5m",
            "响应耗时": "2m",
            "段1回退耗时(P0)": "N/A（非 P0）",
            "修复耗时": "10m",
            "累计挂起时长": "无授权等待",
            "等待用户授权": "无",
            "SLA 状态": "ON_TIME",
        },
        str(POLICY_PATH),
    )
    assert bad_vague["ok"] is False

    bad_placeholder = tracker.validate_ledger_row(
        {
            "事件ID": "BAD-2",
            "级别": "P2",
            "关联任务与摘要": "测试占位符",
            "上报→分级确认耗时": "5m",
            "响应耗时": "N/A（机制未生效，待 D2）",
            "段1回退耗时(P0)": "N/A（非 P0）",
            "修复耗时": "10m",
            "累计挂起时长": "无授权等待",
            "等待用户授权": "无",
            "SLA 状态": "ON_TIME",
        },
        str(POLICY_PATH),
    )
    assert bad_placeholder["ok"] is False

    bad_exec_zero = tracker.validate_ledger_row(
        {
            "事件ID": "BAD-EXEC-0",
            "级别": "P2",
            "关联任务与摘要": "执行列无佐证裸零",
            "上报→分级确认耗时": "5m",
            "响应耗时": "2m",
            "段1回退耗时(P0)": "N/A（非 P0）",
            "修复耗时": "0m",
            "累计挂起时长": "0m",
            "等待用户授权": "无",
            "SLA 状态": "ON_TIME",
        },
        str(POLICY_PATH),
    )
    assert bad_exec_zero["ok"] is False

    bad_contradict = tracker.validate_ledger_row(
        {
            "事件ID": "BAD-3",
            "级别": "P2",
            "关联任务与摘要": "等待与零挂起矛盾",
            "上报→分级确认耗时": "5m",
            "响应耗时": "2m",
            "段1回退耗时(P0)": "N/A（非 P0）",
            "修复耗时": "10m",
            "累计挂起时长": "0m",
            "等待用户授权": "已结束｜卡点=D-1｜状态=SHORT_WAIT_AUTH",
            "SLA 状态": "ON_TIME",
        },
        str(POLICY_PATH),
    )
    assert bad_contradict["ok"] is False


def test_t3_12_parity_inventory_no_regression():
    """T3-12: 激活后对既有 check_three_end_parity_inventory.py 零退化门。"""
    assert PARITY_SCRIPT.is_file()
    proc = subprocess.run(
        [
            sys.executable,
            str(PARITY_SCRIPT),
            "--repo",
            str(REPO_ROOT),
            "--source",
            "worktree",
            "--strict",
            "--json",
        ],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert proc.returncode == 0, proc.stderr + proc.stdout
    data = json.loads(proc.stdout)
    assert data["all_passed"] is True
    assert data["coverage"]["covered_count"] == data["coverage"]["total_discovered"] == 147
    assert data["coverage"]["uncovered_count"] == 0


def test_t3_13_spec_t3_tracker_edge_001_arrow_timestamps_and_inverted_fix_time():
    """T3-13 (SPEC-T3-TRACKER-EDGE-001): 箭头两侧时间戳校验与 fixed_at < fix_start 防御。"""
    tracker = _load_tracker()

    def _make_row(fix_cell: str) -> dict[str, str]:
        return {
            "事件ID": "EDGE-001",
            "级别": "P2",
            "关联任务与摘要": "边界回归测试",
            "上报→分级确认耗时": "5m",
            "响应耗时": "2m",
            "段1回退耗时(P0)": "N/A（非 P0）",
            "修复耗时": fix_cell,
            "累计挂起时长": "0m",
            "等待用户授权": "无",
            "SLA 状态": "ON_TIME",
        }

    # 1) 箭头任一侧缺失或为非法时间戳 -> 必拒
    for bad_cell in (
        "0m→待定",
        "0 分钟（→15:27）",
        "0m（15:27→）",
        "0m（25:99→26:00）",
        "0m（2026-02-30T10:00:00+08:00 → 2026-02-30T10:00:00+08:00）",
    ):
        res = tracker.validate_ledger_row(_make_row(bad_cell), str(POLICY_PATH))
        assert res["ok"] is False, f"应拒绝无效箭头零耗时: {bad_cell}"

    # 2) 合法双时间戳（HH:MM:SS 与 ISO 8601）-> 放行
    for ok_cell in (
        "0m（15:27:00 → 15:27:00）",
        "0m（2026-12-16T15:27:00+08:00 → 2026-12-16T15:27:00+08:00）",
    ):
        res = tracker.validate_ledger_row(_make_row(ok_cell), str(POLICY_PATH))
        assert res["ok"] is True, f"应放行合法双时间戳零耗时: {ok_cell} -> {res}"

    # 3) fixed_at 早于 fix_start（常规事件 & P0 段 1 完成后）-> 必抛 ValueError
    with pytest.raises(ValueError, match="fix_start"):
        tracker.evaluate_event(
            {
                "event_id": "EDGE-INVERT-NORMAL",
                "level": "P2",
                "reported_at": "2026-12-16T10:00:00+08:00",
                "triaged_at": "2026-12-16T10:05:00+08:00",
                "first_response_at": "2026-12-16T10:06:00+08:00",
                "fixed_at": "2026-12-16T10:04:00+08:00",
            },
            str(POLICY_PATH),
        )

    with pytest.raises(ValueError, match="fix_start"):
        tracker.evaluate_event(
            {
                "event_id": "EDGE-INVERT-P0-S1",
                "level": "P0",
                "reported_at": "2026-12-16T09:30:00+08:00",
                "triaged_at": "2026-12-16T09:35:00+08:00",
                "first_response_at": "2026-12-16T09:36:00+08:00",
                "stage1_rollback": {
                    "started_at": "2026-12-16T09:36:00+08:00",
                    "completed_at": "2026-12-16T10:00:00+08:00",
                },
                "fixed_at": "2026-12-16T09:50:00+08:00",
            },
            str(POLICY_PATH),
        )
