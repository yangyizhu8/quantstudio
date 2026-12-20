"""Isolated rule checks. No repository hooks, index, production data or user skills."""
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest


ROOT = Path(__file__).resolve().parents[1]
BUDGET = "check-iron-rules-budget.py"
ARCHIVE = "check_iron_rules_archive.py"


def cli(root, script, *args):
    env = dict(os.environ, HOME=str(root), USERPROFILE=str(root), PYTHONUTF8="1")
    env.pop("STAGED_SCOPE_ALLOW", None)
    return subprocess.run([sys.executable, "-B", str(root / "scripts" / script), *args],
                          cwd=root, env=env, capture_output=True, encoding="utf-8")


@pytest.fixture
def tree(tmp_path):
    (tmp_path / "scripts").mkdir()
    for name in [BUDGET, ARCHIVE, "check-staged-scope.py"]:
        shutil.copyfile(ROOT / "scripts" / name, tmp_path / "scripts" / name)
    shutil.copytree(ROOT / "knowledge/iron-rules", tmp_path / "knowledge/iron-rules")
    shutil.copyfile(ROOT / "AGENTS.md", tmp_path / "AGENTS.md")
    return tmp_path


def test_actual_archive(tree):
    for script in [ARCHIVE, BUDGET]:
        result = cli(tree, script)
        assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("word", ["STAGED_SCOPE_ALLOW", ".session-scope.txt",
                                  "先在会话群/信箱声明占用", "运行期间禁 CHECKPOINT",
                                  "根因未证实不得动手", "用户明确确认", "知识反哺 R1/R4",
                                  "获用户批准", "触发后呈用户裁定", "日线信号用 D-1",
                                  "节点 22 唯一上游是审核席", "私钥禁入仓", "行动前逐项读对应全文"])
def test_root_gate_cannot_be_satisfied_by_archive_or_hidden_text(tree, word):
    p = tree / "AGENTS.md"
    text = p.read_text(encoding="utf-8")
    assert word in text
    p.write_text(text.replace(word, "缺失") + f"\n<!-- {word} -->\n~~~\n{word}\n~~~\n", encoding="utf-8")
    result = cli(tree, BUDGET)
    assert result.returncode == 1 and "常驻" in result.stdout, result.stdout + result.stderr


def test_index_only_is_not_a_valid_root(tree):
    p = tree / "AGENTS.md"
    text = p.read_text(encoding="utf-8").split("## 【铁律】框架层改动")[0]
    assert "30-数据管线SDD契约.md" in text
    p.write_text(text, encoding="utf-8")
    assert cli(tree, BUDGET).returncode == 1


def test_registry_rejects_removing_both_row_and_archive(tree):
    p = tree / "AGENTS.md"
    text = p.read_text(encoding="utf-8")
    row = next(line for line in text.splitlines() if line.startswith("| 30 |"))
    p.write_text(text.replace(row, ""), encoding="utf-8")
    (tree / row.split("|")[-2].strip()).rename(tree / "outside.md")
    result = cli(tree, BUDGET)
    assert result.returncode == 1 and "30-数据管线SDD契约" in result.stdout


def test_budget_still_blocks_an_oversize_root(tree):
    with (tree / "AGENTS.md").open("a", encoding="utf-8") as f:
        f.write("中文" * 6000)
    result = cli(tree, BUDGET)
    assert result.returncode == 1 and "32,000" in result.stdout


@pytest.mark.parametrize("defect", ["duplicate", "missing", "empty_trigger", "swap", "heading", "shell"])
def test_index_and_archive_must_correspond(tree, defect):
    p = tree / "AGENTS.md"
    text = p.read_text(encoding="utf-8")
    row = next(line for line in text.splitlines() if line.startswith("| 30 |"))
    other = next(line for line in text.splitlines() if line.startswith("| 29 |"))
    f = tree / row.split("|")[-2].strip()
    if defect in ("heading", "shell"):
        f.write_text("# 29 · 错配\n" + "内容" * 100 if defect == "heading" else "# 30 · 空壳", encoding="utf-8")
    elif defect == "swap":
        text = text.replace(row, row.replace("| 30 |", "| 29 |")).replace(other, other.replace("| 29 |", "| 30 |"))
    elif defect == "empty_trigger":
        text = text.replace(row, row.replace(row.split("|")[3], " "))
    else:
        text = text.replace(row, "" if defect == "missing" else row + "\n" + row)
    p.write_text(text, encoding="utf-8")
    for script in [BUDGET, ARCHIVE]:
        result = cli(tree, script)
        assert result.returncode == 1, result.stdout + result.stderr


def test_cross_file_keyword_substitution_is_rejected(tree):
    p = next((tree / "knowledge/iron-rules").glob("30-*.md"))
    p.write_text(p.read_text(encoding="utf-8").replace("SPEC-GOV-001", "无编号"), encoding="utf-8")
    with (tree / "AGENTS.md").open("a", encoding="utf-8") as f:
        f.write("\nSPEC-GOV-001\n")
    result = cli(tree, BUDGET)
    assert result.returncode == 1 and "SPEC-GOV-001" in result.stdout


def test_denial_does_not_recommend_a_forbidden_scope_file(tree):
    (tree / "index.txt").write_text("foreign.py\n", encoding="utf-8")
    result = cli(tree, "check-staged-scope.py", "--index-file", "index.txt")
    assert result.returncode == 1
    assert "STAGED_SCOPE_ALLOW" in result.stderr
    assert "> .session-scope.txt" not in result.stderr
    assert 'STAGED_SCOPE_ALLOW="*"' not in result.stderr


def load_script(name):
    spec = importlib.util.spec_from_file_location("rule_tool", ROOT / "scripts" / name)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_overflow_boundaries_and_drift(tmp_path, monkeypatch):
    module = load_script("gen-antigravity-overflow.py")
    monkeypatch.setattr(module, "REPO", tmp_path)
    monkeypatch.setattr(module, "MIRROR", tmp_path / "mirror.md")
    for n in (module.LIMIT - 1, module.LIMIT):
        text, offset, size = module.expected_text(b"x" * n)
        assert (offset, size) == (n, 0)
        assert text.splitlines()[:3] == ["---", "trigger: always_on", "---"]
        assert "xxx" not in text
    marker = "## 【铁律】测试".encode()
    prefix = b"x" * (module.LIMIT - 2) + b"\n"
    source = prefix + marker
    monkeypatch.setattr(module, "read_source", lambda: source)
    assert module.cmd_write() == 0
    assert module.MIRROR.read_bytes() == module.FRONTMATTER.encode() + marker
    assert module.cmd_check() == 0
    module.MIRROR.write_bytes(module.MIRROR.read_bytes() + b" ")
    assert module.cmd_check() == 1
    with pytest.raises(SystemExit):
        module.expected_text(b"x" * (module.LIMIT + 1))


def test_skill_audit_is_read_only_and_distinguishes_drift_from_invalid(tmp_path):
    script = "check-strategy-skill-sync.py"
    (tmp_path / "scripts").mkdir()
    shutil.copyfile(ROOT / "scripts" / script, tmp_path / "scripts" / script)
    src = tmp_path / "skills/quantstudio-strategy-compiler"
    src.mkdir(parents=True)
    (src / "SKILL.md").write_bytes(b"approved")
    installed = tmp_path / "installed"
    args = [tmp_path, script, "--installed", str(installed)]
    assert cli(*args).returncode == 2
    shutil.copytree(src, installed)
    assert cli(*args).returncode == 0
    (installed / "SKILL.md").write_bytes(b"locally changed")
    (installed / "extra.md").write_bytes(b"extra")
    (src / "missing.md").write_bytes(b"missing")
    result = cli(*args)
    assert result.returncode == 1
    diffs = json.loads(result.stdout)["differences"]
    assert {item["status"] for item in diffs} == {"changed", "source_only", "installed_only"}
    assert (installed / "SKILL.md").read_bytes() == b"locally changed"
    assert not (installed / "missing.md").exists()


@pytest.mark.parametrize("defect", ["unexpected_suffix", "nested", "link"])
def test_skill_inventory_refuses_unrecognized_inputs(tmp_path, defect):
    tool = load_script("check-strategy-skill-sync.py")
    entry = tmp_path / "SKILL.md"
    entry.write_bytes(b"fixture")
    if defect == "unexpected_suffix":
        (tmp_path / "extra.bin").write_bytes(b"unused")
    elif defect == "nested":
        (tmp_path / "scripts/nested").mkdir(parents=True)
    else:
        try:
            (tmp_path / "link.md").symlink_to(entry)
        except OSError as error:
            pytest.skip(f"symlink unavailable: {error}")
    with pytest.raises(ValueError):
        tool.inventory(tmp_path)
