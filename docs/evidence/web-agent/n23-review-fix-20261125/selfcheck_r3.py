# -*- coding: utf-8 -*-
"""R3 批自检：只读核对，只写 SELF-CHECK-R3.json。

核什么：
  A 冻结与原件：P3 冻结锚 106 件；R2 的 8 项交付与被复核原件、登记件逐项未变；
  B P3 v2：42 例分类计数（缺陷复现 37 / 正向对照 2 / 回归 3），D1-07、D3-04 修前修后均通过，旧总则已移除；
  C J3 v5：非交互矩阵五行齐全，逐种表十行、文案定稿四行，C21–C23、F19–F20、REG-J3-03～05 在位；
  D P4 v5：早退示例只列已执行的两项、未执行读数为 null，评估顺序里 cancelled 先于通用失败，T25 在位；
  E 三件都有逐项修改对照（§0B），代码围栏成对，引用路径无悬空。

用法（仓库根）：python docs/evidence/web-agent/n23-review-fix-20261125/selfcheck_r3.py
退出码：0=A–E 全过；1=有不符项。
"""
from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path

from selfcheck import PATH_RE, PLANNED, RUNTIME_DIRS, sha

ROOT = Path(__file__).resolve().parents[4]
HERE = Path(__file__).resolve().parent
ADM = ROOT / "docs/evidence/web-agent/node23-admission-20261124"
SHADOW = ROOT / ".dispatcher-federation/handoff/dispatch-shadow/20261120"
DOCS = {"P3": HERE / "P3-FIX-PLAN-v2.md", "J3": HERE / "J3-DESIGN-v5.md", "P4": HERE / "P4-PREFLIGHT-v5.md"}
TEXT = {k: p.read_text(encoding="utf-8") for k, p in DOCS.items()}
LINES = {k: v.split("\n") for k, v in TEXT.items()}


def between(key, start, end):
    """取 start 所在行到 end 所在行之前的一段文本。"""
    lines = LINES[key]
    i = next(n for n, line in enumerate(lines) if line.startswith(start))
    j = next(n for n, line in enumerate(lines) if n > i and line.startswith(end))
    return "\n".join(lines[i:j])


def main() -> int:
    out = {"tool": "n23-review-fix selfcheck R3", "observed_at": datetime.now().astimezone().isoformat(timespec="seconds")}
    ok = True

    def section(name, passed, **detail):
        nonlocal ok
        ok = ok and passed
        out[name] = {"pass": bool(passed), **detail}

    # ---- A
    manifest = json.loads((ROOT / "docs/evidence/web-agent/m2-p3-ptrade-20261122/p3-strictify/anchor/manifest-after.json")
                          .read_text(encoding="utf-8"))["files"]
    anchor_bad = sorted(p for p, m in manifest.items()
                        if not (ROOT / p).is_file() or sha(ROOT / p) != m["sha256"])
    r2 = json.loads((HERE / "DELIVERABLES.json").read_text(encoding="utf-8"))
    r2_rows = [{"path": r["path"], "expected": r["sha256"], "actual": sha(ROOT / r["path"])} for r in r2["items"]]
    fixed = {
        "docs/evidence/web-agent/delivery-import-l3-20261124/DESIGN.md": "de84383a5e057770b812f320b4f12382317b2993ab96a99fcba6452c2b5b59d3",
        "docs/evidence/web-agent/m2-p4-delivery-20261124/preflight.md": "98444ec88bc056a5a541ab126e1706725e96301fdacd88f837ccd7c6ca153b51",
        "docs/evidence/web-agent/m2-p3-ptrade-20261122/IMPLEMENTATION.md": "fd0cbebd368969248a0d2aa556280a8586369629f16396d06acd9c62cbdf2b14",
        "docs/evidence/web-agent/m2-p3-ptrade-20261122/P3-ACCEPTANCE-MATRIX.md": "e122b4115ed1c15ecddd39a383203cc558d7e34346de7815af60c91cb614f4b7",
        (SHADOW / "task-registry-v2.30.json").relative_to(ROOT).as_posix(): "d98b28210201ff6c7aa569cf2752577c132876c8f06b1d5033077db7ac60f018",
        (SHADOW / "p0-biz-R43/task-to-biz-mapping-P0-R43-N23-R6.json").relative_to(ROOT).as_posix(): "110fbf23491fead6e7e4daccaf215a3d0fe7f7e42230425d09c10ff8baaf308b",
        (SHADOW / "condition-edge-registry-v2.30-N23-R6.json").relative_to(ROOT).as_posix(): "e1e671032829575ba7c7b681d9432104db3575723f2e849fd0aeb5213f55872a",
        (ADM / "task-registration-facts-r6.json").relative_to(ROOT).as_posix(): "b49375932a73471b71181dc741892c0c31afe7c3579c139818b7e309b0738527",
        (ADM / "registration-receipt-N23-R6.json").relative_to(ROOT).as_posix(): "4b2482540352f284a745bfab8a77edb2f42e611bd0081f835deb26e8aa2ca653",
        (ADM / "lint_readonly.py").relative_to(ROOT).as_posix(): "77501cc692d3b7b5e4b94c067e7601e9472ddf0eb97aca7196f4f2203523bbc6",
    }
    fixed_rows = [{"path": p, "expected": e, "actual": sha(ROOT / p)} for p, e in fixed.items()]
    section("A_frozen_and_originals",
            not anchor_bad and all(r["actual"] == r["expected"] for r in r2_rows + fixed_rows)
            and len(r2_rows) == 8,
            anchor_files=len(manifest), anchor_mismatched=anchor_bad,
            r2_deliverables=r2_rows, r2_manifest_own_sha256=sha(HERE / "DELIVERABLES.json"), fixed_items=fixed_rows)

    # ---- B
    rows = re.findall(r"^\| (D\d-\d\d) \| (缺陷复现|正向对照|回归) \|", TEXT["P3"], re.M)
    ids = [r[0] for r in rows]
    expected_ids = ([f"D1-{n:02d}" for n in range(1, 8)] + [f"D2-{n:02d}" for n in range(1, 10)]
                    + [f"D3-{n:02d}" for n in range(1, 7)] + [f"D4-{n:02d}" for n in range(1, 7)]
                    + [f"D5-{n:02d}" for n in range(1, 10)] + [f"D6-{n:02d}" for n in range(1, 6)])
    by = {c: sorted(i for i, k in rows if k == c) for c in ("缺陷复现", "正向对照", "回归")}
    d107 = next(line for line in LINES["P3"] if re.match(r"^\| D1-07 \| (缺陷复现|正向对照|回归) \|", line))
    d304 = next(line for line in LINES["P3"] if re.match(r"^\| D3-04 \| (缺陷复现|正向对照|回归) \|", line))
    section("B_p3_classification",
            sorted(ids) == sorted(expected_ids) and len(ids) == len(set(ids)) == 42
            and by["缺陷复现"] == sorted(i for i in ids if i not in ("D1-07", "D3-04", "D4-03", "D4-04", "D5-03"))
            and by["正向对照"] == ["D1-07", "D3-04"] and by["回归"] == ["D4-03", "D4-04", "D5-03"]
            and "正向对照" in d107 and "正向对照" in d304
            and "每个用例在修复前必须" not in TEXT["P3"]
            and "缺陷复现 37、正向对照 2" in TEXT["P3"] and "回归 3（D4-03、D4-04、D5-03）" in TEXT["P3"]
            and "缺陷复现任一例修后仍红，或正向对照、回归任一例修后转红" in TEXT["P3"],
            total=len(ids), counts={k: len(v) for k, v in by.items()}, control_rows=[d107, d304])

    # ---- C
    s23 = between("J3", "### 2.3 ", "### 2.4 ")
    s29 = between("J3", "### 2.9 ", "## 3 ")
    matrix_forms = ["`import`（实跑）", "`import --dry-run`（L1 演练）", "`import --dry-run --yes`", "`import --yes`",
                    "`recover --action continue` / `rollback`"]
    kinds = ["演练 `import --dry-run`", "安装 install", "更新 update", "修复 repair", "实跑任意模式：备份阶段失败",
             "实跑任意模式：复验异常", "实跑任意模式：进程被杀", "`recover --action rollback`",
             "`recover --action continue`", "`recover`（无残留 journal）"]
    texts = ["实跑 import 的警示段", "演练的提示", "recover continue 的警示段", "recover rollback 的警示段"]
    t = TEXT["J3"]
    section("C_j3_matrix_and_modes",
            all(x in s23 for x in matrix_forms) and "没有演练形态，故无例外" in s23
            and all(x in s29 for x in kinds) and all(x in s29 for x in texts)
            and all(f"| C{n} |" in t for n in (21, 22, 23)) and "| F19 |" in t and "| F20 |" in t
            and all(f"REG-J3-0{n}" in t for n in (3, 4, 5))
            and t.count("C1–C23") == 2 and "C1–C20" not in t
            and "非 TTY 的 import / recover 恒失败" not in t
            and "帮助文本与 `_cmd_import` 文档串如实描述副作用" in t and "演练日志行如实描述副作用" in t
            and t.count("| 登载体 |") == 0,
            matrix_forms=matrix_forms, run_forms=kinds, texts=texts)

    # ---- D
    s33 = between("P4", "### 3.3 ", "### 3.4 ")
    ex1 = s33[s33.index("**例一"):s33.index("**内核检查点与到达判据**")]
    k7 = between("P4", "**前端义务（K7", "## 4 文件白名单")
    order = {}
    for m in re.finditer(r"^\| (\d) \| .*? \| `(running|not_checked|malformed|cancelled|passed|failed)` \|", k7, re.M):
        order.setdefault(m.group(2), int(m.group(1)))      # 取首次出现：malformed 有两行（第 3、6 行）
    t4 = TEXT["P4"]
    section("D_p4_early_exit_and_precedence",
            all(x in ex1 for x in ('"manifest_schema_version": null', '"self_check": null', '"db_readings": null',
                                   '"checks_executed": ["locate_package", "manifest_version"]',
                                   '"checks_not_run": ["files", "schema_status", "generation_route", "table_stats"]'))
            and "zero_leak" not in ex1 and '"select1"' not in ex1 and "true" not in ex1
            and all(f"{c} `" in s33 for c in "①②③④⑤⑥")
            and order.get("cancelled", 99) < order.get("failed", 0) and order.get("malformed", 99) < order.get("cancelled", 99)
            and len(order) == 6
            and "| T25 |" in t4 and "页面显示「已取消」而不是「不合格」" in t4
            and "cancelled 分支位于通用失败分支之前" in t4,
            precedence=order, ex1_true_tokens=ex1.count("true"))

    # ---- E
    rows0b, integrity, ref = {}, {}, {}
    for key, text in TEXT.items():
        seg = between(key, "## 0B ", "## 0 " if key != "P3" else "## 1 ")
        rows0b[key] = len(re.findall(r"^\| \d+ \|", seg, re.M))
        lines = LINES[key]
        fences = sum(1 for line in lines if line.lstrip().startswith("```"))
        integrity[key] = {"path": DOCS[key].relative_to(ROOT).as_posix(), "bytes": DOCS[key].stat().st_size,
                          "sha256": sha(DOCS[key]), "lines": len(lines), "fences_balanced": fences % 2 == 0,
                          "replacement_chars": text.count("\ufffd")}
        exist, planned, glob_runtime, unresolved = set(), set(), set(), set()
        for m in PATH_RE.finditer(text):
            token = m.group(1).rstrip(".-,;:)")
            if (ROOT / token).exists():
                exist.add(token)
            elif any(token.startswith(p.rstrip("-/")) for p in PLANNED):
                planned.add(token)
            elif token.endswith("_") or token.rstrip("/") in RUNTIME_DIRS:
                glob_runtime.add(token)
            else:
                unresolved.add(token)
        ref[key] = {"existing": len(exist), "planned_new": sorted(planned), "glob_or_runtime": sorted(glob_runtime),
                    "unresolved": sorted(unresolved)}
    section("E_change_tables_and_integrity",
            all(v >= 4 for v in rows0b.values())
            and all(v["fences_balanced"] and v["replacement_chars"] == 0 for v in integrity.values())
            and all(not v["unresolved"] for v in ref.values()),
            change_table_rows=rows0b, docs=integrity, referenced_paths=ref)

    out["all_pass"] = ok
    out["selfcheck_script_sha256"] = sha(Path(__file__))
    (HERE / "SELF-CHECK-R3.json").write_bytes((json.dumps(out, ensure_ascii=False, indent=1) + "\n").encode("utf-8"))
    print(json.dumps({"all_pass": ok, "A": out["A_frozen_and_originals"]["pass"],
                      "B": out["B_p3_classification"]["pass"], "B_counts": out["B_p3_classification"]["counts"],
                      "C": out["C_j3_matrix_and_modes"]["pass"], "D": out["D_p4_early_exit_and_precedence"]["pass"],
                      "D_precedence": out["D_p4_early_exit_and_precedence"]["precedence"],
                      "E": out["E_change_tables_and_integrity"]["pass"],
                      "unresolved": {k: v["unresolved"] for k, v in ref.items() if v["unresolved"]}}, ensure_ascii=False, indent=1))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
